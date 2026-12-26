"""Estimate clip-to-clip time offsets from timestamped sound events."""
from collections import deque
from dataclasses import dataclass, field

from .audio import AudioError, match
from .clockfit import refine


@dataclass
class Link:
    a: str
    b: str
    d: float       # t_a = t_b + d
    score: int     # distinct matched events
    residual: float
    obs: int = 0          # matched event pairs in the final joint fit
    rms: float = 0.0      # rms global-time disagreement of those pairs (s)
    used: bool = True     # False = pruned as inconsistent with a link cycle
    source: str = "events"   # provenance: "events" (labelled sound events) or "audio" (fingerprint)
    votes: int = 0           # audio only: hash votes at the winning offset
    precision: float = 0.0   # audio only: +- seconds to assume


@dataclass
class Placement:
    clip_id: str
    offset: float | None = None   # global = local + offset
    hops: int = 0
    min_score: int = 0
    via: list = field(default_factory=list)
    reason: str = ""              # set when unplaced
    drift: float = 0.0            # clock rate error: global = offset + (1+drift)*local
    obs: int = 0                  # matched event pairs behind the fit
    rms: float = 0.0              # rms residual of those pairs (s)
    fitted: bool = False          # joint offset+drift fit applied (else tree offsets)
    link_sources: list = field(default_factory=list)   # per hop along via: "events" | "audio"

    @property
    def placed(self):
        return self.offset is not None

    def to_global(self, t):
        """Corrected global time for clip-local time t."""
        return self.offset + (1.0 + self.drift) * t


def estimate_link(a, b, tol=0.25, min_matches=2):
    """Offset d with t_a = t_b + d, or None if untrusted/ambiguous."""
    votes = [(ea.t - eb.t, i, j)
             for i, ea in enumerate(a.sound_events)
             for j, eb in enumerate(b.sound_events) if ea.label == eb.label]
    if not votes:
        return None

    def support(d0):
        s = [v for v in votes if abs(v[0] - d0) <= tol]
        return s, min(len({v[1] for v in s}), len({v[2] for v in s}))

    best = None
    for d0, _, _ in votes:
        s, n = support(d0)
        if best is None or n > best[0]:
            best = (n, d0, s)
    n, d0, s = best
    if n < min_matches:
        return None
    # ambiguity: a competing offset cluster with equal support
    for d1, _, _ in votes:
        if abs(d1 - d0) > 2 * tol and support(d1)[1] >= n:
            return None
    d = sum(v[0] for v in s) / len(s)
    res = max(abs(v[0] - d) for v in s)
    return Link(a.clip_id, b.clip_id, d, n, res)


def audio_links(clips, fingerprinter, skip=frozenset()):
    """Audio-fingerprint Links for clip pairs not in `skip` (set of (a, b) ids).

    Clips without audio_path, or whose audio can't be read, are silently left
    to the event path. Weak/ambiguous matches yield no link (same rule as events).
    """
    fps = {}
    for c in clips:
        if c.audio_path:
            try:
                fps[c.clip_id] = fingerprinter.fingerprint(c.audio_path, c.clip_id)
            except (AudioError, OSError):
                pass
    out = []
    for i, a in enumerate(clips):
        for b in clips[i + 1:]:
            if (a.clip_id, b.clip_id) in skip or a.clip_id not in fps or b.clip_id not in fps:
                continue
            m = match(fps[a.clip_id], fps[b.clip_id])
            if m:
                out.append(Link(a.clip_id, b.clip_id, m.d, max(m.onset_support, 1),
                                m.precision, source="audio", votes=m.votes,
                                precision=m.precision))
    return out


def place_clips(clips, tol=0.25, min_matches=2, fit_drift=True, joint_fit=True, audio=None):
    """Return ({clip_id: Placement}, [Link]). Root = best-connected clip.

    audio: optional Fingerprinter. Pairs with no trusted sound-event link get a
    second chance via audio fingerprint match (Link.source == "audio"); event
    links always win for a pair.

    Tree offsets seed a joint least-squares fit (offset + drift per clip) over
    every link, cycles included; joint_fit=False keeps the tree offsets.
    """
    links = []
    for i, a in enumerate(clips):
        for b in clips[i + 1:]:
            k = estimate_link(a, b, tol, min_matches)
            if k:
                links.append(k)
    if audio is not None:
        links += audio_links(clips, audio, {(k.a, k.b) for k in links})
    # G_x = global offset of x (global = local + G). t_a = t_b + d at the same
    # moment => G_b = G_a + d going a->b, and G_a = G_b - d going b->a.
    adj = {c.clip_id: [] for c in clips}
    for k in links:
        adj[k.a].append((k.b, k.d, k))
        adj[k.b].append((k.a, -k.d, k))
    strength = {cid: sum(k.score for _, _, k in v) for cid, v in adj.items()}
    out = {c.clip_id: Placement(c.clip_id) for c in clips}
    if not clips:
        return out, links

    # components; main = largest, then strongest, then id
    seen, comps = set(), []
    for c in sorted(clips, key=lambda c: c.clip_id):
        if c.clip_id in seen:
            continue
        comp, q = [], deque([c.clip_id])
        seen.add(c.clip_id)
        while q:
            x = q.popleft()
            comp.append(x)
            for y, _, _ in adj[x]:
                if y not in seen:
                    seen.add(y)
                    q.append(y)
        comps.append(comp)
    main = max(comps, key=lambda cp: (len(cp), sum(strength[x] for x in cp),
                                      [-ord(ch) for ch in min(cp)]))
    if len(main) == 1:
        for p in out.values():
            p.reason = "no trusted sound-event link to any other clip"
        return out, links
    root = max(main, key=lambda x: (strength[x], [-ord(ch) for ch in x]))
    out[root].offset, out[root].via = 0.0, [root]
    out[root].min_score = max(strength[root], 0)
    q = deque([root])
    while q:
        x = q.popleft()
        for y, d, k in sorted(adj[x], key=lambda t: (-t[2].score, t[0])):
            if out[y].placed:
                continue
            out[y].offset = out[x].offset + d
            out[y].hops = out[x].hops + 1
            out[y].via = out[x].via + [y]
            out[y].link_sources = out[x].link_sources + [k.source]
            out[y].min_score = (k.score if x == root
                                else min(out[x].min_score, k.score))
            q.append(y)
    if joint_fit:
        refine(clips, out, links, root, tol, fit_drift)
    for cid, p in out.items():
        if not p.placed:
            p.reason = ("no trusted sound-event link to any other clip"
                        if not adj[cid] else
                        "linked only to a separate group not connected to the main one")
    return out, links
