import random
import unittest
from pathlib import Path

from event_rebuilder.ingest import load_dir
from event_rebuilder.models import Clip, Segment, SoundEvent
from event_rebuilder.query import answer
from event_rebuilder.sync import place_clips
from event_rebuilder.timeline import build_timeline

SAMPLE = Path(__file__).resolve().parent.parent / "data" / "sample"


def synth(truth, events, dur, noise=0.02, seed=1):
    """truth {cid: (offset, drift)}; events [(global_t, label, [cids that hear it])].
    Local time inverts global = offset + (1+drift)*local."""
    rnd = random.Random(seed)
    clips = {c: Clip(c, c, "d", dur) for c in truth}
    for g, label, who in events:
        for c in who:
            o, r = truth[c]
            t = (g - o) / (1 + r) + rnd.gauss(0, noise)
            if 0 <= t <= dur:
                clips[c].sound_events.append(SoundEvent(t, label))
    return list(clips.values())


def events(n, lo, hi, who, prefix="e"):
    step = (hi - lo) / (n - 1)
    return [(lo + i * step, f"{prefix}{i}", who) for i in range(n)]


class DriftRecovery(unittest.TestCase):
    def test_single_drifting_clip_recovered(self):
        truth = {"A": (0.0, 0.0), "B": (50.0, 300e-6)}   # 0.54 s skew by 1800 s: > tol
        clips = synth(truth, events(14, 60, 1800, "AB"), dur=1800)
        pl, _ = place_clips(clips)
        self.assertAlmostEqual(pl["B"].drift, 300e-6, delta=30e-6)
        self.assertAlmostEqual(pl["B"].offset, 50.0, delta=0.05)
        self.assertTrue(pl["B"].fitted)
        # offset-only is visibly wrong at the far end; the drift fit is not
        flat, _ = place_clips(clips, fit_drift=False)
        for t in (10.0, 900.0, 1700.0):
            tru = truth["B"][0] + (1 + truth["B"][1]) * t
            self.assertLess(abs(pl["B"].to_global(t) - tru), 0.08)
        far = truth["B"][0] + (1 + truth["B"][1]) * 1700
        self.assertGreater(abs(flat["B"].to_global(1700) - far), 0.15)

    def test_chain_with_opposite_drifts(self):
        truth = {"A": (0.0, 0.0), "B": (40.0, -250e-6), "C": (-30.0, 400e-6)}
        ev = events(12, 50, 1500, "AB", "ab") + events(12, 80, 1550, "BC", "bc")
        pl, _ = place_clips(synth(truth, ev, dur=1700, seed=3))
        for c, (o, r) in truth.items():
            if c == "A":
                continue   # root may be any clip; check relative below
        # root is the reference clock; compare clock *relative* to it
        root = next(c for c, p in pl.items() if p.hops == 0)
        ro, rr = truth[root]
        for c, (o, r) in truth.items():
            for t in (0.0, 800.0, 1600.0):
                g_true = o + (1 + r) * t
                # truth expressed in root-local time -> reference global frame
                ref = (g_true - ro) / (1 + rr)
                self.assertLess(abs(pl[c].to_global(t) - ref), 0.1, (c, t))

    def test_driftless_stays_flat(self):
        truth = {"A": (0.0, 0.0), "B": (25.0, 0.0)}
        pl, _ = place_clips(synth(truth, events(10, 30, 900, "AB"), dur=1000, seed=7))
        self.assertLess(abs(pl["B"].drift), 25e-6)

    def test_short_span_does_not_invent_drift(self):
        truth = {"A": (0.0, 0.0), "B": (10.0, 0.0)}
        clips = synth(truth, events(2, 100, 105, "AB"), dur=300, noise=0.04, seed=5)
        pl, _ = place_clips(clips)
        self.assertLess(abs(pl["B"].drift), 2e-3)
        self.assertAlmostEqual(pl["B"].offset, 10.0, delta=0.3)


