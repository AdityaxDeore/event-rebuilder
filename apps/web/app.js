import { apiBase, loadTimeline, queryApi } from "./api.js";
import { initFx } from "./fx.js";
import { answer, fmt, rate, toGlobal, toLocal } from "./query.js";

const $ = (s) => document.querySelector(s);
const h = (tag, attrs = {}, ...kids) => {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "style") el.setAttribute("style", v);
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k != null) el.append(k.nodeType ? k : document.createTextNode(k));
  return el;
};
const FLAG_SVG = '<svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true"><path d="M2 1v10M2.5 1.5h7l-1.8 2.3 1.8 2.3h-7" fill="currentColor" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/></svg>';
const LABEL_W = () => parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--label-w")) || 128;
const reduce = matchMedia("(prefers-reduced-motion: reduce)");
const clamp = (x, a, b) => Math.min(b, Math.max(a, x));
const pretty = (k) => k.replace(/_/g, " ");

const S = { data: null, px: 6, fit: true, mode: "sync", t: 0, t0: 0, t1: 1, cited: new Set(),
  anchor: -1, sel: -1, cf: -1, color: {}, entryAt: new Map(), conflictOf: new Map(), placed: [] };

async function boot() {
  let data;
  S.api = apiBase(location.search);
  try {
    const t = await loadTimeline(S.api, fetch);
    data = t.data;
    if (t.source === "static") S.api = null;   // answers must come from the same source as the timeline
    banner(t.note);
  } catch (e) {
    $("#summary").textContent = "Could not load timeline.json. Serve this folder over HTTP: python3 -m http.server -d apps/web";
    return;
  }
  S.data = data;
  data.clips.forEach((c, i) => { S.color[c.id] = `var(--c-${i % 6})`; });
  data.entries.forEach((e, i) => S.entryAt.set(`${e.clip}|${e.local_start}`, i));
  data.conflicts.forEach((c, ci) => c.values.forEach((v) => v.entries.forEach((i) => S.conflictOf.set(i, ci))));
  S.placed = data.clips.filter((c) => c.placed);
  S.t0 = Math.floor(Math.min(...S.placed.map((c) => c.offset)));
  S.t1 = Math.ceil(Math.max(...S.placed.map((c) => toGlobal(c, c.duration))));
  const firstCf = data.conflicts[0];
  S.t = firstCf ? Math.min(...firstCf.values.flatMap((v) => v.entries.map((i) => data.entries[i].start))) : S.t0;

  summary(); suggestions(); tray(); conflicts(); links();
  fitZoom(); build(); setT(S.t, true);
  wire();
  $("#stack").hidden = false;
  initFx(S, { scrollToClip });
  const sp = new URLSearchParams(location.search);   // shareable state: ?q=...&mode=raw
  if (sp.get("mode") === "raw") setMode("raw");
  if (sp.get("q")) { $("#q").value = sp.get("q"); ask(sp.get("q")); }
}

function banner(msg) {
  const b = $("#api-note");
  if (!b) return;
  b.hidden = !msg;
  b.textContent = msg || "";
}

function summary() {
  const d = S.data, nc = d.conflicts.length, nu = d.unplaced.length;
  const s = $("#summary");
  s.textContent = "";
  s.append(h("b", {}, `${d.clips.length} clips`), ` of one party. ${S.placed.length} are lined up by matching sound events; `,
    h("b", {}, `${nu} held back`), ` because nothing safe ties ${nu === 1 ? "it" : "them"} to the rest. `,
    h("b", {}, `${nc} disagreement${nc === 1 ? "" : "s"}`), " flagged, not resolved.");
}

function suggestions() {
  const box = $("#chips");
  S.data.suggested.forEach((q) => box.append(h("button", { type: "button", class: "chip", onclick: () => { $("#q").value = q; ask(q); } }, q)));
  if (S.data.suggested[0]) $("#q").placeholder = S.data.suggested[0];
  if (!S.data.suggested.length) box.remove();
}

