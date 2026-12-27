# Improvement plan (self-audit, 27 Dec 2026)

Audit of the repo at `b2da2a5`: what is weak, ranked by value to someone actually using it.
Honest numbers only; nothing below is invented.

## Ranked findings

| # | Finding | Why it matters | Status |
|---|---|---|---|
| 1 | **Persistence was one JSON file** (atomic, but no history, no integrity check, no concurrent-writer story, no schema migration path) and **the web explorer's hero gave no feel for what "sync" does** (static text, flat page) | The product claim is "clips line up"; the first screen should show it, and a PUT'd timeline should survive restarts/bad writes | **Done in this chunk** |
| 2 | Web UI draws drift as a pure shift (README admits it) | Long clips with drift look slightly off in the explorer | open |
| 3 | No real audio decode: `audio.py` takes WAV only; video/m4a need ffmpeg outside stdlib | Real phone clips are `.mov/.mp4` | open (needs an optional ffmpeg shim) |
| 4 | No ASR: transcript segments are hand-authored JSON | Query quality depends on input quality | open |
| 5 | HTTP API has no auth; loopback only | Fine for local; blocks any hosted demo | open |
| 6 | Audio tests take ~21 s (pure-Python FFT) | Slows the loop | open; skip flag documented |
| 7 | Query is token matching, not semantic | "before the cake" vs "before dessert" misses | open |

## Top chunk (implemented): persistence + interactive alignment figure

**Persistence** (`event_rebuilder/sqlstore.py`, wired through `store.save/load` by path suffix):
- `.db/.sqlite/.sqlite3` paths use SQLite; anything else keeps the atomic JSON file (no behaviour change).
- Connection setup per call: `timeout`/`busy_timeout` 5 s, `foreign_keys=ON`, WAL, `synchronous=NORMAL`, explicit transactions (`BEGIN IMMEDIATE`) so writers queue instead of failing; read-only opens use `mode=ro` and never create a file.
- Schema versioned with `PRAGMA user_version` + ordered `MIGRATIONS`; a database newer than the build is refused.
- Each save is an immutable version (sha-256 checksum verified on load), last 20 kept, `entries` rows cascade-deleted with their version.
- `GET /health` now reports `store: sqlite|json`.

**UI** (`apps/web/fx.js`, taste-skill rules applied: one hero moment, no captions under visuals, equal edges, no WebGL):
- Hero figure: one lane per clip at its measured offset. Scrolling (or dragging / arrow keys on the figure) tilts the stack flat and slides each clip to its synced position; shared sound events draw guide lines when aligned. Unplaced clips never move. Lanes link to their timeline row.
- CSS 3D transforms only (no canvas/WebGL), updates are one CSS variable per frame, scroll work pauses when the figure is off-screen.
- `prefers-reduced-motion`: no scroll-linked motion, no reveals, no progress bar; figure shows the flat synced state, slider still works on user input.
- Shareable: `?align=0..1`.

## Next chunks, in order
1. Drift-aware bars in the web timeline (finding 2) — small, data already exported.
2. ffmpeg-optional audio extraction (finding 3).
3. Auth token for the API before any non-loopback bind (finding 5).
