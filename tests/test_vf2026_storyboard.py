"""Native storyboard validation and feature-flag integration."""
import copy
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from twpipe.videoforge import short, storyboard, storyboard_render

ROOT = Path(__file__).resolve().parents[1]
PILOT = ROOT / "tests/fixtures/pilots/pilote-1-simple.json"
GUIDE = ROOT / "tests/fixtures/vf2026/guides/acme-timer.txt"


class StoryboardTests(unittest.TestCase):
    def setUp(self):
        self.doc = storyboard.load_storyboard(PILOT)
        self.context = {"guide_text": GUIDE.read_text()}
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.enterContext(patch.object(storyboard_render, "EXPERIMENTS", root))
        self.output = root / "dry-run"

    def test_scene_and_timeline_refusals(self):
        self.doc["scenes"][1], self.doc["scenes"][2] = self.doc["scenes"][2], self.doc["scenes"][1]
        self.assertEqual(storyboard.validate_storyboard(self.doc, self.context)["codes"], ["scene_order"])
        doc = storyboard.load_storyboard(PILOT)
        doc["scenes"][1]["narration"] = copy.deepcopy(doc["disclosure"]["narration"])
        self.assertEqual(storyboard.validate_storyboard(doc, self.context)["codes"], ["duplicate_id"])

    def test_motion_schema_rejects_unknown_fields(self):
        self.doc["scenes"][0]["media"]["motion"]["rogue"] = True
        result = storyboard.validate_storyboard(self.doc, self.context)
        self.assertEqual(result["decision"], "refuse")
        self.assertTrue(result["codes"][0].startswith("storyboard_schema"))

    def test_state_and_feature_flag(self):
        with patch.dict(os.environ, {"VIDEOFORGE_STORYBOARD_ENABLED": "1"}):
            result = short.render_short(PILOT, self.output, storyboard_context=self.context)
            self.assertEqual(result["validation"]["decision"], "accept")
            self.assertFalse(result["validation"]["publishable"])
            with self.assertRaisesRegex(ValueError, "storyboard_output_outside_essais"):
                short.render_short(PILOT, ROOT / "output", storyboard_context=self.context)
            with self.assertRaisesRegex(ValueError, "storyboard_context_required"):
                short.render_short(PILOT, self.output)
        with patch.dict(os.environ, {"VIDEOFORGE_STORYBOARD_ENABLED": "0"}), patch.object(
            short, "validate_brief", side_effect=ValueError("legacy_path")
        ) as legacy:
            with self.assertRaisesRegex(ValueError, "legacy_path"):
                short.render_short(PILOT, self.output, storyboard_context=self.context)
            legacy.assert_called_once_with(self.doc)
        with patch.dict(os.environ, clear=True), patch.object(
            short, "validate_brief", side_effect=ValueError("legacy_path")
        ):
            with self.assertRaisesRegex(ValueError, "legacy_path"):
                short.render_short(PILOT, self.output)

    def test_render_rejects_source_without_local_guide_evidence(self):
        with patch.dict(os.environ, {"VIDEOFORGE_STORYBOARD_ENABLED": "1"}):
            with self.assertRaisesRegex(ValueError, "tradeoff_unsourced"):
                short.render_short(PILOT, self.output, storyboard_context={"guide_text": ""})

    def test_schedule_fits_or_refuses_measured_audio(self):
        plan = storyboard_render.visual.frame_plan(self.doc["scenes"])
        records = [{"duration_seconds": 1.2}] * (len(plan)+1)
        fitted = storyboard_render.fit_windows(self.doc["scenes"], plan, records)
        self.assertEqual(fitted, plan)
        records[1] = {"duration_seconds": 15}
        with self.assertRaisesRegex(ValueError, "narration_too_long"):
            storyboard_render.fit_windows(self.doc["scenes"], plan, records)

    def test_disclosure_can_share_hook_and_product_windows(self):
        scenes = self.doc["scenes"]
        plan = storyboard_render.visual.frame_plan(scenes)
        values = [1.7, 2.8, 2.05, 3.1, 2.8, 2.8, 3.5, 1.15]
        fitted = storyboard_render.fit_windows(
            scenes, plan, [{"duration_seconds": value} for value in values],
        )
        self.assertEqual(fitted[-1][1], plan[-1][1])
        for (start, end), scene in zip(fitted, scenes):
            seconds = (end-start)/storyboard_render.FPS
            self.assertLessEqual(scene["duration"]["min"], seconds)
            self.assertLessEqual(seconds, scene["duration"]["max"])


if __name__ == "__main__":
    unittest.main()
