# Event Rebuilder — backend thin slice plan

Goal: many phone clips of one event -> one queryable timeline. This slice is the
backend core only: no video/audio decode, no network, no keys, Python stdlib.

## Scope
In: clip ingest (metadata + transcript segments + timestamped sound events),
sync-offset estimation, timeline merge with conflicts, "what happened before X"
with citations, unplaced clips, CLI demo, tests.
Out: real decode/ASR/fingerprinting, UI, storage, face recognition (never).

## Input contract (one JSON file per clip, `data/sample/`)
`clip_id, filename, device, recorded_at (info only), duration,
sound_events[{t,label}], segments[{start,end,text,claims{}}]`.
Times are clip-local seconds. `recorded_at` is NOT used for placement (phone
clocks drift); a later real fingerprinter would emit `sound_events`.

## Design decisions
1. **Sync** (`sync.py`): for each clip pair, every same-label event pair votes
   for offset `d = t_a - t_b`. Cluster votes within `tol` (0.25s); score =
   distinct matched events. A link needs >= `min_matches` (2) distinct events
   and must beat any competing offset cluster (repeating sounds like claps are
   ambiguous -> no link). Root = best-connected clip (offset 0); offsets
   propagate over strongest links (BFS). Only the root's component is placed.
2. **Unplaced, not guessed**: no trusted link (or disconnected component) =>
   `unplaced` with a reason; excluded from ordering, never placed by wall clock.
3. **Timeline** (`timeline.py`): placed segments -> global time, sorted. Overlaps
   (1s slack for sync error) across different clips are grouped. Same `claims`
   key with different values => **conflict** listed with both citations; equal
   values => corroboration. Nothing is silently resolved.
4. **Query** (`query.py`): "what happened before X": token-match X to placed
   segments (best score, earliest tie), return preceding entries with citation
   `clip @ local time (global time)`. Same-moment entries are listed apart;
   unplaced clips that mention X are reported as unorderable.
5. No face recognition; people appear only as words in transcripts.

## Tasks (all done in this slice)
1 models+ingest validation · 2 sync · 3 timeline/conflicts · 4 query ·
5 CLI · 6 sample data (placed, transitive, conflict, unplaced) · 7 tests · 8 README.

## Next slices
Real audio fingerprint -> sound_events; ASR -> segments; confidence-weighted
offsets (least-squares over cycles); drift (linear) model; persistence; API.
