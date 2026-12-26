"""Audio fingerprinting for sync events: WAV -> onsets + spectral peaks -> offset.

Stdlib only (wave, array, cmath, math). Two independent signals per clip:
  * onsets: spectral-flux peaks (when something starts), with a coarse band tag;
  * constellation hashes: Shazam-style (peak, nearby peak, time gap) triples.
`match` votes for the offset d with t_a = t_b + d (same convention as sync.Link)
using the hashes, and reports how many onsets independently agree. It returns
None rather than guess when evidence is thin or ambiguous.

Honest limits: see README "Audio fingerprint". Only validated on synthetic audio.
"""
import array
import cmath
import math
import sys
import wave
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Protocol

from .models import SoundEvent

MAX_SECONDS = 180.0          # refuse longer files: pure-Python FFT is slow
MAX_BYTES = 64 * 1024 * 1024
TARGET_RATE = 8000           # analysis rate (integer decimation toward this)
N_FFT = 512
HOP = 256                    # 32 ms at 8 kHz


class AudioError(ValueError):
    pass


@dataclass(frozen=True)
class Onset:
    t: float          # seconds, clip-local
    strength: float   # flux above the adaptive floor (relative units)
    band: int         # 0..3 coarse dominant band of the rise


@dataclass
class Fingerprint:
    clip: str
    duration: float
    rate: int                                    # analysis rate after decimation
    onsets: list = field(default_factory=list)   # [Onset]
    peaks: list = field(default_factory=list)    # [(t, freq_bin)]
    hashes: list = field(default_factory=list)   # [(hash_tuple, anchor_t)]
    hop_s: float = HOP / TARGET_RATE


@dataclass
class AudioMatch:
    a: str
    b: str
    d: float            # t_a = t_b + d
    votes: int          # hash votes at the winning offset (+-1 bin)
    runner_up: int      # best vote count >= 4 bins away (competing offset)
    onset_support: int  # onset pairs agreeing with d within tol (distinct)
    precision: float    # +- seconds you should assume (~ 1.5 analysis hops)


class Fingerprinter(Protocol):
    """Anything that turns a clip's audio into a Fingerprint. Swap in a real
    decoder/codec-robust implementation later without touching the matcher."""

    def fingerprint(self, path, clip: str = "") -> Fingerprint: ...


