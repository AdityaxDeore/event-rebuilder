// Optional engine API mode: ?api=http://127.0.0.1:8792. Static files stay the fallback.
// Every function takes `fetchFn` so tests can run without a network.
export function apiBase(search) {
  const raw = new URLSearchParams(search).get("api");
  if (!raw) return null;
  try {
    const u = new URL(raw);
    if (u.protocol !== "http:" && u.protocol !== "https:") return null;
    return u.origin + u.pathname.replace(/\/+$/, "");
  } catch { return null; }
}

async function getJson(fetchFn, url, ms = 4000) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), ms);
  try {
    const r = await fetchFn(url, { signal: ctl.signal });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return await r.json();
  } finally { clearTimeout(timer); }
}

// Resolve the timeline: API first, static file second. `note` is null only when the API served it.
export async function loadTimeline(base, fetchFn, staticUrl = "timeline.json") {
  if (base) {
    try { return { data: await getJson(fetchFn, `${base}/timeline`), source: "api", note: null }; }
    catch (e) {
      return { data: await getJson(fetchFn, staticUrl), source: "static",
        note: `API at ${base} unreachable (${e.message}). Showing the bundled static timeline, not live engine data.` };
    }
  }
  return { data: await getJson(fetchFn, staticUrl), source: "static", note: null };
}

// Ask the API; on failure return null so the caller answers locally and says so.
export async function queryApi(base, q, fetchFn) {
  try {
    const r = await getJson(fetchFn, `${base}/query?q=${encodeURIComponent(q)}`);
    return r && typeof r.ok === "boolean" ? r : null;
  } catch { return null; }
}