/* ---------- timeline ---------- */
function fitZoom() {
  const w = $("#scroll").clientWidth - LABEL_W() - 2;
  S.fitPx = Math.max(2.5, w / (S.t1 - S.t0));
  if (S.fit) S.px = S.fitPx;
}
const X = (t) => (t - S.t0) * S.px;
const shiftFor = (c) => (S.mode === "sync" ? `translateX(${X(c.offset)}px) scaleX(${rate(c)})` : "translateX(0px)");
const ppm = (c) => c.drift_ppm ?? (c.drift || 0) * 1e6;
const driftText = (c) => `${ppm(c) >= 0 ? "+" : "−"}${Math.abs(ppm(c)).toFixed(0)} ppm`;

function ticks() {
  const steps = [1, 2, 5, 10, 15, 30, 60, 120], step = steps.find((s) => s * S.px >= 64) || 120;
  const out = [];
  for (let t = Math.ceil(S.t0 / step) * step; t <= S.t1; t += step)
    out.push(h("div", { class: "tk", style: `left:${X(t)}px` }, fmt(t).replace(/\.0$/, "")));
  return out;
}

function build() {
  const d = S.data, inner = $("#inner"), W = X(S.t1);
  inner.textContent = "";
  inner.style.width = `${LABEL_W() + W}px`;
  const track = (cls, ...k) => h("div", { class: `track ${cls || ""}`, style: `width:${W}px` }, ...k);
  let i = 0;
  const row = (cls, label, trk) => h("div", { class: `row ${cls}`, style: `--i:${i++}` }, label, trk);

  inner.append(row("ruler", h("div", { class: "lbl" }, h("span", {}, S.mode === "sync" ? "Event time" : "Clip time")), track("", ...ticks())));

  const rail = track("");
  d.conflicts.forEach((c, ci) => {
    const es = c.values.flatMap((v) => v.entries.map((k) => d.entries[k]));
    const a = Math.min(...es.map((e) => e.start)), b = Math.max(...es.map((e) => e.end));
    const desc = c.values.map((v) => `${v.entries.map((k) => d.entries[k].cite).join(", ")} says ${v.value}`).join("; ");
    rail.append(h("div", { class: "span-bar", style: `left:${X(a)}px;width:${Math.max(4, X(b) - X(a))}px;top:34px` }));
    const f = h("button", { type: "button", class: "flag", "data-cf": ci, style: `left:${X(a)}px`, "aria-label": `Disagreement on ${pretty(c.key)}: ${desc}`, title: desc, onclick: () => pickConflict(ci, a) });
    f.innerHTML = FLAG_SVG;
    f.append(pretty(c.key));
    rail.append(f);
  });
  inner.append(row("rail", h("div", { class: "lbl" }, h("strong", {}, "Conflicts"), h("span", {}, `${d.conflicts.length} flagged`)), rail));

  S.placed.forEach((c) => {
    const shift = h("div", { class: "shift", "data-clip": c.id, style: `transform:${shiftFor(c)}` },
      h("div", { class: "ext", style: `left:0;width:${c.duration * S.px}px` }));
    d.entries.forEach((e, k) => {
      if (e.clip !== c.id) return;
      const w = Math.max(6, (e.local_end - e.local_start) * S.px);
      const cf = S.conflictOf.has(k);
      shift.append(h("button", { type: "button", class: `seg-blk${cf ? " conflict" : ""}`, "data-i": k, style: `left:${e.local_start * S.px}px;width:${w}px;--c:${S.color[c.id]}`,
        title: `${e.text} — ${e.cite}`, "aria-label": `${e.text}. ${e.cite}, event time ${e.t}${cf ? ". Conflicting claim" : ""}`,
        onclick: () => jump(e.start, k) }, w > 64 ? e.text : ""));
    });
    c.sound_events.forEach((s) => shift.append(h("span", { class: "snd", title: `${s.label} @ ${fmt(s.t)}`, style: `left:${s.t * S.px}px` })));
    const lbl = h("div", { class: "lbl", style: `--c:${S.color[c.id]}` },
      h("strong", {}, h("i", { class: "dot" }), h("span", { class: "pre" }, "Clip "), c.id),
      h("span", { class: "off" }, c.hops === 0 ? "reference" : `${c.offset >= 0 ? "+" : "−"}${Math.abs(c.offset).toFixed(1)} s`),
      Math.abs(ppm(c)) >= 0.5 ? h("span", { class: "drift", title: `Clock runs ${driftText(c)} relative to event time; lane stretched to match` }, driftText(c)) : null,
      h("span", { class: "fn" }, c.device));
    inner.append(row("", lbl, track("", shift)));
    shift.parentElement.style.setProperty("--c", S.color[c.id]);
  });

  // matched sound events shared by 2+ clips: guide lines once synced
  const byLabel = {}, sounds = [];
  S.placed.forEach((c) => c.sound_events.forEach((s) => (byLabel[s.label] ||= []).push({ c: c.id, g: toGlobal(c, s.t) })));
  Object.entries(byLabel).forEach(([label, evs]) => {
    evs.sort((a, b) => a.g - b.g);
    let grp = [];
    const flush = () => {
      if (new Set(grp.map((e) => e.c)).size > 1) {
        const g = grp.reduce((s, e) => s + e.g, 0) / grp.length;
        inner.append(h("div", { class: "guide", style: `left:${LABEL_W() + X(g)}px`, "aria-hidden": "true" }));
        sounds.push({ g, label });
      }
      grp = [];
    };
    evs.forEach((e) => { if (grp.length && e.g - grp[grp.length - 1].g > 0.35) flush(); grp.push(e); });
    flush();
  });

  sounds.sort((a, b) => a.g - b.g);
  const snd = track("snd-track");
  sounds.forEach((o, k) => snd.append(h("span", { class: "sl", style: `left:${X(o.g)}px;top:${6 + (k % 3) * 18}px` }, o.label.replace(/_/g, " "))));
  inner.append(row("sounds", h("div", { class: "lbl" }, h("span", {}, "Matched sounds")), snd));

  const grip = h("div", { class: "ph-grip", id: "ph", role: "slider", tabindex: "0", "aria-label": "Playhead", "aria-orientation": "horizontal" });
  inner.append(h("div", { class: "ph", id: "phl" }, grip));
  applyMarks();
}

