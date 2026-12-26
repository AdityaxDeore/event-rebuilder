import math
import os
import random
import struct
import tempfile
import unittest
import wave

from event_rebuilder import audio
from event_rebuilder.audio import AudioError, WavFingerprinter, match, read_wav, to_sound_events
from event_rebuilder.sync import estimate_link
from event_rebuilder.models import Clip


def world(n, span, seed=7):
    """n tone-burst events at random global times, each a few random partials."""
    r = random.Random(seed)
    return [(r.uniform(0.5, span - 0.5),
             [r.uniform(250, 3200) for _ in range(r.choice((1, 2, 3)))]) for _ in range(n)]


def render(evs, start, dur, rate=8000, noise=0.01, gain=0.5, seed=1, width=2, ch=1):
    r = random.Random(seed)
    n = int(dur * rate)
    x = [r.gauss(0, noise) for _ in range(n)]
    for t, freqs in evs:
        i0 = int((t - start) * rate)
        for i in range(max(0, i0), min(n, i0 + int(0.25 * rate))):
            u = (i - i0) / rate
            env = math.exp(-u * 18)
            x[i] += sum(math.sin(2 * math.pi * f * u) for f in freqs) * env / len(freqs) * 0.6
    x = [max(-1.0, min(1.0, v * gain)) for v in x]
    if width == 1:
        pcm = bytes(int(v * 127) + 128 for v in x for _ in range(ch))
    else:
        pcm = b"".join(struct.pack("<h", int(v * 32767)) for v in x for _ in range(ch))
    return pcm, rate, width, ch


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def wav(self, name, evs, start, dur, **kw):
        pcm, rate, width, ch = render(evs, start, dur, **kw)
        p = os.path.join(self.tmp.name, name)
        with wave.open(p, "wb") as w:
            w.setnchannels(ch)
            w.setsampwidth(width)
            w.setframerate(rate)
            w.writeframes(pcm)
        return p

    def fp(self, path, clip):
        return WavFingerprinter().fingerprint(path, clip)


class Recovery(Base):
    def test_offset_recovered_with_known_shift(self):
        w = world(14, 20)
        a = self.fp(self.wav("a.wav", w, 0.0, 14), "A")
        b = self.fp(self.wav("b.wav", w, 3.0, 14, seed=2, gain=0.3), "B")
        m = match(a, b)
        self.assertIsNotNone(m)
        self.assertAlmostEqual(m.d, 3.0, delta=m.precision)      # t_a = t_b + 3
        self.assertLess(m.precision, 0.06)
        self.assertGreaterEqual(m.onset_support, 5)
        r = match(b, a)
        self.assertAlmostEqual(r.d, -3.0, delta=r.precision)

    def test_survives_heavy_noise(self):
        w = world(14, 20)
        a = self.fp(self.wav("a.wav", w, 0.0, 14, noise=0.08), "A")
        b = self.fp(self.wav("b.wav", w, 2.5, 14, noise=0.08, seed=3), "B")
        m = match(a, b)
        self.assertIsNotNone(m)
        self.assertAlmostEqual(m.d, 2.5, delta=m.precision)

    def test_different_sample_rate_and_8bit_stereo(self):
        w = world(14, 20)
        a = self.fp(self.wav("a.wav", w, 0.0, 14), "A")
        b = self.fp(self.wav("b.wav", w, 1.5, 14, rate=16000, width=1, ch=2, seed=4), "B")
        m = match(a, b)
        self.assertIsNotNone(m)
        self.assertAlmostEqual(m.d, 1.5, delta=m.precision + 0.01)

    def test_onsets_found_near_true_times(self):
        w = world(6, 12, seed=11)
        a = self.fp(self.wav("a.wav", w, 0.0, 12), "A")
        for t, _ in w:
            self.assertTrue(any(abs(o.t - t) < 0.12 for o in a.onsets), t)

    def test_onsets_adapt_to_sync_events(self):
        w = world(14, 20)
        a = self.fp(self.wav("a.wav", w, 0.0, 14), "A")
        ev = to_sound_events(a)
        self.assertEqual(len(ev), len(a.onsets))
        self.assertTrue(all(e.label.startswith("onset:") for e in ev))


class Refusals(Base):
    def test_unrelated_audio_no_match(self):
        a = self.fp(self.wav("a.wav", world(14, 20, seed=1), 0.0, 14), "A")
        b = self.fp(self.wav("b.wav", world(14, 20, seed=99), 0.0, 14, seed=5), "B")
        self.assertIsNone(match(a, b))

    def test_silence_and_noise_only_no_match(self):
        a = self.fp(self.wav("a.wav", world(14, 20), 0.0, 14), "A")
        b = self.fp(self.wav("n.wav", [], 0.0, 14, noise=0.05, seed=6), "N")
        self.assertIsNone(match(a, b))

    def test_periodic_identical_beeps_are_ambiguous(self):
        beeps = [(0.6 + 1.0 * i, [1000.0]) for i in range(12)]
        a = self.fp(self.wav("a.wav", beeps, 0.0, 12), "A")
        b = self.fp(self.wav("b.wav", beeps, 2.0, 10, seed=2), "B")
        self.assertIsNone(match(a, b))     # shift is only defined mod 1 s

    def test_short_overlap_not_trusted(self):
        w = world(14, 40)
        a = self.fp(self.wav("a.wav", w, 0.0, 6), "A")
        b = self.fp(self.wav("b.wav", w, 5.5, 6, seed=2), "B")   # ~0.5 s shared
        self.assertIsNone(match(a, b))

    def test_mismatched_hop_refused(self):
        a = self.fp(self.wav("a.wav", world(14, 20), 0.0, 14), "A")
        b = self.fp(self.wav("b.wav", world(14, 20), 0.0, 14), "B")
        b.hop_s = 0.05
        self.assertIsNone(match(a, b))


class WavInput(Base):
    def test_rejects_non_wav_and_missing(self):
        p = os.path.join(self.tmp.name, "x.wav")
        with open(p, "wb") as f:
            f.write(b"not audio at all")
        with self.assertRaises(AudioError):
            read_wav(p)
        with self.assertRaises(AudioError):
            read_wav(os.path.join(self.tmp.name, "missing.wav"))

    def test_rejects_truncated_header(self):
        p = os.path.join(self.tmp.name, "t.wav")
        with open(p, "wb") as f:
            f.write(b"RIFF\x00\x00\x00\x00WAVEfmt ")
        with self.assertRaises(AudioError):
            read_wav(p)

    def test_rejects_too_long_and_too_short(self):
        p = os.path.join(self.tmp.name, "long.wav")
        with wave.open(p, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(1)
            w.setframerate(2000)
            w.writeframes(b"\x80" * int(2000 * (audio.MAX_SECONDS + 5)))
        with self.assertRaises(AudioError):
            read_wav(p)
        q = self.wav("short.wav", [], 0.0, 0.05)
        with self.assertRaises(AudioError):
            WavFingerprinter().fingerprint(q)

    def test_sync_label_path_refuses_uniform_onsets(self):
        # onset labels are coarse: regular beeps must not become a trusted link
        beeps = [(0.6 + 1.0 * i, [1000.0]) for i in range(12)]
        a = self.fp(self.wav("a.wav", beeps, 0.0, 12), "A")
        b = self.fp(self.wav("b.wav", beeps, 2.0, 10, seed=2), "B")
        ca, cb = Clip("A", "a", "", 12), Clip("B", "b", "", 10)
        ca.sound_events, cb.sound_events = to_sound_events(a), to_sound_events(b)
        self.assertIsNone(estimate_link(ca, cb))


if __name__ == "__main__":
    unittest.main()
