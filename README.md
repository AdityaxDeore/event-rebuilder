# Event Rebuilder (backend thin slice)

Many phone clips of one event -> one queryable timeline. Python 3.10+ stdlib
only, offline, no keys. No video decode yet: input is per-clip JSON with
transcript segments and timestamped sound events (what a fingerprinter/ASR
would emit). **No face recognition.**

## Run
Python 3.10+; Node only for the optional web-parity test. Nothing to install.

    python3 -m event_rebuilder data/sample                       # timeline + conflicts + unplaced
    python3 -m event_rebuilder data/sample -q "what happened before the balloon pops"
    python3 -m event_rebuilder data/sample -q "what happened before the toast" --json
    python3 -m event_rebuilder data/sample --export-web apps/web/timeline.json   # refresh UI data
    python3 -m http.server 8791 -d apps/web                      # then open http://127.0.0.1:8791
    python3 -m event_rebuilder data/sample --save /tmp/tl.json   # persist the timeline
    python3 -m event_rebuilder --serve /tmp/tl.json              # HTTP API on 127.0.0.1:8792
    python3 -m event_rebuilder data/sample --save /tmp/tl.db     # same, into SQLite (any .db/.sqlite path)
    python3 -m event_rebuilder --load /tmp/tl.json -q "what happened before the toast"

Demo (sample data): clips A, B, C, E chain into one timeline (B +90 s, C +20 s, E +140 s);
D has no trusted link and is listed as unplaced; A and B disagree on the cake flavour and
are shown as a conflict, not merged. Then open the web explorer and ask the same question.

## Tests
    python3 -m unittest discover -s tests -t .                   # 72 tests, ~25 s
    python3 -m unittest tests.test_core tests.test_clockfit tests.test_server tests.test_web   # ~5 s, skips audio

~21 s of the full run is the audio suites (`tests/test_audio*.py`: pure-Python FFT over
synthetic WAVs). Skip them while iterating on non-audio code; run everything before a commit.
`tests/test_web.py` is skipped automatically if `node` is missing.

## Architecture
    clip JSON ──ingest──> Clip ──sync (sound events; opt-in audio) ──> pairwise Links
      ──clockfit (joint LSQ offset+drift) ──> Placement per clip ──timeline──> entries + conflicts
      ──> query (CLI / HTTP) · export/store (web JSON) ──> apps/web (static explorer)

`ingest` loads clips, `sync` votes offsets, `audio` (optional) fingerprints WAVs, `clockfit`
solves per-clip offset/drift, `timeline` merges segments and finds conflicts, `query` answers,
`store` saves/validates the document (JSON file, or SQLite via `sqlstore`: WAL, FKs, busy timeout, versioned schema, last 20 saves kept), `server` serves it, `export` writes the web JSON.
Design notes: `docs/PLAN.md`; audit and next steps: `docs/IMPROVEMENT_PLAN.md`.

## Web explorer (apps/web)
Static, no build, no dependencies. The hero figure lines the clips up as you scroll or drag it (`?align=0..1`; static and flat under reduced motion). Synced/as-recorded toggle animates each clip by
its measured offset; drag or arrow-key the playhead; flags mark conflicts with both
citations; unplaced clips sit in a tray with the reason; the query box answers
`what happened before X` with `clip @ time` citations (`?q=...&mode=raw` is shareable).
`query.js` ports the Python matcher; `tests/test_web.py` checks parity via node.

## HTTP API (stdlib, loopback by default)
`--serve FILE` loads the saved timeline at FILE (or, given a `data_dir`, rebuilds and
overwrites it first). `--host/--port` to change the bind (default 127.0.0.1:8792).
No auth: don't bind a public interface.

| Method / path | Does |
|---|---|
| `GET /health` | `{status, loaded, entries, clips}` |
| `GET /timeline` | the stored document |
| `PUT /timeline` | validate + persist atomically + replace (`Content-Type: application/json`, <= 8 MB) |
| `GET /query?q=...&limit=5` | same JSON as `-q --json`; `ok:false` is still HTTP 200 |

