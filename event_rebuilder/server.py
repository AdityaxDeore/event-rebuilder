"""Stdlib HTTP API over a stored timeline document. Loopback by default.

GET  /health            liveness + what is loaded
GET  /timeline          the stored document
PUT  /timeline          validate, persist (atomic) and replace it  [JSON body]
GET  /query?q=&limit=   'what happened before X' -> same JSON as the CLI --json
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import store
from .query import answer

MAX_BODY = 8 * 1024 * 1024
MAX_LIMIT = 50


class State:
    def __init__(self, path, doc=None):
        self.path = path
        self.lock = threading.Lock()
        self.doc = None
        self.view = None
        if doc is not None:
            self.set(doc)

    def set(self, doc):
        v = store.view(doc)
        with self.lock:
            self.doc, self.view = doc, v

    def replace(self, doc):
        saved = store.save(doc, self.path)
        self.set(saved)
        return saved

    def get(self):
        with self.lock:
            return self.doc, self.view


class Handler(BaseHTTPRequestHandler):
    server_version = "EventRebuilder/1"

    def log_message(self, fmt, *args):
        if getattr(self.server, "verbose", False):
            super().log_message(fmt, *args)

    def _send(self, code, obj, cors=True):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if cors and code < 500:  # read-only GETs may be fetched by the static UI on another port
            self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _err(self, code, msg):
        self._send(code, {"ok": False, "error": msg})

    def do_GET(self):
        u = urlsplit(self.path)
        st = self.server.state
        doc, view = st.get()
        if u.path == "/health":
            return self._send(200, {"status": "ok", "loaded": doc is not None,
                                    "entries": len(doc["entries"]) if doc else 0,
                                    "clips": len(doc["clips"]) if doc else 0,
                                    "store": store.backend(self.server.state.path)})
        if u.path in ("/timeline", "/query") and doc is None:
            return self._err(404, "no timeline loaded; PUT /timeline first")
        if u.path == "/timeline":
            return self._send(200, doc)
        if u.path == "/query":
            qs = parse_qs(u.query)
            q = (qs.get("q") or [""])[0].strip()
            if not q:
                return self._err(400, "missing q")
            try:
                limit = int((qs.get("limit") or [5])[0])
            except ValueError:
                return self._err(400, "limit must be an integer")
            limit = max(1, min(limit, MAX_LIMIT))
            r = answer(view, q, limit=limit)
            return self._send(200, r)  # ok:false is an answer, not an HTTP error
        self._err(404, "not found")

    def do_PUT(self):
        if urlsplit(self.path).path != "/timeline":
            return self._err(404, "not found")
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            return self._err(415, "Content-Type must be application/json")
        try:
            n = int(self.headers.get("Content-Length") or "")
        except ValueError:
            return self._err(411, "Content-Length required")
        if n < 0 or n > MAX_BODY:
            return self._err(413, f"body over {MAX_BODY} bytes")
        try:
            doc = json.loads(self.rfile.read(n))
            saved = self.server.state.replace(doc)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return self._err(400, "invalid JSON")
        except store.StoreError as e:
            return self._err(422, str(e))
        self._send(200, {"ok": True, "entries": len(saved["entries"]), "clips": len(saved["clips"])})

    def do_POST(self):
        self._err(405, "use PUT /timeline")

    do_DELETE = do_PATCH = do_POST


def make_server(store_path, host="127.0.0.1", port=8792, doc=None, verbose=False):
    """Serve `store_path`. Loads it if it exists (unless `doc` is given, which is saved first)."""
    import os
    state = State(store_path)
    if doc is not None:
        state.replace(doc)
    elif os.path.exists(store_path):
        state.set(store.load(store_path))
    srv = ThreadingHTTPServer((host, port), Handler)
    srv.state, srv.verbose = state, verbose
    return srv
