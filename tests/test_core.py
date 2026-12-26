import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from event_rebuilder.ingest import IngestError, load_dir, parse_clip
from event_rebuilder.models import Clip, SoundEvent
from event_rebuilder.query import answer
from event_rebuilder.sync import estimate_link, place_clips
from event_rebuilder.timeline import build_timeline

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "data" / "sample"


def clip(cid, evs):
    return Clip(cid, cid, "d", 500, sound_events=[SoundEvent(t, l) for t, l in evs])


class SyncTests(unittest.TestCase):
    def test_offset_found(self):
        a = clip("a", [(10, "x"), (50, "y"), (90, "z")])
        b = clip("b", [(0, "x"), (40, "y")])
        k = estimate_link(a, b)
        self.assertAlmostEqual(k.d, 10.0)
        self.assertEqual(k.score, 2)

    def test_single_match_not_trusted(self):
        self.assertIsNone(estimate_link(clip("a", [(10, "x")]), clip("b", [(0, "x")])))

    def test_noisy_within_tolerance(self):
        a = clip("a", [(10.0, "x"), (50.1, "y")])
        b = clip("b", [(0.1, "x"), (40.0, "y")])
        self.assertAlmostEqual(estimate_link(a, b).d, 10.0, delta=0.15)

    def test_ambiguous_repeating_sound_rejected(self):
        a = clip("a", [(0, "clap"), (5, "clap"), (10, "clap")])
        b = clip("b", [(0, "clap"), (5, "clap")])
        # offsets 0 and 5 both explain 2 claps -> ambiguous
        self.assertIsNone(estimate_link(a, b))

    def test_label_mismatch(self):
        self.assertIsNone(estimate_link(clip("a", [(1, "x"), (2, "y")]),
                                        clip("b", [(1, "p"), (2, "q")])))

    def test_transitive_and_unplaced(self):
        a = clip("a", [(10, "x"), (20, "y")])
        b = clip("b", [(0, "x"), (10, "y"), (30, "p"), (40, "q")])   # b = a - 10
        c = clip("c", [(5, "p"), (15, "q")])                         # c.t+25 = b.t
        d = clip("d", [(1, "solo")])
        pl, _ = place_clips([a, b, c, d])
        self.assertTrue(pl["a"].placed and pl["b"].placed and pl["c"].placed)
        self.assertAlmostEqual(pl["b"].offset - pl["a"].offset, 10.0)
        self.assertAlmostEqual(pl["c"].offset, pl["b"].offset + 25.0)
        self.assertFalse(pl["d"].placed)
        self.assertTrue(pl["d"].reason)

    def test_disconnected_group_unplaced(self):
        a = clip("a", [(1, "x"), (2, "y")])
        b = clip("b", [(1, "x"), (2, "y")])
        c = clip("c", [(1, "x2"), (2, "y2")])
        d = clip("d", [(1, "x2"), (2, "y2")])
        e = clip("e", [(1, "x"), (2, "y")])
        pl, _ = place_clips([a, b, c, d, e])
        self.assertEqual({k for k, v in pl.items() if v.placed}, {"a", "b", "e"})
        self.assertIn("separate group", pl["c"].reason)


class IngestTests(unittest.TestCase):
    def test_bad_inputs(self):
        for bad in [{}, {"clip_id": "a", "duration": -1},
                    {"clip_id": "a", "duration": 10, "segments": [{"start": 5, "end": 2, "text": "x"}]},
                    {"clip_id": "a", "duration": 10, "sound_events": [{"t": 99, "label": "x"}]},
                    {"clip_id": "a", "duration": "10"}]:
            with self.assertRaises(IngestError):
                parse_clip(bad)

    def test_duplicate_ids_and_empty_dir(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(IngestError):
                load_dir(d)
            for n in ("1", "2"):
                Path(d, n + ".json").write_text(json.dumps({"clip_id": "a", "duration": 5}))
            with self.assertRaises(IngestError):
                load_dir(d)


class SampleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tl = build_timeline(load_dir(SAMPLE))

    def test_offsets(self):
        o = {k: v.offset for k, v in self.tl.placements.items()}
        self.assertAlmostEqual(o["B"], 90, delta=0.01)
        self.assertAlmostEqual(o["C"], 20, delta=0.01)
        self.assertAlmostEqual(o["E"], 140, delta=0.01)
        self.assertIsNone(o["D"])

    def test_unplaced_not_in_timeline(self):
        self.assertEqual([u[0] for u in self.tl.unplaced], ["D"])
        self.assertNotIn("D", {e.clip_id for e in self.tl.entries})

    def test_conflict_shown_with_both_sides(self):
        self.assertEqual(len(self.tl.conflicts), 1)
        c = self.tl.conflicts[0]
        self.assertEqual(c["key"], "cake_flavor")
        self.assertEqual(set(c["values"]), {"chocolate", "vanilla"})

    def test_entries_sorted(self):
        s = [e.start for e in self.tl.entries]
        self.assertEqual(s, sorted(s))

    def test_query_before_with_citations(self):
        r = answer(self.tl, "what happened before the balloon pops?")
        self.assertTrue(r["ok"])
        self.assertEqual(r["anchor"]["clip"], "A")
        self.assertTrue(all(c["clip"] and "clip_time" in c for c in r["before"]))
        self.assertTrue(all(c["global_time"] < r["anchor"]["global_time"] for c in r["before"]))
        self.assertNotIn("D", {c["clip"] for c in r["before"]})

    def test_query_unplaced_mention_not_ordered(self):
        r = answer(self.tl, "what happened before the dog steals cake")
        self.assertFalse(r["ok"])
        self.assertEqual(r["unplaced_mentions"], ["D"])

    def test_query_unknown_and_unsupported(self):
        self.assertFalse(answer(self.tl, "what happened before the fireworks")["ok"])
        self.assertFalse(answer(self.tl, "who is Maya")["ok"])

    def test_cli(self):
        out = subprocess.run([sys.executable, "-m", "event_rebuilder", str(SAMPLE),
                              "-q", "what happened before the toast"],
                             cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("<", out.stdout)


if __name__ == "__main__":
    unittest.main()
