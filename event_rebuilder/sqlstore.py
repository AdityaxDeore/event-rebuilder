"""SQLite persistence for the timeline document (stdlib `sqlite3`, no server, no driver).

Every call opens its own short-lived connection (sqlite3 connections are not shared across
the HTTP server's threads), configures it the same way, and closes it. Writes are one
`BEGIN IMMEDIATE` transaction, so a reader never sees half a timeline and two writers queue
on `busy_timeout` instead of failing. Each save is a new immutable version; the latest wins
and the last KEEP versions are retained so a bad PUT can be rolled back by hand.

Schema is versioned with `PRAGMA user_version` and upgraded in order by MIGRATIONS.
"""
import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

KEEP = 20
BUSY_MS = 5000
SUFFIXES = (".db", ".sqlite", ".sqlite3")

MIGRATIONS = (
    # v1
    """
    CREATE TABLE timelines (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        schema_version INTEGER NOT NULL,
        created_at     TEXT NOT NULL,
        sha256         TEXT NOT NULL,
        doc            TEXT NOT NULL
    );
    CREATE TABLE entries (
        timeline_id INTEGER NOT NULL REFERENCES timelines(id) ON DELETE CASCADE,
        pos         INTEGER NOT NULL,
        clip        TEXT NOT NULL,
        start       REAL NOT NULL,
        end         REAL NOT NULL,
        text        TEXT NOT NULL,
        PRIMARY KEY (timeline_id, pos)
    );
    CREATE INDEX entries_by_time ON entries(timeline_id, start);
    """,
)


def is_sqlite_path(path):
    return str(path).lower().endswith(SUFFIXES)


def connect(path, readonly=False):
    """Open a configured connection. Read-only opens never create the file."""
    p = os.path.abspath(path)
    if readonly:
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=BUSY_MS / 1000, isolation_level=None)
    else:
        con = sqlite3.connect(p, timeout=BUSY_MS / 1000, isolation_level=None)   # we manage transactions
    con.row_factory = sqlite3.Row
    con.execute(f"PRAGMA busy_timeout={BUSY_MS}")
    con.execute("PRAGMA foreign_keys=ON")
    if not readonly:
        con.execute("PRAGMA journal_mode=WAL")     # readers don't block the writer
        con.execute("PRAGMA synchronous=NORMAL")   # safe under WAL
    return con


def migrate(con):
    """Apply pending MIGRATIONS in order; refuse a database newer than this build."""
    v = con.execute("PRAGMA user_version").fetchone()[0]
    if v > len(MIGRATIONS):
        raise sqlite3.DatabaseError(f"database schema v{v} is newer than this build (v{len(MIGRATIONS)})")
    for i in range(v, len(MIGRATIONS)):
        con.execute("BEGIN IMMEDIATE")
        try:
            if con.execute("PRAGMA user_version").fetchone()[0] > i:   # another process won the race
                con.execute("ROLLBACK")
                continue
            for stmt in filter(str.strip, MIGRATIONS[i].split(";")):
                con.execute(stmt)
            con.execute(f"PRAGMA user_version={i + 1}")
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise


def save(doc, path, schema_version):
    """Insert `doc` (already validated by the caller) as the newest version; prune old ones."""
    body = json.dumps(doc, sort_keys=True)
    sha = hashlib.sha256(body.encode()).hexdigest()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with closing(connect(path)) as con:
        migrate(con)
        con.execute("BEGIN IMMEDIATE")
        try:
            tid = con.execute("INSERT INTO timelines(schema_version, created_at, sha256, doc) VALUES (?,?,?,?)",
                              (schema_version, now, sha, body)).lastrowid
            con.executemany("INSERT INTO entries VALUES (?,?,?,?,?,?)",
                            [(tid, i, e["clip"], float(e["start"]), float(e["end"]), e["text"])
                             for i, e in enumerate(doc["entries"])])
            con.execute("DELETE FROM timelines WHERE id <= ?", (tid - KEEP,))   # cascades to entries
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
    return tid


def load(path):
    """Return (doc, meta) of the newest version, or raise LookupError if there is none."""
    with closing(connect(path, readonly=True)) as con:
        if con.execute("PRAGMA user_version").fetchone()[0] < 1:
            raise LookupError("database has no timeline yet")
        r = con.execute("SELECT id, created_at, sha256, doc FROM timelines ORDER BY id DESC LIMIT 1").fetchone()
    if r is None:
        raise LookupError("database has no timeline yet")
    if hashlib.sha256(r["doc"].encode()).hexdigest() != r["sha256"]:
        raise ValueError("stored timeline failed its checksum")
    return json.loads(r["doc"]), {"id": r["id"], "created_at": r["created_at"], "sha256": r["sha256"]}


def versions(path):
    with closing(connect(path, readonly=True)) as con:
        return [dict(r) for r in con.execute(
            "SELECT id, schema_version, created_at, sha256 FROM timelines ORDER BY id DESC")]
