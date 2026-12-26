import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from event_rebuilder import store
from event_rebuilder.cli import main
from event_rebuilder.export import export_web
from event_rebuilder.ingest import load_dir
from event_rebuilder.query import answer
from event_rebuilder.server import make_server
from event_rebuilder.timeline import build_timeline

ROOT = Path(__file__).resolve().parent.parent
CLIPS = load_dir(ROOT / "data" / "sample")
DOC = export_web(CLIPS)
Q = "what happened before the balloon pops"


class Store(unittest.TestCase):
    def test_roundtrip_and_atomic(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.json")
            store.save(DOC, p)
            self.assertEqual(os.listdir(d), ["t.json"])  # no temp litter
            back = store.load(p)
            self.assertEqual(back["schema_version"], 1)
            self.assertEqual(back["entries"], DOC["entries"])

    def test_loaded_view_answers_like_engine(self):
        direct = answer(build_timeline(CLIPS), Q)
        self.assertEqual(answer(store.view(DOC), Q), direct)

    def test_rejects_bad_docs(self):
        bad = [[], {"clips": []}, dict(DOC, schema_version=99),
               dict(DOC, entries=[{"clip": "A"}]),
               dict(DOC, entries=[dict(DOC["entries"][0], start="x")]),
               dict(DOC, unplaced=[{"clip": "D"}])]
        for b in bad:
            with self.assertRaises(store.StoreError):
                store.validate(b)

    def test_failed_save_leaves_old_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.json")
            store.save(DOC, p)
            before = Path(p).read_text()
            with self.assertRaises(store.StoreError):
                store.save({"clips": []}, p)
            self.assertEqual(Path(p).read_text(), before)
            self.assertEqual(os.listdir(d), ["t.json"])

    def test_load_errors(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(store.StoreError):
                store.load(os.path.join(d, "nope.json"))
            p = os.path.join(d, "x.json")
            Path(p).write_text("{oops")
            with self.assertRaises(store.StoreError):
                store.load(p)


class Api(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "t.json")
        self.srv = make_server(self.path, port=0)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def req(self, path, method="GET", body=None, ctype="application/json", raw=None):
        data = raw if raw is not None else (None if body is None else json.dumps(body).encode())
        r = urllib.request.Request(self.base + path, data=data, method=method)
        if data is not None and ctype:
            r.add_header("Content-Type", ctype)
        try:
            with urllib.request.urlopen(r) as resp:
                return resp.status, json.loads(resp.read()), resp.headers
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read()), e.headers

    def test_health_empty_then_loaded(self):
        s, b, _ = self.req("/health")
        self.assertEqual((s, b["status"], b["loaded"]), (200, "ok", False))
        self.assertEqual(self.req("/timeline")[0], 404)
        self.assertEqual(self.req("/query?q=x")[0], 404)
        self.assertEqual(self.req("/timeline", "PUT", DOC)[0], 200)
        s, b, _ = self.req("/health")
        self.assertTrue(b["loaded"])
        self.assertEqual(b["entries"], len(DOC["entries"]))

    def test_put_persists_and_get_returns(self):
        self.req("/timeline", "PUT", DOC)
        self.assertEqual(store.load(self.path)["entries"], DOC["entries"])
        s, b, h = self.req("/timeline")
        self.assertEqual((s, b["entries"]), (200, DOC["entries"]))
        self.assertEqual(h["Access-Control-Allow-Origin"], "*")

    def test_query_matches_cli_answer(self):
        self.req("/timeline", "PUT", DOC)
        s, b, _ = self.req("/query?q=" + urllib.request.quote(Q))
        self.assertEqual(s, 200)
        self.assertEqual(b, answer(build_timeline(CLIPS), Q))
        s, b, _ = self.req("/query?q=" + urllib.request.quote("who is Maya"))
        self.assertEqual((s, b["ok"]), (200, False))  # unanswerable is data, not an HTTP error

    def test_query_validation(self):
        self.req("/timeline", "PUT", DOC)
        self.assertEqual(self.req("/query")[0], 400)
        self.assertEqual(self.req("/query?q=a&limit=zz")[0], 400)
        s, b, _ = self.req("/query?q=" + urllib.request.quote(Q) + "&limit=1")
        self.assertEqual(len(b["before"]), 1)

    def test_put_rejections_do_not_clobber(self):
        self.req("/timeline", "PUT", DOC)
        self.assertEqual(self.req("/timeline", "PUT", raw=b"{bad")[0], 400)
        self.assertEqual(self.req("/timeline", "PUT", {"clips": []})[0], 422)
        self.assertEqual(self.req("/timeline", "PUT", raw=b"{}", ctype="text/plain")[0], 415)
        self.assertEqual(self.req("/timeline", "POST", {})[0], 405)
        self.assertEqual(self.req("/nope")[0], 404)
        self.assertEqual(self.req("/timeline")[1]["entries"], DOC["entries"])
        self.assertEqual(store.load(self.path)["entries"], DOC["entries"])

    def test_oversize_body_rejected(self):
        r = urllib.request.Request(self.base + "/timeline", data=b"{}", method="PUT")
        r.add_header("Content-Type", "application/json")
        r.add_header("Content-Length", str(50 * 1024 * 1024))
        with self.assertRaises((urllib.error.HTTPError, ConnectionError, urllib.error.URLError)):
            urllib.request.urlopen(r)

    def test_restart_reloads_from_disk(self):
        self.req("/timeline", "PUT", DOC)
        srv2 = make_server(self.path, port=0)
        try:
            self.assertEqual(len(srv2.state.get()[0]["entries"]), len(DOC["entries"]))
        finally:
            srv2.server_close()


class CliStore(unittest.TestCase):
    def test_save_then_load_query(self):
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.json")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main([str(ROOT / "data" / "sample"), "--save", p]), 0)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(main(["--load", p, "-q", Q, "--json"]), 0)
            self.assertEqual(json.loads(buf.getvalue()), answer(build_timeline(CLIPS), Q))

    def test_load_missing_file_is_error(self):
        import contextlib
        import io
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["--load", "/nonexistent/t.json", "-q", Q]), 2)


if __name__ == "__main__":
    unittest.main()