class CycleConsistency(unittest.TestCase):
    TRUTH = {"A": (0.0, 0.0), "B": (35.0, 200e-6), "C": (-20.0, -150e-6)}

    def triangle(self, seed=11):
        ev = (events(8, 40, 1400, "AB", "ab") + events(8, 60, 1450, "BC", "bc")
              + events(8, 50, 1420, "AC", "ac"))
        return synth(self.TRUTH, ev, dur=1600, seed=seed)

    def test_every_link_agrees_with_fitted_clocks(self):
        clips = self.triangle()
        pl, links = place_clips(clips)
        self.assertEqual(len(links), 3)
        for k in links:
            self.assertTrue(k.used)
            self.assertLess(k.rms, 0.05, (k.a, k.b))
        # the same physical event, heard by two clips, lands on the same global time
        byid = {c.clip_id: c for c in clips}
        for a, b in (("A", "B"), ("B", "C"), ("A", "C")):
            for ea in byid[a].sound_events:
                for eb in byid[b].sound_events:
                    if ea.label == eb.label:
                        self.assertLess(abs(pl[a].to_global(ea.t) - pl[b].to_global(eb.t)), 0.12)

    def test_closure_beats_spanning_tree(self):
        clips = self.triangle(seed=21)
        joint, _ = place_clips(clips)
        tree, _ = place_clips(clips, joint_fit=False)
        def total(pl):
            s = 0.0
            for c in clips:
                for d in clips:
                    if c.clip_id < d.clip_id:
                        for ea in c.sound_events:
                            for eb in d.sound_events:
                                if ea.label == eb.label:
                                    s += (pl[c.clip_id].to_global(ea.t) - pl[d.clip_id].to_global(eb.t)) ** 2
            return s
        self.assertLess(total(joint), total(tree) * 0.5)

    def test_contradicting_link_pruned_not_averaged(self):
        truth = {"A": (0.0, 0.0), "B": (35.0, 0.0), "C": (-20.0, 0.0)}
        ev = events(5, 40, 400, "AB", "ab") + events(5, 60, 420, "BC", "bc")
        clips = synth(truth, ev, dur=600, noise=0.01)
        byid = {c.clip_id: c for c in clips}
        # a 2-event A-C link that is 3 s inconsistent with the A-B-C loop
        byid["A"].sound_events += [SoundEvent(100, "z1"), SoundEvent(200, "z2")]
        byid["C"].sound_events += [SoundEvent(100 + 20 - 3, "z1"), SoundEvent(200 + 20 - 3, "z2")]
        pl, links = place_clips(clips)
        bad = next(k for k in links if {k.a, k.b} == {"A", "C"})
        self.assertFalse(bad.used)
        self.assertTrue(all(k.used for k in links if k is not bad))
        root = next(c for c, p in pl.items() if p.hops == 0)
        self.assertAlmostEqual(pl["B"].offset - pl["A"].offset, 35.0, delta=0.05)
        self.assertAlmostEqual(pl["C"].offset - pl["A"].offset, -20.0, delta=0.05)
        self.assertTrue(root)


class Downstream(unittest.TestCase):
    def test_timeline_and_query_use_corrected_times(self):
        truth = {"A": (0.0, 0.0), "B": (50.0, 300e-6)}
        ev = events(14, 60, 1800, "AB")
        clips = synth(truth, ev, dur=1800)
        # same physical moment, late in the clips, said in both
        g = 1750.0
        for c, txt in (("A", "the cake is cut"), ("B", "everyone claps for the cake")):
            o, r = truth[c]
            t = (g - o) / (1 + r)
            byid = {x.clip_id: x for x in clips}
            byid[c].segments.append(Segment(t - 1, t + 1, txt))
        tl = build_timeline(clips)
        root = next(c for c, p in tl.placements.items() if p.hops == 0)
        ref = lambda x: x if root == "A" else (x - 50) / 1.0003
        mids = [(e.clip_id, (e.start + e.end) / 2) for e in tl.entries]
        for cid, m in mids:
            self.assertAlmostEqual(m, ref(g), delta=0.1, msg=cid)
        r = answer(tl, "what happened before the cake is cut")
        self.assertTrue(r["ok"])
        self.assertEqual(len(r["same_moment"]), 1)   # B's clap lands on the same moment


class SampleCompat(unittest.TestCase):
    def test_sample_unchanged_and_driftless(self):
        pl, links = place_clips(load_dir(SAMPLE))
        for cid, off in {"A": 0.0, "B": 90.0, "C": 20.0, "E": 140.0}.items():
            self.assertAlmostEqual(pl[cid].offset, off, delta=0.01)
            self.assertAlmostEqual(pl[cid].drift, 0.0, delta=1e-6)
        self.assertFalse(pl["D"].placed)
        self.assertTrue(all(k.used for k in links))


if __name__ == "__main__":
    unittest.main()
