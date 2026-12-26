"""Save/load the exported timeline document (the same JSON the web UI reads)."""
import json
import os
import tempfile
from types import SimpleNamespace

from .timeline import Entry

SCHEMA_VERSION = 1
REQUIRED = ("clips", "entries", "links", "conflicts", "unplaced")
ENTRY_KEYS = ("clip", "local_start", "local_end", "start", "end", "text")


class StoreError(ValueError):
    pass


def validate(doc):
    """Raise StoreError unless doc looks like an export_web() document."""
    if not isinstance(doc, dict):
        raise StoreError("timeline must be a JSON object")
    v = doc.get("schema_version", SCHEMA_VERSION)
    if v != SCHEMA_VERSION:
        raise StoreError(f"unsupported schema_version {v!r} (this build reads {SCHEMA_VERSION})")
    for k in REQUIRED:
        if not isinstance(doc.get(k), list):
            raise StoreError(f"missing or non-list field '{k}'")
    for i, e in enumerate(doc["entries"]):
        if not isinstance(e, dict) or any(k not in e for k in ENTRY_KEYS):
            raise StoreError(f"entries[{i}] needs {', '.join(ENTRY_KEYS)}")
        try:
            for k in ("local_start", "local_end", "start", "end"):
                float(e[k])
        except (TypeError, ValueError):
            raise StoreError(f"entries[{i}] has a non-numeric time") from None
        if not isinstance(e["text"], str) or not isinstance(e["clip"], str):
            raise StoreError(f"entries[{i}] clip/text must be strings")
    for i, u in enumerate(doc["unplaced"]):
        if not isinstance(u, dict) or not isinstance(u.get("texts"), list):
            raise StoreError(f"unplaced[{i}] needs a 'texts' list")
    return doc


def save(doc, path):
    """Validate and write atomically (temp file + rename) so readers never see a partial file."""
    validate(doc)
    out = dict(doc, schema_version=SCHEMA_VERSION)
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".timeline-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(out, f, indent=1)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return out


def load(path):
    try:
        with open(path) as f:
            doc = json.load(f)
    except FileNotFoundError:
        raise StoreError(f"no such file: {path}") from None
    except json.JSONDecodeError as e:
        raise StoreError(f"{path}: invalid JSON ({e})") from None
    return validate(doc)


def view(doc):
    """Minimal Timeline-like object (entries + unplaced) that query.answer() accepts."""
    entries = [Entry(e["clip"], float(e["local_start"]), float(e["local_end"]),
                     float(e["start"]), float(e["end"]), e["text"], dict(e.get("claims") or {}))
               for e in doc["entries"]]
    unplaced = [(u.get("clip", "?"), u.get("reason", ""), list(u["texts"])) for u in doc["unplaced"]]
    return SimpleNamespace(entries=entries, unplaced=unplaced)
