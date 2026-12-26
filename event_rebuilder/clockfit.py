"""Joint least-squares fit of per-clip clock offset + drift over all link cycles.

Clip clock model: global(t) = offset + (1 + drift) * t   (t = clip-local seconds).
Every matched sound event pair (a@ta, b@tb) says global_a(ta) == global_b(tb).
All pairs from all links are solved together, so a cycle of links (A-B-C-A) is
reconciled instead of trusting only the spanning tree. Stdlib only.
"""
from collections import deque

SIGMA_OBS = 0.05      # s, nominal event timing noise
SIGMA_DRIFT = 5e-4    # prior on drift (500 ppm); keeps short/ill-posed clips at ~0
MAX_DRIFT = 0.01      # |drift| above 1% is implausible for a phone clock


def clock(offset, drift=0.0):
    return lambda t: offset + (1.0 + drift) * t


def match_events(a, b, ga, gb, tol):
    """One-to-one same-label event pairs (ta, tb) with |ga(ta) - gb(tb)| <= tol."""
    cand = []
    for i, ea in enumerate(a.sound_events):
        g = ga(ea.t)
        for j, eb in enumerate(b.sound_events):
            if ea.label == eb.label:
                r = abs(g - gb(eb.t))
                if r <= tol:
                    cand.append((r, i, j))
    cand.sort()
    ui, uj, out = set(), set(), []
    for _, i, j in cand:
        if i not in ui and j not in uj:
            ui.add(i), uj.add(j)
            out.append((a.sound_events[i].t, b.sound_events[j].t))
    return out


def _gauss(M, v):
    n = len(v)
    A = [row[:] + [v[i]] for i, row in enumerate(M)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(A[r][c]))
        if abs(A[p][c]) < 1e-12:
            raise ZeroDivisionError("singular")
        A[c], A[p] = A[p], A[c]
        for r in range(c + 1, n):
            f = A[r][c] / A[c][c]
            if f:
                for k in range(c, n + 1):
                    A[r][k] -= f * A[c][k]
    x = [0.0] * n
    for r in range(n - 1, -1, -1):
        x[r] = (A[r][n] - sum(A[r][k] * x[k] for k in range(r + 1, n))) / A[r][r]
    return x


def solve(obs, clips, root, tol, fit_drift=True, pinned=frozenset()):
    """obs: [(a, ta, b, tb)]. Returns {clip: (offset, drift)} or None if ill-posed.

    Huber-reweighted least squares. Root is the fixed reference (0, 0).
    """
    free = sorted(c for c in clips if c != root)
    idx = {c: i for i, c in enumerate(free)}
    nd = lambda c: fit_drift and c not in pinned
    col, n = {}, 0
    for c in free:
        col[c] = [n, n + 1 if nd(c) else None]
        n += 2 if nd(c) else 1
    if not n:
        return {root: (0.0, 0.0)}
    rows = []   # (coeffs {col: v}, rhs, base_weight)
    for a, ta, b, tb in obs:
        co = {}
        for c, t, s in ((a, ta, 1.0), (b, tb, -1.0)):
            if c == root:
                continue
            co[col[c][0]] = co.get(col[c][0], 0.0) + s
            if col[c][1] is not None:
                co[col[c][1]] = co.get(col[c][1], 0.0) + s * t
        rows.append((co, tb - ta, 1.0 / SIGMA_OBS))
    prior = [({col[c][1]: 1.0}, 0.0, 1.0 / SIGMA_DRIFT) for c in free if col[c][1] is not None]
    w = [1.0] * len(rows)
    k = tol / 2
    x = None
    for _ in range(6):
        M = [[0.0] * n for _ in range(n)]
        v = [0.0] * n
        for (co, y, s), wi in list(zip(rows, w)) + [(p, 1.0) for p in prior]:
            ww = wi * s * s
            for i, ci in co.items():
                v[i] += ww * ci * y
                for j, cj in co.items():
                    M[i][j] += ww * ci * cj
        try:
            x = _gauss(M, v)
        except ZeroDivisionError:
            return None
        res = [sum(ci * x[i] for i, ci in co.items()) - y for co, y, _ in rows]
        w = [1.0 if abs(r) <= k else k / abs(r) for r in res]
    out = {root: (0.0, 0.0)}
    for c in free:
        out[c] = (x[col[c][0]], x[col[c][1]] if col[c][1] is not None else 0.0)
    return out


def _residuals(obs, params):
    return [clock(*params[a])(ta) - clock(*params[b])(tb) for a, ta, b, tb in obs]


