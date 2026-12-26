import argparse
import json
import sys

from .ingest import IngestError, load_dir
from .export import export_web, write_web
from .query import answer
from .timeline import build_timeline, fmt


def render_timeline(tl):
    L = ["== PLACEMENT =="]
    for cid, p in sorted(tl.placements.items()):
        if p.placed:
            dr = f", drift {p.drift * 1e6:+.0f} ppm" if p.drift else ""
            L.append(f"  {cid}: offset {p.offset:+.2f}s{dr}, {p.hops} hop(s), "
                     f"min matched events {p.min_score}, via {' > '.join(p.via)}"
                     + (f" [{', '.join(p.link_sources)}]" if "audio" in p.link_sources else ""))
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


def _store_modes(a):
    from . import store
    try:
        doc = None
        if a.data_dir:
            doc = export_web(load_dir(a.data_dir), min_matches=a.min_matches, limit=a.limit)
        if a.save:
            if doc is None:
                print("error: --save needs data_dir", file=sys.stderr)
                return 2
            store.save(doc, a.save)
            print(f"saved {a.save}")
            if not (a.serve or a.ask):
                return 0
        if a.serve:
            from .server import make_server
            srv = make_server(a.serve, a.host, a.port, doc=doc, verbose=True)
            print(f"serving {a.serve} on http://{a.host}:{a.port}  (Ctrl-C to stop)")
            try:
                srv.serve_forever()
            except KeyboardInterrupt:
                pass
            return 0
        if a.load:
            doc = store.load(a.load)
        if a.ask and doc is not None:
            r = answer(store.view(doc), a.ask, limit=a.limit)
            print(json.dumps(r, indent=2) if a.json else render_answer(r))
            return 0 if r["ok"] else 1
        print("error: nothing to do (--load needs -q)", file=sys.stderr)
        return 2
    except (IngestError, store.StoreError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


def main(argv=None):
    ap = argparse.ArgumentParser(prog="event_rebuilder")
    ap.add_argument("data_dir", nargs="?", help="directory of clip *.json files")
    ap.add_argument("-q", "--ask", help="e.g. 'what happened before the balloon pops'")
    ap.add_argument("--json", action="store_true", help="JSON output for --ask")
    ap.add_argument("--export-web", metavar="FILE", help="write timeline JSON for apps/web")
    ap.add_argument("--save", metavar="FILE", help="rebuild from data_dir and save the timeline JSON")
    ap.add_argument("--load", metavar="FILE", help="use a saved timeline instead of data_dir (with -q)")
    ap.add_argument("--serve", metavar="FILE", help="serve the timeline stored at FILE over HTTP "
                    "(data_dir, if given, rebuilds and overwrites it first)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8792)
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument("--min-matches", type=int, default=2)
    a = ap.parse_args(argv)
    if a.serve or a.load or a.save:
        return _store_modes(a)
    if not a.data_dir:
        ap.error("data_dir is required (or use --load / --serve)")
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
