import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from test_audio import Base, world  # noqa: E402

from event_rebuilder.audio import WavFingerprinter
from event_rebuilder.models import Clip, SoundEvent
from event_rebuilder.sync import place_clips
from event_rebuilder.timeline import build_timeline


def clip(cid, path="", evs=()):
    return Clip(cid, cid, "d", 14, audio_path=path,
                sound_events=[SoundEvent(t, l) for t, l in evs])


class AudioLink(Base):
    def setUp(self):
        super().setUp()
        self.w = world(14, 20)
        self.fa = self.wav("a.wav", self.w, 0.0, 14)
        self.fb = self.wav("b.wav", self.w, 3.0, 14, seed=2)

    def test_audio_places_clips_events_cannot(self):
        clips = [clip("A", self.fa), clip("B", self.fb)]
        out, links = place_clips(clips, audio=WavFingerprinter())
        self.assertEqual([k.source for k in links], ["audio"])
        self.assertGreater(links[0].votes, 0)
        self.assertAlmostEqual(out["B"].offset - out["A"].offset, 3.0, delta=0.08)
        self.assertIn("audio", out["A"].link_sources + out["B"].link_sources)

    def test_off_by_default(self):
        out, links = place_clips([clip("A", self.fa), clip("B", self.fb)])
        self.assertEqual(links, [])
        self.assertFalse(out["A"].placed or out["B"].placed)

    def test_event_link_wins_over_audio(self):
        evs = [(1.0, "door"), (4.0, "clap"), (9.0, "bell")]
        a = clip("A", self.fa, evs)
        b = clip("B", self.fb, [(t - 3.0, l) for t, l in evs])
        out, links = place_clips([a, b], audio=WavFingerprinter())
        self.assertEqual([k.source for k in links], ["events"])
        self.assertEqual(out["B"].link_sources + out["A"].link_sources, ["events"])

    def test_mixed_chain_keeps_joint_fit(self):
        evs = [(1.0, "door"), (4.0, "clap"), (9.0, "bell")]
        fc = self.wav("c.wav", self.w, 5.0, 14, seed=3)
        a = clip("A", self.fa, evs)
        b = clip("B", self.fb, [(t - 3.0, l) for t, l in evs])
        c = clip("C", fc)
        out, links = place_clips([a, b, c], audio=WavFingerprinter())
        self.assertTrue(all(p.placed for p in out.values()))
        self.assertEqual(sorted(k.source for k in links if k.used), ["audio", "audio", "events"])
        self.assertTrue(all(p.fitted for p in out.values()))
        self.assertAlmostEqual(out["C"].offset - out["A"].offset, 5.0, delta=0.1)
        self.assertAlmostEqual(out["B"].offset - out["A"].offset, 3.0, delta=0.1)

    def test_unrelated_audio_stays_unplaced(self):
        fx = self.wav("x.wav", world(14, 20, seed=99), 0.0, 14, seed=5)
        out, links = place_clips([clip("A", self.fa), clip("X", fx)], audio=WavFingerprinter())
        self.assertEqual(links, [])
        self.assertFalse(out["X"].placed)

    def test_bad_or_missing_audio_is_ignored(self):
        bad = os.path.join(self.tmp.name, "bad.wav")
        with open(bad, "wb") as f:
            f.write(b"not a wav")
        clips = [clip("A", self.fa), clip("B", self.fb), clip("M", "/nope.wav"), clip("Z", bad)]
        out, _ = place_clips(clips, audio=WavFingerprinter())
        self.assertTrue(out["A"].placed and out["B"].placed)
        self.assertFalse(out["M"].placed or out["Z"].placed)

    def test_timeline_passthrough(self):
        tl = build_timeline([clip("A", self.fa), clip("B", self.fb)], audio=WavFingerprinter())
        self.assertTrue(all(p.placed for p in tl.placements.values()))


if __name__ == "__main__":
    unittest.main()
