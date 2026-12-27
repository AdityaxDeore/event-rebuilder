// Scroll + drag "line the clips up" figure and quiet scroll reveals.
// Everything here is decoration over data the page already has: bar positions come from the
// measured per-clip offsets, unplaced clips never move. Reduced motion: no scroll-linked
// animation and no reveals; the figure starts (and stays) in the flat, synced state, and the
// slider still works because the user is driving it.
const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));

export function initFx(S, { scrollToClip }) {
  const reduce = matchMedia("(prefers-reduced-motion: reduce)");
  document.documentElement.classList.add("fx");
  buildStack(S, reduce, scrollToClip);
  reveals(reduce);
  progressBar(reduce);
}

function el(tag, cls, attrs = {}) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  return n;
}

function buildStack(S, reduce, scrollToClip) {
  const host = document.querySelector("#stack");
  if (!host || !S.placed.length) return;
  const span = Math.max(1, S.t1 - S.t0);
  const all = S.data.clips;
  const fig = host.querySelector(".stack-fig");
  fig.textContent = "";
  const guides = el("div", "stack-guides");
  fig.append(guides);
  const lanes = all.map((c, i) => {
    const lane = el(c.placed ? "button" : "div", `lane${c.placed ? "" : " lane-un"}`,
      { style: `--c:${S.color[c.id]};--z:${i};--w:${(c.duration / span) * 100}%` });
    if (c.placed) {
      lane.type = "button";
      lane.setAttribute("aria-label", `Clip ${c.id}, offset ${c.offset >= 0 ? "+" : ""}${c.offset.toFixed(1)} seconds. Jump to its timeline row`);
      lane.addEventListener("click", (e) => { e.stopPropagation(); scrollToClip(c.id); });
      lane.addEventListener("pointerdown", (e) => e.stopPropagation());
    } else {
      lane.title = c.reason || "No trusted link";
    }
    const bar = el("span", "lane-bar");
    bar.append(el("b", "lane-id"));
    bar.firstChild.textContent = c.id;
    (c.sound_events || []).forEach((s) => {
      const d = el("i", "lane-snd", { style: `left:${(s.t / c.duration) * 100}%` });
      bar.append(d);
    });
    lane.append(bar);
    fig.append(lane);
    return { c, lane };
  });

  // Labels heard in 2+ placed clips line up when synced: draw one guide per shared label.
  const heard = new Map();
  S.placed.forEach((c) => (c.sound_events || []).forEach((s) => {
    const g = c.offset + s.t * (1 + (c.drift || 0));
    (heard.get(s.label) || heard.set(s.label, []).get(s.label)).push({ c: c.id, g });
  }));
  const shared = [...heard].filter(([, h]) => new Set(h.map((x) => x.c)).size > 1)
    .map(([label, h]) => ({ label, at: clamp((h.reduce((a, x) => a + x.g, 0) / h.length - S.t0) / span) * 100 }))
    .sort((a, b) => a.at - b.at);
  let lastLabel = -99;
  for (const g of shared) {       // label a guide only if there is room; the line is always drawn
    const room = g.at - lastLabel >= 15;
    if (room) lastLabel = g.at;
    guides.append(el("span", "stack-guide", { style: `left:${g.at}%`, ...(room ? { "data-l": g.label.replace(/_/g, " ") } : {}) }));
  }

  const readout = host.querySelector(".stack-read");
  let p = reduce.matches ? 1 : 0, manual = false, visible = true, raf = 0;
  const paint = () => {
    raf = 0;
    host.style.setProperty("--p", p.toFixed(4));
    lanes.forEach(({ c, lane }) => {
      const x = c.placed ? ((c.offset - S.t0) / span) * p : 0;
      lane.style.setProperty("--x", `${(x * 100).toFixed(3)}%`);
    });
    host.setAttribute("aria-valuenow", Math.round(p * 100));
    host.setAttribute("aria-valuetext", p > 0.98 ? "Synced" : p < 0.02 ? "As recorded" : `${Math.round(p * 100)}% aligned`);
    readout.textContent = p > 0.98 ? "synced" : p < 0.02 ? "as recorded" : `${Math.round(p * 100)}% aligned`;
  };
  const set = (v) => { p = clamp(v); if (!raf) raf = requestAnimationFrame(paint); };
  const fromScroll = () => set(scrollY / (innerHeight * 0.5));

  if (!reduce.matches) {
    new IntersectionObserver(([e]) => { visible = e.isIntersecting; }, { threshold: 0 }).observe(host);
    addEventListener("scroll", () => { if (visible && !manual) fromScroll(); manual = false; }, { passive: true });
    fromScroll();
  }
  const a = parseFloat(new URLSearchParams(location.search).get("align"));   // shareable: ?align=0..1
  if (a >= 0 && a <= 1) { manual = true; set(a); }
  reduce.addEventListener?.("change", () => { if (reduce.matches) set(1); });

  // Drag across the figure, or use the keyboard, to set the alignment yourself.
  const dragTo = (e) => { const r = fig.getBoundingClientRect(); manual = true; set((e.clientX - r.left) / r.width); };
  host.addEventListener("pointerdown", (e) => {
    if (e.button) return;
    host.setPointerCapture(e.pointerId); host.classList.add("drag"); dragTo(e);
  });
  host.addEventListener("pointermove", (e) => { if (host.hasPointerCapture(e.pointerId)) dragTo(e); });
  const end = (e) => { host.classList.remove("drag"); if (host.hasPointerCapture?.(e.pointerId)) host.releasePointerCapture(e.pointerId); };
  host.addEventListener("pointerup", end); host.addEventListener("pointercancel", end);
  host.addEventListener("keydown", (e) => {
    const step = e.shiftKey ? 0.25 : 0.1;
    const k = { ArrowRight: p + step, ArrowUp: p + step, ArrowLeft: p - step, ArrowDown: p - step, Home: 0, End: 1 }[e.key];
    if (k == null) return;
    e.preventDefault(); manual = true; set(k);
  });
  paint();
}

function reveals(reduce) {
  const items = document.querySelectorAll(".tray, .grid3 .panel, .foot");
  if (reduce.matches || !("IntersectionObserver" in window)) return;
  items.forEach((n, i) => { n.classList.add("rv"); n.style.setProperty("--rv", `${(i % 3) * 70}ms`); });
  const io = new IntersectionObserver((es) => es.forEach((e) => {
    if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); }
  }), { rootMargin: "0px 0px -8% 0px" });
  items.forEach((n) => io.observe(n));
}

function progressBar(reduce) {
  const bar = document.querySelector("#progress");
  if (!bar || reduce.matches) return;
  let raf = 0;
  const upd = () => {
    raf = 0;
    const max = document.documentElement.scrollHeight - innerHeight;
    bar.style.transform = `scaleX(${max > 0 ? clamp(scrollY / max) : 0})`;
  };
  addEventListener("scroll", () => { raf ||= requestAnimationFrame(upd); }, { passive: true });
  upd();
}
