"""Merge placed segments into one global timeline; surface conflicts."""
from dataclasses import dataclass, field

from .sync import place_clips

SLACK = 1.0  # seconds of tolerated sync error when judging overlap


@dataclass
class Entry:
    clip_id: str
    local_start: float
    local_end: float
    start: float
    end: float
    text: str
    claims: dict = field(default_factory=dict)

    def cite(self):
        return f"{self.clip_id} @ {fmt(self.local_start)}"


@dataclass
class Timeline:
    entries: list
    placements: dict
    links: list
    conflicts: list      # [{key, values:{value:[Entry]}}]
    corroborated: list   # [{key, value, entries}]
    unplaced: list       # [(clip_id, reason, [segment texts])]


def fmt(t):
    sign = "-" if t < 0 else ""
    t = abs(t)
    return f"{sign}{int(t // 60):02d}:{t % 60:04.1f}"


def overlaps(a, b):
    return a.start - SLACK < b.end and b.start - SLACK < a.end


def build_timeline(clips, tol=0.25, min_matches=2, fit_drift=True, audio=None):
    placements, links = place_clips(clips, tol, min_matches, fit_drift, audio=audio)
    entries, unplaced = [], []
    for c in clips:
        p = placements[c.clip_id]
        if not p.placed:
            unplaced.append((c.clip_id, p.reason, [s.text for s in c.segments]))
            continue
        for s in c.segments:
            entries.append(Entry(c.clip_id, s.start, s.end, p.to_global(s.start),
                                 p.to_global(s.end), s.text, dict(s.claims)))
    entries.sort(key=lambda e: (e.start, e.clip_id))

    conflicts, corro = [], []
    keys = sorted({k for e in entries for k in e.claims})
    for key in keys:
        group = [e for e in entries if key in e.claims]
        seen = set()
        for i, a in enumerate(group):  # connected overlap clusters
            if i in seen:
                continue
            cl, stack = {i}, [i]
            while stack:
                x = stack.pop()
                for j, b in enumerate(group):
                    if j not in cl and overlaps(group[x], b):
                        cl.add(j)
                        stack.append(j)
            seen |= cl
            members = [group[j] for j in sorted(cl)]
            if len({m.clip_id for m in members}) < 2:
                continue
            vals = {}
            for m in members:
                vals.setdefault(m.claims[key], []).append(m)
            if len(vals) > 1:
                conflicts.append({"key": key, "values": vals})
            else:
                v = next(iter(vals))
                corro.append({"key": key, "value": v, "entries": members})
    return Timeline(entries, placements, links, conflicts, corro, unplaced)
