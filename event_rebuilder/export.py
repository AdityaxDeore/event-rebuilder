"""Export the rebuilt timeline as one JSON document for the static web UI."""
import json

from .query import answer
from .timeline import build_timeline, fmt

SUGGESTED = ("the balloon pops", "the toast", "the candles are blown out")


def _entry(e):
    return {"clip": e.clip_id, "local_start": e.local_start, "local_end": e.local_end,
            "start": e.start, "end": e.end, "text": e.text, "claims": e.claims,
            "cite": e.cite(), "t": fmt(e.start)}


def export_web(clips, min_matches=2, limit=5):
    tl = build_timeline(clips, min_matches=min_matches)
    byid = {c.clip_id: c for c in clips}
    out_clips = []
    for c in sorted(clips, key=lambda c: c.clip_id):
        p = tl.placements[c.clip_id]
        out_clips.append({
            "id": c.clip_id, "filename": c.filename, "device": c.device,
            "duration": c.duration, "placed": p.placed, "offset": p.offset,
            "drift": p.drift, "drift_ppm": round(p.drift * 1e6, 1), "obs": p.obs,
            "rms": p.rms, "hops": p.hops, "min_score": p.min_score, "via": p.via, "link_sources": p.link_sources, "reason": p.reason,
            "sound_events": [{"t": s.t, "label": s.label} for s in c.sound_events],
            "segments": [{"start": s.start, "end": s.end, "text": s.text,
                          "claims": s.claims} for s in c.segments],
        })
    entries = [_entry(e) for e in tl.entries]
    ids = {id(e): i for i, e in enumerate(tl.entries)}
    conflicts = [{"key": c["key"],
                  "values": [{"value": v, "entries": [ids[id(e)] for e in es]}
                             for v, es in c["values"].items()]} for c in tl.conflicts]
    corro = [{"key": c["key"], "value": c["value"],
              "entries": [ids[id(e)] for e in c["entries"]]} for c in tl.corroborated]
    suggested = [q for q in (f"what happened before {x}" for x in SUGGESTED)
                 if answer(tl, q, limit=limit)["ok"]]
    return {
        "generated_from": "event_rebuilder python engine",
        "limit": limit,
        "span": [min([e["start"] for e in entries] + [0.0]),
                 max([e["end"] for e in entries] + [0.0])],
        "clips": out_clips,
        "links": [{"a": k.a, "b": k.b, "d": k.d, "score": k.score,
                   "residual": k.residual, "obs": k.obs, "rms": k.rms,
                   "used": k.used} for k in tl.links],
        "entries": entries,
        "conflicts": conflicts,
        "corroborated": corro,
        "unplaced": [{"clip": cid, "reason": r, "texts": t,
                      "device": byid[cid].device} for cid, r, t in tl.unplaced],
        "suggested": suggested,
    }


def write_web(clips, path, **kw):
    data = export_web(clips, **kw)
    with open(path, "w") as f:
        json.dump(data, f, indent=1)
    return data