function applyMarks() {
  document.querySelectorAll(".seg-blk").forEach((b) => {
    const i = +b.dataset.i;
    b.classList.toggle("cited", S.cited.has(i));
    b.classList.toggle("anchor", i === S.anchor);
    b.classList.toggle("sel", i === S.sel);
  });
  document.querySelectorAll(".flag").forEach((f) => f.classList.toggle("sel", +f.dataset.cf === S.cf));
  document.querySelectorAll(".cf").forEach((f) => f.classList.toggle("sel", +f.dataset.cf === S.cf));
}

/* ---------- playhead ---------- */
function setT(t, reveal = false) {
  S.t = clamp(t, S.t0, S.t1);
  const ph = $("#phl"), g = $("#ph");
  if (ph) ph.style.left = `${LABEL_W() + X(S.t)}px`;
  $("#clock").textContent = fmt(S.t);
  if (g) {
    g.setAttribute("aria-valuemin", S.t0); g.setAttribute("aria-valuemax", S.t1);
    g.setAttribute("aria-valuenow", S.t.toFixed(1)); g.setAttribute("aria-valuetext", `${fmt(S.t)} event time`);
  }
  if (reveal) {
    const sc = $("#scroll"), x = LABEL_W() + X(S.t);
    if (x < sc.scrollLeft + LABEL_W() + 24 || x > sc.scrollLeft + sc.clientWidth - 24)
      sc.scrollTo({ left: x - sc.clientWidth / 2, behavior: reduce.matches ? "auto" : "smooth" });
  }
  atPlayhead();
}

