import argparse
import json
import sys

from .ingest import IngestError, load_dir
from .export import write_web
from .query import answer
from .timeline import build_timeline, fmt


def render_timeline(tl):
    L = ["== PLACEMENT =="]
    for cid, p in sorted(tl.placements.items()):
        if p.placed:
            dr = f", drift {p.drift * 1e6:+.0f} ppm" if p.drift else ""
            L.append(f"  {cid}: offset {p.offset:+.2f}s{dr}, {p.hops} hop(s), "
                     f"min matched events {p.min_score}, via {' > '.join(p.via)}")
        else:
            L.append(f"  {cid}: UNPLACED - {p.reason}")
    L.append("== TIMELINE ==")
    for e in tl.entries:
        L.append(f"  [{fmt(e.start)}] {e.text}  <{e.cite()}>")
    L.append("== CONFLICTS ==" if tl.conflicts else "== CONFLICTS: none ==")
    for c in tl.conflicts:
        L.append(f"  claim '{c['key']}' disagrees:")
        for v, es in c["values"].items():
            L.append(f"    '{v}' <- " + "; ".join(e.cite() for e in es))
    if tl.corroborated:
        L.append("== CORROBORATED ==")
        for c in tl.corroborated:
            L.append(f"  {c['key']}='{c['value']}' <- " + "; ".join(e.cite() for e in c["entries"]))
    L.append("== UNPLACED (not guessed) ==" if tl.unplaced else "== UNPLACED: none ==")
    for cid, reason, texts in tl.unplaced:
        L.append(f"  {cid}: {reason} ({len(texts)} segment(s) held back)")
    return "\n".join(L)


def render_answer(r):
    if not r["ok"]:
        s = f"No answer: {r['error']}"
        if r.get("unplaced_mentions"):
            s += f"\n  mentioned only in unplaced clip(s): {', '.join(r['unplaced_mentions'])}"
        return s
    L = [f"Event '{r['event']}' found: {r['anchor']['label']} - {r['anchor']['text']}",
         "Before it:"]
    L += [f"  - {c['text']}  <{c['label']}>" for c in r["before"]] or ["  (nothing earlier)"]
    if r["same_moment"]:
        L.append("Same moment (other clips):")
        L += [f"  - {c['text']}  <{c['label']}>" for c in r["same_moment"]]
    if r["unplaced_mentions"]:
        L.append(f"Also mentioned in unplaced clip(s) {', '.join(r['unplaced_mentions'])} (cannot be ordered)")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="event_rebuilder")
    ap.add_argument("data_dir", help="directory of clip *.json files")
    ap.add_argument("-q", "--ask", help="e.g. 'what happened before the balloon pops'")
    ap.add_argument("--json", action="store_true", help="JSON output for --ask")
    ap.add_argument("--export-web", metavar="FILE", help="write timeline JSON for apps/web")
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument("--min-matches", type=int, default=2)
    a = ap.parse_args(argv)
    try:
        tl = build_timeline(load_dir(a.data_dir), min_matches=a.min_matches)
    except IngestError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if a.export_web:
        write_web(load_dir(a.data_dir), a.export_web, min_matches=a.min_matches, limit=a.limit)
        print(f"wrote {a.export_web}")
        return 0
    if a.ask:
        r = answer(tl, a.ask, limit=a.limit)
        print(json.dumps(r, indent=2) if a.json else render_answer(r))
        return 0 if r["ok"] else 1
    print(render_timeline(tl))
    return 0
