"""'what happened before X' with clip+timestamp citations."""
import re

from .timeline import fmt, overlaps

STOP = {"the", "a", "an", "of", "to", "and", "is", "was", "in", "on", "at",
        "it", "his", "her", "their", "for", "with", "then", "that", "this"}


def _tok(s):
    out = set()
    for w in re.findall(r"[a-z0-9]+", s.lower()):
        if w in STOP:
            continue
        for suf in ("ing", "ed", "es", "s"):
            if w.endswith(suf) and len(w) - len(suf) >= 3:
                w = w[: -len(suf)]
                break
        out.add(w)
    return out


def parse_question(q):
    m = re.match(r"\s*what\s+happened\s+before\s+(.+?)\s*\??\s*$", q, re.I)
    return m.group(1) if m else None


def _cite(e):
    return {"clip": e.clip_id, "clip_time": round(e.local_start, 2),
            "global_time": round(e.start, 2),
            "label": f"{e.clip_id} @ {fmt(e.local_start)} (t={fmt(e.start)})",
            "text": e.text}


def answer(tl, question, limit=5, min_score=0.6, clips=None):
    x = parse_question(question)
    if not x:
        return {"ok": False, "error": "unsupported question; try 'what happened before <event>'"}
    qt = _tok(x)
    if not qt:
        return {"ok": False, "error": "no searchable words in event"}

    def score(text):
        return len(qt & _tok(text)) / len(qt)

    cands = [(score(e.text), e) for e in tl.entries]
    cands = [(s, e) for s, e in cands if s >= min_score]
    unplaced_hits = [cid for cid, _, texts in tl.unplaced
                     if any(score(t) >= min_score for t in texts)]
    if not cands:
        return {"ok": False, "event": x, "error": "event not found in placed clips",
                "unplaced_mentions": unplaced_hits}
    best = max(s for s, _ in cands)
    anchor = min((e for s, e in cands if s == best), key=lambda e: (e.start, e.clip_id))
    same, before = [], []
    for e in tl.entries:
        if e is anchor:
            continue
        if overlaps(anchor, e):
            same.append(e)
        elif e.start < anchor.start:
            before.append(e)
    before = before[-limit:]
    return {"ok": True, "event": x, "anchor": _cite(anchor),
            "before": [_cite(e) for e in before],
            "same_moment": [_cite(e) for e in same],
            "unplaced_mentions": unplaced_hits,
            "note": "unplaced clips are not ordered and not guessed" if tl.unplaced else ""}
