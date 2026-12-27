import json
import os
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from event_rebuilder import server, sqlstore, store
from event_rebuilder.export import export_web
from event_rebuilder.ingest import load_dir

ROOT = Path(__file__).resolve().parent.parent
DOC = export_web(load_dir(ROOT / "data" / "sample"))


class SqlStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "tl.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_roundtrip_and_pragmas(self):
        out = store.save(DOC, self.path)
        self.assertEqual(out["schema_version"], 1)
        self.assertEqual(store.load(self.path)["entries"], DOC["entries"])
        con = sqlstore.connect(self.path)
        try:
            self.assertEqual(con.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertEqual(con.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], len(sqlstore.MIGRATIONS))
            n = con.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
        finally:
            con.close()
        self.assertEqual(n, len(DOC["entries"]))

    def test_load_missing_does_not_create_file(self):
        with self.assertRaises(store.StoreError):
            store.load(self.path)
        self.assertFalse(os.path.exists(self.path))

    def test_invalid_doc_keeps_old_version(self):
        store.save(DOC, self.path)
        with self.assertRaises(store.StoreError):
            store.save({"clips": []}, self.path)
        self.assertEqual(len(sqlstore.versions(self.path)), 1)

    def test_prunes_history_and_cascades(self):
        for _ in range(sqlstore.KEEP + 3):
            store.save(DOC, self.path)
        self.assertEqual(len(sqlstore.versions(self.path)), sqlstore.KEEP)
        con = sqlstore.connect(self.path)
        try:
            orphans = con.execute("SELECT COUNT(*) FROM entries WHERE timeline_id NOT IN (SELECT id FROM timelines)").fetchone()[0]
        finally:
            con.close()
        self.assertEqual(orphans, 0)

    def test_corrupt_and_tampered(self):
        Path(self.path).write_bytes(b"not a database at all, definitely")
        with self.assertRaises(store.StoreError):
            store.load(self.path)
        os.unlink(self.path)
        store.save(DOC, self.path)
        con = sqlstore.connect(self.path)
        con.execute("UPDATE timelines SET doc = replace(doc, 'balloon', 'ballon')")
        con.close()
        with self.assertRaises(store.StoreError):
            store.load(self.path)

    def test_newer_schema_refused(self):
        con = sqlite3.connect(self.path)
        con.execute("PRAGMA user_version=99")
        con.close()
        with self.assertRaises(store.StoreError):
            store.save(DOC, self.path)

    def test_concurrent_writers(self):
        errs = []

        def w():
            try:
                for _ in range(4):
                    store.save(DOC, self.path)
            except Exception as e:      # pragma: no cover
                errs.append(e)
        ts = [threading.Thread(target=w) for _ in range(4)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(errs, [])
        self.assertEqual(store.load(self.path)["clips"], DOC["clips"])

    def test_json_path_unchanged(self):
        p = os.path.join(self.tmp.name, "tl.json")
        store.save(DOC, p)
        with open(p) as f:
            self.assertEqual(json.load(f)["schema_version"], 1)
        self.assertEqual(store.backend(p), "json")

    def test_server_on_sqlite(self):
        srv = server.make_server(self.path, port=0, doc=DOC)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            import urllib.request
            u = f"http://127.0.0.1:{srv.server_address[1]}/health"
            h = json.load(urllib.request.urlopen(u))
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertEqual(h["store"], "sqlite")
        self.assertTrue(h["loaded"])
        srv2 = server.make_server(self.path, port=0)      # restart: state comes back from the DB
        try:
            self.assertEqual(srv2.state.get()[0]["entries"], DOC["entries"])
        finally:
            srv2.server_close()


if __name__ == "__main__":
    unittest.main()
