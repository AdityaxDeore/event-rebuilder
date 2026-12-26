# Event Rebuilder (backend thin slice)

Many phone clips of one event -> one queryable timeline. Python 3.10+ stdlib
only, offline, no keys. No video decode yet: input is per-clip JSON with
transcript segments and timestamped sound events (what a fingerprinter/ASR
would emit). **No face recognition.**

## Run
    python3 -m event_rebuilder data/sample                       # timeline + conflicts + unplaced
    python3 -m event_rebuilder data/sample -q "what happened before the balloon pops"
    python3 -m event_rebuilder data/sample -q "what happened before the toast" --json
    python3 -m event_rebuilder data/sample --export-web apps/web/timeline.json   # refresh UI data
    python3 -m http.server 8791 -d apps/web                      # then open http://127.0.0.1:8791
    python3 -m unittest discover -s tests -t .                   # 22 tests

## Web explorer (apps/web)
Static, no build, no dependencies. Synced/as-recorded toggle animates each clip by
its measured offset; drag or arrow-key the playhead; flags mark conflicts with both
citations; unplaced clips sit in a tray with the reason; the query box answers
`what happened before X` with `clip @ time` citations (`?q=...&mode=raw` is shareable).
`query.js` ports the Python matcher; `tests/test_web.py` checks parity via node.

## How it works
- **Sync**: matching sound events (same label) between two clips vote for a time
  offset; a link needs >= 2 distinct matched events within 0.25s and must beat
  any competing offset (repeating claps => ambiguous => no link). Offsets chain
  from the best-connected clip (A > B > E in the sample).
- **Unplaced, not guessed**: clips with no trusted link (or in a disconnected
  group) are listed with a reason and kept out of the timeline and answers.
  Wall-clock `recorded_at` is never used for placement.
- **Conflicts**: overlapping segments from different clips with different
  `claims` values (sample: cake is chocolate vs vanilla) are shown side by
  side with citations, never auto-resolved. Equal values are "corroborated".
- **Query**: `what happened before <event>` -> anchor + preceding entries, each
  cited as `clip @ clip-time (t=global-time)`. Other clips at the same moment
  are listed separately; unplaced clips mentioning the event are flagged.

## Clip JSON
`clip_id, duration, [filename, device, recorded_at], sound_events[{t,label}],
segments[{start,end,text,claims{}}]` — times are clip-local seconds. See
`data/sample/` and `docs/PLAN.md`.

## Limits
Constant offset only (no clock drift); one question form; keyword matching, not
semantic; sound labels are assumed to come from an upstream fingerprinter.