def _connected(ids, edges):
    ids = list(ids)
    adj = {c: set() for c in ids}
    for a, b in edges:
        adj[a].add(b), adj[b].add(a)
    seen, q = {ids[0]}, deque([ids[0]])
    while q:
        for y in adj[q.popleft()] - seen:
            seen.add(y), q.append(y)
    return len(seen) == len(ids)


def _fit(obs, ids, root, tol, fit_drift):
    """Solve; pin clips whose drift is implausible and re-solve."""
    pinned = set()
    for _ in range(3):
        p = solve(obs, ids, root, tol, fit_drift, frozenset(pinned))
        if p is None:
            return None
        bad = {c for c, (_, d) in p.items() if abs(d) > MAX_DRIFT} - pinned
        if not bad:
            return p
        pinned |= bad
    return p


def refine(clips, out, links, root, tol=0.25, fit_drift=True, max_iter=8):
    """Refine placements in place (out: {id: Placement}); returns nothing.

    1) per-link matches at the link's own constant offset; prune links that
       contradict the rest of a cycle (weakest evidence first, never a bridge);
    2) re-match with the joint clock model so late events of a drifting clip
       are recovered, and re-solve until stable.
    Falls back to the spanning-tree offsets if the system is ill-posed.
    """
    byid = {c.clip_id: c for c in clips}
    ids = [i for i, p in out.items() if p.placed]
    live = [k for k in links if k.a in ids and k.b in ids]
    pairs = {}
    for k in live:
        if k.source == "audio":
            # one pseudo-observation at a shared instant (t_a - t_b = d, both >= 0):
            # pins the offset without inventing event-level evidence or drift info
            pairs[id(k)] = [(max(k.d, 0.0), max(-k.d, 0.0))]
        else:
            pairs[id(k)] = match_events(byid[k.a], byid[k.b], lambda t: t,
                                        lambda t, d=k.d: t + d, tol)
    # drop links whose own matches vanished
    live = [k for k in live if pairs[id(k)]]
    for k in live:
        k.used = True

    def build(ls):
        return [(k.a, ta, k.b, tb) for k in ls for ta, tb in pairs[id(k)]]

    def fit(ls):
        o = build(ls)
        return o, _fit(o, ids, root, tol, fit_drift)

    # ---- phase 1: cycle consistency pruning
    obs, params = fit(live)
    if params is None:
        return
    for _ in range(len(live)):
        worst = max((abs(r) for r in _residuals(obs, params)), default=0.0)
        if worst <= tol:
            break
        cands = sorted(live, key=lambda k: (k.score, -k.residual, k.a, k.b))
        for k in cands:
            rest = [x for x in live if x is not k]
            if not _connected(ids, [(x.a, x.b) for x in rest]):
                continue
            o2, p2 = fit(rest)
            if p2 is not None and max((abs(r) for r in _residuals(o2, p2)), default=0.0) < worst:
                k.used = False
                live, obs, params = rest, o2, p2
                break
        else:
            break
    # ---- phase 2: model-guided re-matching
    for _ in range(max_iter):
        new = {}
        for k in live:
            if k.source == "audio":
                continue
            ga, gb = clock(*params[k.a]), clock(*params[k.b])
            m = match_events(byid[k.a], byid[k.b], ga, gb, tol)
            new[id(k)] = m or pairs[id(k)]
        pairs.update(new)
        obs2, p2 = fit(live)
        if p2 is None:
            break
        delta = max(abs(p2[c][0] - params[c][0]) + abs(p2[c][1] - params[c][1]) * 1e3
                    for c in ids)
        obs, params = obs2, p2
        if delta < 1e-6:
            break
    # ---- write back
    res = _residuals(obs, params)
    per_clip = {c: [] for c in ids}
    for (a, _, b, _), r in zip(obs, res):
        per_clip[a].append(r), per_clip[b].append(r)
    for c in ids:
        out[c].offset, out[c].drift = round(params[c][0], 6) + 0.0, round(params[c][1], 9) + 0.0
        out[c].obs = len(per_clip[c])
        out[c].rms = round((sum(r * r for r in per_clip[c]) / len(per_clip[c])) ** 0.5, 6) if per_clip[c] else 0.0
        out[c].fitted = True
    for k in links:
        rs = [clock(*params[k.a])(ta) - clock(*params[k.b])(tb)
              for ta, tb in pairs.get(id(k), [])] if k in live else []
        k.obs = len(rs)
        k.rms = round((sum(r * r for r in rs) / len(rs)) ** 0.5, 6) if rs else 0.0
        if k not in live:
            k.used = False
