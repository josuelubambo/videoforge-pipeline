import json
from pathlib import Path
import unittest

from twpipe.videoforge import storyboard_render, subs


class DisclosureGuardTests(unittest.TestCase):
    def setUp(self):
        fixture = Path(__file__).parent / "fixtures/vf2026/pilote-3-divulgation.json"
        data = json.loads(fixture.read_text())
        self.words = data["words"]
        self.segments = data["segments"]
        self.latest_start = data["spoken_start_max"]
        self.text = [
            "Bottles from this guide.",
            " ".join(data["expected_disclosure"]),
            "VeloPack Modular Slate Edition, 24-ounce.",
        ]

    def verify(self):
        return storyboard_render.disclosure_start(
            self.words, self.segments, self.text, self.latest_start,
        )

    def assert_refused(self):
        with self.assertRaisesRegex(ValueError, "^disclosure_audible_start_unverified$"):
            self.verify()

    def test_pilot_three_accepts_early_next_segment_word(self):
        self.assertEqual(self.verify(), .94)

    def test_accepts_late_word_from_previous_segment(self):
        self.words[3].update(start=.86, end=.93)
        self.assertEqual(self.verify(), .94)

    def test_refuses_missing_word(self):
        del self.words[6]
        self.assert_refused()

    def test_refuses_absent_disclosure(self):
        del self.words[4:13]
        self.assert_refused()

    def test_refuses_changed_order(self):
        self.words[6]["word"], self.words[7]["word"] = (
            self.words[7]["word"], self.words[6]["word"],
        )
        self.assert_refused()

    def test_refuses_foreign_word_inside_disclosure(self):
        self.words.insert(8, {"word": "VeloPack", "start": 1.8, "end": 1.99})
        self.assert_refused()

    def test_refuses_changed_wording(self):
        self.words[12]["word"] = "purchase"
        self.assert_refused()

    def test_refuses_foreign_word_at_boundary(self):
        self.words[13]["word"] = "unexpected"
        self.assert_refused()

    def test_refuses_scripted_word_outside_boundary_tolerance(self):
        self.words[13].update(start=3.15)
        self.assert_refused()

    def test_refuses_late_start(self):
        for span in [*self.words, *self.segments]:
            span["start"] += 2.07
            span["end"] += 2.07
        self.assert_refused()


class StoryboardGuardTests(unittest.TestCase):
    def test_product_occurrence_requires_alignment_even_with_repeat_elsewhere(self):
        text = "Acme Precision " + " ".join(f"word{x}" for x in range(20)) + " Precision"
        tokens = subs.tokens(text)
        observed = [{"word": word, "start": i, "end": i + .5}
                    for i, word in enumerate(tokens) if i != 1]
        with self.assertRaisesRegex(ValueError, "^product_name_unaligned:Precision$"):
            subs.align(text, observed, mode="reread", required_product_indices=range(2))
        observed.insert(1, {"word": "Precision", "start": 1, "end": 1.5})
        _, coverage = subs.align(text, observed, mode="reread", required_product_indices=range(2))
        self.assertEqual(coverage, 1)

    def test_product_final_s_keeps_measured_possessive_timestamp(self):
        observed = [{"word": "Acme", "start": 0, "end": .5},
                    {"word": "Sensor's", "start": .52, "end": 1}]
        words, coverage = subs.align("Acme Sensors", observed, mode="reread",
                                     required_product_indices=range(2))
        self.assertEqual(coverage, 1)
        self.assertEqual(words[1], {"word": "Sensors", "start": .52, "end": 1})

    def test_private_cache_requires_explicit_publication_and_qa_booleans(self):
        self.assertTrue(storyboard_render.private_cache({"published": False, "qa": {"ok": True}}))
        for manifest in (
            {"qa": {"ok": True}}, {"published": True, "qa": {"ok": True}},
            {"published": 0, "qa": {"ok": True}}, {"published": False},
            {"published": False, "qa": True}, {"published": False, "qa": {"ok": False}},
            {"published": False, "qa": {"ok": "true"}},
        ):
            with self.subTest(manifest=manifest):
                self.assertFalse(storyboard_render.private_cache(manifest))

    def test_tempo_ceiling_rejects_speech_over_window_capacity(self):
        scenes = [{"duration": {"min": 2, "max": 2}}] * 3
        timeline = [(0, 60), (60, 120), (120, 180)]
        records = [{"duration_seconds": value} for value in (1, 1, 1, 2.16)]
        tempo = storyboard_render.MAX_NARRATION_TEMPO
        gaps = [.08, .08, .08, 0]
        self.assertEqual(storyboard_render.fit_windows(scenes, timeline, records, gaps, tempo=tempo), timeline)
        records[-1]["duration_seconds"] = 2.17
        with self.assertRaisesRegex(ValueError, "^narration_too_long:"):
            storyboard_render.fit_windows(scenes, timeline, records, gaps, tempo=tempo)
