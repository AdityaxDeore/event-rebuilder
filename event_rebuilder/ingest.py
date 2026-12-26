import json
from pathlib import Path

from .models import Clip, Segment, SoundEvent


class IngestError(ValueError):
    pass


def _num(v, where):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise IngestError(f"{where}: expected number, got {v!r}")
    return float(v)


def parse_clip(d, source="<clip>"):
    try:
        cid = d["clip_id"]
        dur = _num(d["duration"], f"{source} duration")
    except KeyError as e:
        raise IngestError(f"{source}: missing field {e}") from None
    if not isinstance(cid, str) or not cid:
        raise IngestError(f"{source}: clip_id must be a non-empty string")
    if dur <= 0:
        raise IngestError(f"{source}: duration must be > 0")
    clip = Clip(cid, str(d.get("filename", cid)), str(d.get("device", "")), dur,
                str(d.get("recorded_at", "")), str(d.get("audio_path", "")))
    for i, e in enumerate(d.get("sound_events", [])):
        t = _num(e.get("t"), f"{source} sound_events[{i}].t")
        if not 0 <= t <= dur or not e.get("label"):
            raise IngestError(f"{source} sound_events[{i}]: bad t/label")
        clip.sound_events.append(SoundEvent(t, str(e["label"])))
    for i, s in enumerate(d.get("segments", [])):
        a = _num(s.get("start"), f"{source} segments[{i}].start")
        b = _num(s.get("end"), f"{source} segments[{i}].end")
        if not 0 <= a < b <= dur or not str(s.get("text", "")).strip():
            raise IngestError(f"{source} segments[{i}]: bad range/text")
        claims = s.get("claims", {})
        if not isinstance(claims, dict):
            raise IngestError(f"{source} segments[{i}]: claims must be object")
        clip.segments.append(Segment(a, b, s["text"].strip(),
                                     {str(k): str(v) for k, v in claims.items()}))
    return clip


def load_dir(path):
    files = sorted(Path(path).glob("*.json"))
    if not files:
        raise IngestError(f"no *.json clips in {path}")
    clips, seen = [], set()
    for f in files:
        try:
            d = json.loads(f.read_text())
        except json.JSONDecodeError as e:
            raise IngestError(f"{f.name}: invalid JSON ({e})") from None
        c = parse_clip(d, f.name)
        if c.clip_id in seen:
            raise IngestError(f"duplicate clip_id {c.clip_id}")
        seen.add(c.clip_id)
        clips.append(c)
    return clips