Errors: 400 bad JSON/params, 404 nothing loaded/unknown path, 405 other methods, 413 too
big, 415 wrong content type, 422 schema invalid (old data is kept). Only GETs send
`Access-Control-Allow-Origin: *`; writes are same-origin/non-browser only. The saved file
is the web export plus `schema_version: 1`, so `apps/web` can read it directly. Queries on
a saved file use the stored fitted times; the engine is not re-run.

## How it works
- **Sync**: matching sound events (same label) between two clips vote for a time
  offset; a link needs >= 2 distinct matched events within 0.25s and must beat
  any competing offset (repeating claps => ambiguous => no link). Offsets chain
  from the best-connected clip (A > B > E in the sample).
- **Clock drift**: tree offsets seed a joint least-squares fit over *all* links
  (cycles included): each clip gets `global = offset + (1+drift)*local`, solved
  from every matched sound event with Huber reweighting and a weak 500 ppm prior
  so short/ill-posed clips stay at ~0 drift. Matching is re-run against the fitted
  clocks, so late events of a drifting clip are recovered. A link that contradicts
  the rest of a cycle is dropped (weakest evidence first, never a bridge) and
  reported `used: false`. Timeline, queries and the web export use the corrected
  times; `drift`, `obs`, `rms` are exported per clip (web UI still draws a pure
  shift). `fit_drift=False` / `joint_fit=False` restore offset-only behaviour.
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

## Audio fingerprint (`event_rebuilder/audio.py`; opt-in second link source)
`Fingerprinter` protocol (`fingerprint(path, clip) -> Fingerprint`); `WavFingerprinter` is the
stdlib reference: PCM WAV (8/16/24/32-bit, any channels mixed to mono, <= 180 s) -> decimate
toward 8 kHz -> 512-pt STFT -> spectral-flux onsets + Shazam-style peak-pair hashes.
`match(a, b)` votes an offset `d` (`t_a = t_b + d`, same as `Link`), returning `AudioMatch`
(votes, runner-up, onset agreement, +-precision) or `None` when weak/ambiguous.
`to_sound_events` turns onsets into `onset:<band>` events for the label-based sync, which
still refuses uniform/repeating ones. Wiring: `place_clips(clips, audio=WavFingerprinter())` (also
`build_timeline(..., audio=)`) gives pairs with no trusted sound-event link a second chance from
`Clip.audio_path` (ingest key `audio_path`). Event links always win for a pair. Provenance:
`Link.source` (`events`/`audio`, plus `votes`, `precision`) and `Placement.link_sources` per hop
(shown in CLI + web JSON). An audio link enters the joint fit as one pseudo-observation, so it
fixes offset only (no drift evidence). Unreadable/missing audio is skipped. Off by default; the
CLI does not enable it yet. CLI of the matcher alone: `python3 -m event_rebuilder.audio A.wav B.wav`.
Honest limits:
- Validated **only on synthetic tone bursts** (`tests/test_audio.py`), never on real phone audio.
  Reverb, wind, AGC, codecs, music beds, speech-only clips, or one phone far from the source
  are untested and will likely lose matches.
- Precision is ~1.5 analysis hops (~0.05 s); no sub-frame refinement.
- Constant offset only: clock drift inside a clip smears votes (the drift fit still needs
  matched events). Needs ~2+ s of shared distinctive sound; ~0.5 s overlap is rejected.
- Repeating/looped sounds give competing offsets and are refused, by design.
- Onset detection is the weak signal: it dropped to 0 agreeing onsets under heavy noise while
  the hash match still held. Treat `onset_support` as corroboration, not proof.
- Decimation is a box average (aliasing); sample rates are not resampled to match exactly.
- Pure-Python FFT: ~1 s per 10 s of audio. `votes`/`runner_up` thresholds are heuristic,
  not calibrated probabilities. Video decode is not done: extract WAVs first.

## Limits
- Input is per-clip JSON (transcripts, labelled sound events) or, opt-in, WAV audio; no video
  decode, no ASR, no sound classification here: those labels come from an upstream tool.
- Only the clock-offset linking can place a clip; one with no trusted link stays unplaced.
- One question form (`what happened before X`), keyword matching, not semantic.
- Conflicts are surfaced, never resolved. No face recognition.
- Audio matching is tested only on synthetic audio (see above); the CLI does not enable it.
- HTTP API has no auth; keep it on loopback. Web UI draws a pure time shift, not drift.