function atPlayhead() {
  const box = $("#at"), d = S.data;
  box.textContent = "";
  S.placed.forEach((c) => {
    const lt = toLocal(c, S.t);
    let body, meta = "", tags = [];
    if (lt < 0 || lt > c.duration) { body = h("p", { class: "muted" }, "Not recording at this moment."); }
    else {
      const k = d.entries.findIndex((e) => e.clip === c.id && lt >= e.local_start && lt <= e.local_end);
      const near = c.sound_events.filter((s) => Math.abs(s.t - lt) <= 1);
      near.forEach((s) => tags.push(h("span", { class: "tag snd-t" }, s.label.replace(/_/g, " "))));
      if (k >= 0) {
        const e = d.entries[k];
        if (S.conflictOf.has(k)) tags.push(h("span", { class: "tag flag-t" }, "CONFLICT"));
        body = h("p", {}, e.text, ...tags);
        meta = h("div", { class: "m" }, e.cite);
      } else { body = h("p", { class: "muted" }, "No speech noted.", ...tags); meta = h("div", { class: "m" }, `${c.id} @ ${fmt(lt)}`); }
    }
    box.append(h("div", { class: "at-row", style: `--c:${S.color[c.id]}` }, h("i", { class: "dot" }), h("div", {}, body, meta)));
  });
  d.unplaced.forEach((u) => box.append(h("div", { class: "at-row", style: `--c:${S.color[u.clip]}` }, h("i", { class: "dot" }), h("p", { class: "muted" }, `Clip ${u.clip} is unplaced, so it has no moment here.`))));
}

function jump(t, entryIdx = -1) {
  if (S.mode !== "sync") setMode("sync");
  S.sel = entryIdx;
  setT(t, true);
  applyMarks();
}

function scrollToClip(id) {
  const r = document.querySelector(`.shift[data-clip="${id}"]`)?.closest(".row");
  if (!r) return;
  r.scrollIntoView({ block: "center", behavior: reduce.matches ? "auto" : "smooth" });
  r.classList.remove("pulse"); void r.offsetWidth; r.classList.add("pulse");
}
function pickConflict(ci, t) { S.cf = ci; jump(t); document.querySelector(`.cf[data-cf="${ci}"]`)?.scrollIntoView({ block: "nearest", behavior: reduce.matches ? "auto" : "smooth" }); }

function setMode(m) {
  S.mode = m;
  $("#timeline").classList.toggle("raw", m === "raw");
  $("#m-raw").setAttribute("aria-pressed", m === "raw");
  $("#m-sync").setAttribute("aria-pressed", m === "sync");
  document.querySelectorAll(".shift").forEach((el) => { el.style.transform = shiftFor(S.placed.find((c) => c.id === el.dataset.clip)); });
  document.querySelector(".ruler .lbl span").textContent = m === "sync" ? "Event time" : "Clip time";
  $("#hint").textContent = m === "sync"
    ? "Drag the playhead, click the ruler, or use ← → (Shift for 10 s). Flags mark where clips disagree."
    : "Every clip drawn from its own 0:00. Switch to Synced to slide each by its measured offset and watch the sounds line up.";
  $("#ph")?.setAttribute("tabindex", m === "sync" ? "0" : "-1");
}

function zoom(f) {
  const sc = $("#scroll"), center = S.t0 + (sc.scrollLeft + sc.clientWidth / 2 - LABEL_W()) / S.px;
  S.fit = false;
  S.px = clamp(S.px * f, S.fitPx, 40);
  if (Math.abs(S.px - S.fitPx) < 0.01) S.fit = true;
  build(); setT(S.t);
  sc.scrollLeft = LABEL_W() + X(center) - sc.clientWidth / 2;
}