# ---------------------------------------------------------------- WAV read
def read_wav(path):
    """-> (samples: list[float] mono in [-1,1], rate). PCM only (8/16/24/32-bit)."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(12)
            if head[:4] != b"RIFF" or head[8:12] != b"WAVE":
                raise AudioError(f"{path}: not a RIFF/WAVE file")
            fh.seek(0)
            try:
                w = wave.open(fh)
            except (wave.Error, EOFError) as e:
                raise AudioError(f"{path}: unsupported WAV ({e})") from None
            with w:
                ch, sw, rate, n = (w.getnchannels(), w.getsampwidth(),
                                   w.getframerate(), w.getnframes())
                if rate < 2000 or ch < 1 or sw not in (1, 2, 3, 4):
                    raise AudioError(f"{path}: unsupported format "
                                     f"(rate={rate} ch={ch} width={sw})")
                if n / rate > MAX_SECONDS or n * ch * sw > MAX_BYTES:
                    raise AudioError(f"{path}: longer than {MAX_SECONDS:.0f}s limit")
                raw = w.readframes(n)
    except OSError as e:
        raise AudioError(f"{path}: {e.strerror or e}") from None
    if len(raw) < ch * sw:
        raise AudioError(f"{path}: no audio frames")
    raw = raw[: len(raw) // (ch * sw) * ch * sw]
    if sw == 1:
        vals = [(b - 128) / 128.0 for b in raw]
    elif sw == 2:
        a = array.array("h")
        a.frombytes(raw)
        if sys.byteorder == "big":
            a.byteswap()
        vals = [v / 32768.0 for v in a]
    elif sw == 3:
        vals = [int.from_bytes(raw[i:i + 3], "little", signed=True) / 8388608.0
                for i in range(0, len(raw), 3)]
    else:
        a = array.array("i")
        a.frombytes(raw)
        if sys.byteorder == "big":
            a.byteswap()
        vals = [v / 2147483648.0 for v in a]
    if ch > 1:
        vals = [sum(vals[i:i + ch]) / ch for i in range(0, len(vals), ch)]
    return vals, rate


def _decimate(x, rate):
    """Box-average by an integer factor toward TARGET_RATE (crude low-pass)."""
    k = max(1, rate // TARGET_RATE)
    if k == 1:
        return x, rate
    m = len(x) // k
    return [sum(x[i * k:(i + 1) * k]) / k for i in range(m)], rate // k


# -------------------------------------------------------------------- FFT
def _fft(a):
    n = len(a)
    j = 0
    for i in range(1, n):
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j ^= bit
        if i < j:
            a[i], a[j] = a[j], a[i]
    size = 2
    while size <= n:
        half = size >> 1
        step = _TW[size]
        for s in range(0, n, size):
            for k in range(half):
                u, v = a[s + k], a[s + k + half] * step[k]
                a[s + k], a[s + k + half] = u + v, u - v
        size <<= 1
    return a


_TW = {s: [cmath.exp(-2j * math.pi * k / s) for k in range(s // 2)]
       for s in (2 ** p for p in range(1, 10))}
_WIN = [0.5 - 0.5 * math.cos(2 * math.pi * i / N_FFT) for i in range(N_FFT)]


def _stft_db(x):
    """Log-magnitude frames, bins 0..N_FFT/2 (dB re 1.0 full scale)."""
    frames = []
    for s in range(0, len(x) - N_FFT + 1, HOP):
        buf = [complex(x[s + i] * _WIN[i]) for i in range(N_FFT)]
        spec = _fft(buf)
        frames.append([20.0 * math.log10(abs(spec[k]) / N_FFT + 1e-9)
                       for k in range(N_FFT // 2 + 1)])
    return frames


# ----------------------------------------------------------- feature steps
_BANDS = (0, 16, 40, 96, N_FFT // 2 + 1)    # 0-250, -625, -1.5k, -4k Hz at 8k


def _onsets(frames, hop_s):
    if len(frames) < 3:
        return []
    flux, band = [0.0], [0]
    for t in range(1, len(frames)):
        per = [0.0] * 4
        for bi in range(4):
            lo, hi = _BANDS[bi], _BANDS[bi + 1]
            per[bi] = sum(max(0.0, frames[t][k] - frames[t - 1][k]) for k in range(lo, hi))
        flux.append(sum(per))
        band.append(max(range(4), key=lambda i: per[i] / (_BANDS[i + 1] - _BANDS[i])))
    srt = sorted(flux)
    med = srt[len(srt) // 2]
    mad = sorted(abs(v - med) for v in flux)[len(flux) // 2]
    floor = med + 6.0 * 1.4826 * mad + 0.05 * len(frames[0])   # abs floor ~ dB noise
    out, last = [], -1e9
    for t in range(1, len(flux) - 1):
        if flux[t] <= floor or flux[t] < flux[t - 1] or flux[t] < flux[t + 1]:
            continue
        ts = (t * HOP + N_FFT / 2) * hop_s / HOP
        if ts - last < 0.1:
            continue
        out.append(Onset(round(ts, 4), flux[t] - floor, band[t]))
        last = ts
    return out


def _peaks(frames, hop_s, per_frame=4, dt=3, df=6, floor_db=45.0, snr_db=15.0):
    if not frames:
        return []
    top = max(max(f) for f in frames)
    thr = top - floor_db
    nb = len(frames[0])
    lo, hi = 3, nb - 2
    # max over freq window, then over time window
    fm = []
    for f in frames:
        fm.append([max(f[max(0, k - df):k + df + 1]) for k in range(nb)])
    out = []
    for t, f in enumerate(frames):
        cands = []
        cut = max(thr, sorted(f)[nb // 2] + snr_db)    # must stand out of this frame's floor
        for k in range(lo, hi):
            v = f[k]
            if v < cut or v < fm[t][k]:
                continue
            if any(fm[u][k] > v for u in range(max(0, t - dt), min(len(frames), t + dt + 1))):
                continue
            cands.append((v, k))
        cands.sort(reverse=True)
        ts = (t * HOP + N_FFT / 2) * hop_s / HOP
        out.extend((round(ts, 4), k) for _, k in cands[:per_frame])
    return out


def _hashes(peaks, hop_s, fan=5, min_dt=2, max_dt=48):
    peaks = sorted(peaks)
    out = []
    for i, (t1, k1) in enumerate(peaks):
        n = 0
        for t2, k2 in peaks[i + 1:]:
            g = round((t2 - t1) / hop_s)
            if g > max_dt:
                break
            if g < min_dt:
                continue
            out.append(((k1, k2, g), t1))
            n += 1
            if n >= fan:
                break
    return out


class WavFingerprinter:
    """Reference stdlib implementation of the Fingerprinter protocol."""

    def fingerprint(self, path, clip=""):
        x, rate = read_wav(path)
        x, arate = _decimate(x, rate)
        if len(x) < N_FFT * 2:
            raise AudioError(f"{path}: too short (< {2 * N_FFT / arate:.2f}s)")
        hop_s = HOP / arate
        frames = _stft_db(x)
        peaks = _peaks(frames, hop_s)
        return Fingerprint(clip or str(path), len(x) / arate, arate,
                           _onsets(frames, hop_s), peaks, _hashes(peaks, hop_s), hop_s)


# ---------------------------------------------------------------- matching
def _onset_support(a, b, d, tol):
    used, n = set(), 0
    for oa in a.onsets:
        for j, ob in enumerate(b.onsets):
            if j not in used and abs(oa.t - ob.t - d) <= tol:
                used.add(j)
                n += 1
                break
    return n


def match(a, b, min_votes=10, min_ratio=2.0, tol=0.1):
    """Offset d (t_a = t_b + d) from hash votes, or None if weak/ambiguous.

    Accepts only if the winning offset has >= min_votes votes and at least
    min_ratio x the best competing offset (>= 4 bins away). Repeating sounds
    (loops, metronome, regular claps) produce competing offsets => None.
    """
    hop = a.hop_s
    if abs(hop - b.hop_s) > 1e-9:
        return None
    index = defaultdict(list)
    for h, t in b.hashes:
        index[h].append(t)
    bins = defaultdict(list)
    for (k1, k2, g), ta in a.hashes:
        for dg in (-1, 0, 1):          # onset frame jitter: tolerate +-1 hop in the gap
            for tb in index.get((k1, k2, g + dg), ()):
                d = ta - tb
                bins[round(d / hop)].append(d)
    if not bins:
        return None

    def score(k):
        return sum(len(bins.get(j, ())) for j in (k - 1, k, k + 1))

    best = max(bins, key=lambda k: (score(k), -abs(k)))
    votes = score(best)
    runner = max((score(k) for k in bins if abs(k - best) >= 4), default=0)
    if votes < min_votes or votes < min_ratio * max(runner, 1):
        return None
    near = [d for j in (best - 1, best, best + 1) for d in bins.get(j, ())]
    d = sorted(near)[len(near) // 2]                       # median of winners
    return AudioMatch(a.clip, b.clip, round(d, 4), votes, runner,
                      _onset_support(a, b, d, tol), round(1.5 * hop, 4))


def to_sound_events(fp):
    """Onsets as SoundEvents labelled 'onset:<band>' for the existing label-based
    sync. Labels are coarse, so sync.estimate_link will refuse repeating or
    uniform content (ambiguity check) rather than mis-link it."""
    return [SoundEvent(o.t, f"onset:{o.band}") for o in fp.onsets]


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        print("usage: python3 -m event_rebuilder.audio A.wav B.wav  (prints d: t_a = t_b + d)")
        return 2
    try:
        fa, fb = (WavFingerprinter().fingerprint(p) for p in argv)
    except AudioError as e:
        print(f"error: {e}")
        return 1
    m = match(fa, fb)
    if m is None:
        print("no trusted audio match (weak or ambiguous)")
        return 1
    print(f"d={m.d:+.3f}s +-{m.precision:.3f}  votes={m.votes} runner_up={m.runner_up} "
          f"onsets_agree={m.onset_support}/{min(len(fa.onsets), len(fb.onsets))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
