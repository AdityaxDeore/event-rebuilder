// Port of event_rebuilder/query.py + timeline.fmt so answers match the engine.
// Verified against the Python engine by tests/test_web.py.
export const SLACK = 1.0;
const STOP = new Set(["the", "a", "an", "of", "to", "and", "is", "was", "in", "on", "at",
  "it", "his", "her", "their", "for", "with", "then", "that", "this"]);

export function fmt(t) {
  const sign = t < 0 ? "-" : "";
  t = Math.abs(t);
  const m = String(Math.floor(t / 60)).padStart(2, "0");
  const s = (t % 60).toFixed(1).padStart(4, "0");
  return `${sign}${m}:${s}`;
}

export function tokens(s) {
  const out = new Set();
  for (let w of s.toLowerCase().match(/[a-z0-9]+/g) || []) {
    if (STOP.has(w)) continue;
    for (const suf of ["ing", "ed", "es", "s"]) {
      if (w.endsWith(suf) && w.length - suf.length >= 3) { w = w.slice(0, -suf.length); break; }
    }
    out.add(w);
  }
  return out;
}

export const overlaps = (a, b) => a.start - SLACK < b.end && b.start - SLACK < a.end;

export function parseQuestion(q) {
  const m = /^\s*what\s+happened\s+before\s+(.+?)\s*\??\s*$/i.exec(q);
  return m ? m[1] : null;
}

const r2 = (x) => Math.round(x * 100) / 100;
const cite = (e) => ({
  clip: e.clip, clip_time: r2(e.local_start), global_time: r2(e.start),
  label: `${e.clip} @ ${fmt(e.local_start)} (t=${fmt(e.start)})`, text: e.text, index: e.index,
});

export function answer(data, question, limit = data.limit ?? 5, minScore = 0.6) {
  const x = parseQuestion(question);
  if (!x) return { ok: false, error: "unsupported question; try 'what happened before <event>'" };
  const qt = tokens(x);
  if (!qt.size) return { ok: false, error: "no searchable words in event" };
  const score = (text) => { const t = tokens(text); let n = 0; for (const w of qt) if (t.has(w)) n++; return n / qt.size; };
  const entries = data.entries.map((e, index) => ({ ...e, index }));
  const cands = entries.map((e) => [score(e.text), e]).filter(([s]) => s >= minScore);
  const unplacedHits = data.unplaced.filter((u) => u.texts.some((t) => score(t) >= minScore)).map((u) => u.clip);
  if (!cands.length) return { ok: false, event: x, error: "event not found in placed clips", unplaced_mentions: unplacedHits };
  const best = Math.max(...cands.map(([s]) => s));
  const anchor = cands.filter(([s]) => s === best).map(([, e]) => e)
    .sort((a, b) => a.start - b.start || (a.clip < b.clip ? -1 : a.clip > b.clip ? 1 : 0))[0];
  const same = [], before = [];
  for (const e of entries) {
    if (e === anchor) continue;
    if (overlaps(anchor, e)) same.push(e);
    else if (e.start < anchor.start) before.push(e);
  }
  return {
    ok: true, event: x, anchor: cite(anchor), before: before.slice(-limit).map(cite),
    same_moment: same.map(cite), unplaced_mentions: unplacedHits,
    note: data.unplaced.length ? "unplaced clips are not ordered and not guessed" : "",
  };
}

// Clip clock: global = offset + (1 + drift) * local (mirrors event_rebuilder/clockfit.py)
export const rate = (c) => 1 + (c.drift || 0);
export const toGlobal = (c, t) => c.offset + rate(c) * t;
export const toLocal = (c, g) => (g - c.offset) / rate(c);
