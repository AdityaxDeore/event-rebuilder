import json
import shutil
import subprocess
import unittest
from pathlib import Path

from event_rebuilder.export import export_web
from event_rebuilder.ingest import load_dir
from event_rebuilder.query import answer
from event_rebuilder.timeline import build_timeline

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "apps" / "web"
QUERIES = ["what happened before the balloon pops", "what happened before the toast?",
           "what happened before the candles are blown out", "what happened before the dog steals cake",
           "what happened before the fireworks", "who is Maya", "what happened before the",
           "what happened before Guests arrive"]
NODE = shutil.which("node")


class WebExport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.clips = load_dir(ROOT / "data" / "sample")
        cls.data = export_web(cls.clips)

    def test_shape(self):
        d = self.data
        self.assertEqual({c["id"] for c in d["clips"]}, {"A", "B", "C", "D", "E"})
        self.assertEqual([u["clip"] for u in d["unplaced"]], ["D"])
        self.assertTrue(d["unplaced"][0]["reason"])
        self.assertEqual(len(d["conflicts"]), 1)
        for v in d["conflicts"][0]["values"]:
            for i in v["entries"]:
                self.assertTrue(d["entries"][i]["cite"])
        self.assertTrue(all(c["offset"] is None for c in d["clips"] if not c["placed"]))
        self.assertTrue(d["suggested"])

    def test_checked_in_json_is_current(self):
        on_disk = json.loads((WEB / "timeline.json").read_text())
        self.assertEqual(on_disk, json.loads(json.dumps(self.data)),
                         "regenerate: python3 -m event_rebuilder data/sample --export-web apps/web/timeline.json")

    def test_static_files_wired(self):
        html = (WEB / "index.html").read_text()
        for ref in ("styles.css", "app.js"):
            self.assertIn(ref, html)
            self.assertTrue((WEB / ref).exists())
        self.assertIn("prefers-reduced-motion", (WEB / "styles.css").read_text())


@unittest.skipUnless(NODE, "node not installed")
class WebJs(unittest.TestCase):
    def test_syntax(self):
        for f in ("app.js", "query.js", "api.js"):
            r = subprocess.run([NODE, "--check", str(WEB / f)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_js_clock_matches_python(self):
        from event_rebuilder.clockfit import clock
        script = ("import {toGlobal,toLocal,rate} from './query.js';"
                  "const c={offset:3.5,drift:2.5e-4};"
                  "console.log(JSON.stringify([toGlobal(c,100),toLocal(c,toGlobal(c,42)),rate({offset:0}),rate(c)]))")
        r = subprocess.run([NODE, "--input-type=module", "-e", script], cwd=WEB, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        g, back, r0, r1 = json.loads(r.stdout)
        self.assertAlmostEqual(g, clock(3.5, 2.5e-4)(100), places=9)
        self.assertAlmostEqual(back, 42, places=9)
        self.assertEqual(r0, 1)
        self.assertAlmostEqual(r1, 1.00025, places=9)

    def test_app_renders_drift(self):
        js = (WEB / "app.js").read_text()
        for needle in ("scaleX(", "drift_ppm", 'class: "drift"', "toGlobal(c, s.t)"):
            self.assertIn(needle, js)

    def test_js_query_matches_python_engine(self):
        script = ("import fs from 'node:fs';import {answer} from './query.js';"
                  "const d=JSON.parse(fs.readFileSync('timeline.json','utf8'));"
                  "console.log(JSON.stringify(JSON.parse(process.argv[1]).map(q=>answer(d,q))))")
        r = subprocess.run([NODE, "--input-type=module", "-e", script, json.dumps(QUERIES)],
                           cwd=WEB, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        js = json.loads(r.stdout)
        tl = build_timeline(load_dir(ROOT / "data" / "sample"))
        for q, j in zip(QUERIES, js):
            p = answer(tl, q)
            self.assertEqual(j["ok"], p["ok"], q)
            if not p["ok"]:
                self.assertEqual(j["error"], p["error"], q)
                self.assertEqual(j.get("unplaced_mentions"), p.get("unplaced_mentions"), q)
                continue
            for k in ("anchor",):
                self.assertEqual(j[k]["label"], p[k]["label"], q)
            for k in ("before", "same_moment"):
                self.assertEqual([c["label"] for c in j[k]], [c["label"] for c in p[k]], q)
            self.assertEqual(j["unplaced_mentions"], p["unplaced_mentions"], q)

    def _node(self, script):
        r = subprocess.run([NODE, "--input-type=module", "-e", script], cwd=WEB, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_api_base_parsing(self):
        out = self._node("import {apiBase} from './api.js';console.log(JSON.stringify(["
                         "apiBase(''),apiBase('?api=http://127.0.0.1:8792/'),apiBase('?api=javascript:alert(1)'),apiBase('?api=nope')]))")
        self.assertEqual(out, [None, "http://127.0.0.1:8792", None, None])

    def test_api_mode_and_honest_fallback(self):
        script = (
            "import {loadTimeline,queryApi} from './api.js';"
            "const ok=(b)=>async()=>({ok:true,json:async()=>b});"
            "const down=async()=>{throw new Error('refused')};"
            "const st=async(u)=>u.endsWith('timeline.json')?{ok:true,json:async()=>({s:1})}:{ok:false,status:500};"
            "const a=await loadTimeline('http://x',ok({api:1}));"
            "const b=await loadTimeline('http://x',async(u)=>u.startsWith('http://x')?{ok:false,status:503}:{ok:true,json:async()=>({s:1})});"
            "const c=await loadTimeline(null,st);"
            "const q1=await queryApi('http://x','q',ok({ok:true}));"
            "const q2=await queryApi('http://x','q',down);"
            "const q3=await queryApi('http://x','q',ok({junk:1}));"
            "console.log(JSON.stringify([a,b,c,q1,q2,q3]))")
        a, b, c, q1, q2, q3 = self._node(script)
        self.assertEqual((a["source"], a["note"]), ("api", None))
        self.assertEqual(b["source"], "static")
        self.assertIn("unreachable", b["note"])
        self.assertIn("not live engine data", b["note"])
        self.assertEqual((c["source"], c["note"]), ("static", None))
        self.assertEqual((q1, q2, q3), ({"ok": True}, None, None))

    def test_api_wired_into_page(self):
        self.assertIn('id="api-note"', (WEB / "index.html").read_text())
        self.assertIn("queryApi", (WEB / "app.js").read_text())

    def test_js_api_against_real_server(self):
        import threading
        from event_rebuilder.server import make_server
        import tempfile, os
        with tempfile.TemporaryDirectory() as d:
            srv = make_server(os.path.join(d, "t.json"), port=0, doc=export_web(load_dir(ROOT / "data" / "sample")))
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                base = f"http://127.0.0.1:{srv.server_address[1]}"
                out = self._node("import {loadTimeline,queryApi} from './api.js';"
                                 f"const t=await loadTimeline('{base}',fetch);"
                                 f"const r=await queryApi('{base}','what happened before the balloon pops',fetch);"
                                 "console.log(JSON.stringify([t.source,t.note,r.ok,r.anchor.label]))")
            finally:
                srv.shutdown(); srv.server_close()
        self.assertEqual(out[:3], ["api", None, True])
        self.assertEqual(out[3], answer(build_timeline(load_dir(ROOT / "data" / "sample")), "what happened before the balloon pops")["anchor"]["label"])


if __name__ == "__main__":
    unittest.main()