function wire() {
  const inner = $("#inner"), sc = $("#scroll");
  $("#m-raw").onclick = () => setMode("raw");
  $("#m-sync").onclick = () => setMode("sync");
  $("#z-in").onclick = () => zoom(1.5);
  $("#z-out").onclick = () => zoom(1 / 1.5);
  $("#z-fit").onclick = () => { S.fit = true; fitZoom(); build(); setT(S.t); sc.scrollLeft = 0; };
  addEventListener("resize", () => { if (!S.fit) return; fitZoom(); build(); setT(S.t); });

  let drag = false;
  const at = (ev) => { const r = inner.getBoundingClientRect(); setT(S.t0 + (ev.clientX - r.left - LABEL_W()) / S.px);
    const b = sc.getBoundingClientRect();
    if (ev.clientX > b.right - 36) sc.scrollLeft += 14; else if (ev.clientX < b.left + LABEL_W() + 36) sc.scrollLeft -= 14; };
  inner.addEventListener("pointerdown", (ev) => {
    if (S.mode !== "sync" || ev.button > 0) return;
    const onGrip = ev.target.closest(".ph-grip");
    if (!onGrip && (ev.target.closest("button") || ev.target.closest(".lbl"))) return;
    drag = true; inner.setPointerCapture(ev.pointerId); at(ev); $("#ph").focus({ preventScroll: true }); ev.preventDefault();
  });
  inner.addEventListener("pointermove", (ev) => { if (drag) at(ev); });
  const end = () => { drag = false; };
  inner.addEventListener("pointerup", end); inner.addEventListener("pointercancel", end);
  inner.addEventListener("keydown", (ev) => {
    if (!ev.target.classList.contains("ph-grip") || S.mode !== "sync") return;
    const big = ev.shiftKey ? 10 : 1;
    const m = { ArrowRight: big, ArrowUp: big, ArrowLeft: -big, ArrowDown: -big, PageUp: 10, PageDown: -10 }[ev.key];
    if (m != null) { setT(S.t + m, true); ev.preventDefault(); }
    else if (ev.key === "Home") { setT(S.t0, true); ev.preventDefault(); }
    else if (ev.key === "End") { setT(S.t1, true); ev.preventDefault(); }
  });

  $("#ask").addEventListener("submit", (ev) => { ev.preventDefault(); ask($("#q").value.trim() || $("#q").placeholder); });
}

/* ---------- query ---------- */
function citeBtn(c) {
  return h("button", { type: "button", class: "cite", title: "Jump to this moment", onclick: () => jump(c.global_time, c.index) }, `${c.clip} @ ${fmt(c.clip_time)}`);
}
let askSeq = 0;
async function ask(q) {
  const seq = ++askSeq;
  let r = null;
  if (S.api) {
    r = await queryApi(S.api, q, fetch);
    if (seq !== askSeq) return;   // a newer question superseded this one
    if (r) banner(null);
    else banner(`API at ${S.api} did not answer. This answer was computed in the browser from the loaded timeline.`);
  }
  if (!r) r = answer(S.data, q);
  const box = $("#answer");
  box.textContent = "";
  S.cited = new Set(); S.anchor = -1;
  if (!r.ok) {
    box.append(h("div", { class: "ans err", role: "status" }, h("h3", {}, "No answer"), h("p", { class: "ans-anchor" }, r.error[0].toUpperCase() + r.error.slice(1) + "."),
      r.unplaced_mentions?.length ? h("p", { class: "side" }, `Only mentioned in unplaced clip ${r.unplaced_mentions.join(", ")}. It can't be ordered against the others, so nothing is guessed.`) : null));
    applyMarks(); return;
  }
  S.anchor = r.anchor.index; r.before.forEach((c) => S.cited.add(c.index)); r.same_moment.forEach((c) => S.cited.add(c.index));
  const steps = r.before.map((c) => h("li", { class: "step" }, citeBtn(c), h("span", { class: "muted" }, `t=${fmt(c.global_time)}`), h("span", {}, c.text), S.conflictOf.has(c.index) ? h("span", { class: "tag flag-t" }, "CONFLICT") : null));
  box.append(h("div", { class: "ans" },
    h("h3", {}, `Before “${r.event}”`),
    h("p", { class: "ans-anchor" }, r.anchor.text, " ", citeBtn(r.anchor)),
    steps.length ? h("ol", { class: "steps" }, steps) : h("p", { class: "muted" }, "Nothing earlier on the placed clips."),
    r.same_moment.length ? h("p", { class: "side" }, "Same moment, other angles: ", ...r.same_moment.flatMap((c) => [citeBtn(c), " ", h("span", {}, c.text), " "])) : null,
    r.unplaced_mentions.length ? h("p", { class: "side" }, `Also mentioned in unplaced clip ${r.unplaced_mentions.join(", ")}; it can't be ordered, so it isn't in this answer.`) : null));
  jump(r.anchor.global_time, r.anchor.index);
}

/* ---------- panels ---------- */
function tray() {
  const d = S.data, box = $("#tray");
  $("#tray-sub").textContent = d.unplaced.length ? "Kept out of the timeline and every answer. Never placed by guess." : "";
  if (!d.unplaced.length) { box.append(h("p", { class: "empty" }, "Every clip found a trusted link. Nothing is held back.")); return; }
  d.unplaced.forEach((u) => box.append(h("div", { class: "card", style: `--c:${S.color[u.clip]}` },
    h("h3", {}, h("i", { class: "dot" }), `Clip ${u.clip}`, h("span", { class: "muted", style: "font-weight:400" }, u.device)),
    h("p", { class: "why" }, h("b", {}, "Why: "), u.reason, "."),
    h("ul", { class: "held" }, u.texts.map((t) => h("li", {}, t))))));
}

function conflicts() {
  const d = S.data, box = $("#conf");
  if (!d.conflicts.length) box.append(h("p", { class: "empty" }, "No overlapping clips disagree."));
  d.conflicts.forEach((c, ci) => {
    const first = Math.min(...c.values.flatMap((v) => v.entries.map((k) => d.entries[k].start)));
    box.append(h("div", { class: "cf", "data-cf": ci },
      h("h3", {}, `${pretty(c.key)} — clips disagree`),
      h("div", { class: "vs" }, c.values.map((v) => v.entries.map((k) => {
        const e = d.entries[k];
        return h("div", { style: `--c:${S.color[e.clip]}` }, h("b", {}, v.value), ` — “${e.text}” `,
          h("button", { type: "button", class: "cite", onclick: () => { S.cf = ci; jump(e.start, k); } }, e.cite), " ", h("span", { class: "muted" }, `t=${e.t}`));
      }))),
      h("p", { class: "side muted", style: "margin:10px 0 0;font-size:13px" }, `Both shown. Neither is chosen. `, h("button", { type: "button", class: "chip", onclick: () => pickConflict(ci, first) }, "Show on timeline"))));
  });
}

function links() {
  const d = S.data, box = $("#links");
  d.links.forEach((k) => box.append(h("div", { class: "lk" },
    h("span", { class: "big" }, `${k.a} → ${k.b}`),
    h("span", {}, `${k.d >= 0 ? "+" : "−"}${Math.abs(k.d).toFixed(2)} s`),
    h("span", { class: "m" }, `${k.score} matched sound events · worst residual ${k.residual.toFixed(2)} s`))));
  const root = S.placed.find((c) => c.hops === 0);
  if (root) box.append(h("p", { class: "empty", style: "margin-top:12px;font-size:13px" }, `Clip ${root.id} is the reference. Others are chained from it.`));
}

boot();
