"""Rotation voices speak at 1.0; any adjustment is bounded and justified."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from twpipe.videoforge import storyboard_render as render, voice

FIXTURE = Path("tests/fixtures/pilots/pilote-1-montage.json")
MODEL = "a" * 64


class RotationSpeedTests(unittest.TestCase):
    def test_default_is_natural(self):
        self.assertEqual(voice.ROTATION_SPEED, 1.0)
        self.assertEqual(voice.rotation_speed({}), (1.0, "natural"))
        self.assertEqual(voice.rotation_speed({"speed": 1}), (1.0, "natural"))

    def test_bounded_adjustment_requires_reason(self):
        self.assertEqual(voice.rotation_speed({"speed": 1.05, "speed_reason": "  fit window "}),
                         (1.05, "fit window"))
        self.assertEqual(voice.ROTATION_SPEED_BOUNDS[1], voice.MAX_NARRATION_TEMPO)
        for declared, error in (
            ({"speed": 1.05}, "rotation_speed_unjustified"),
            ({"speed": 1.05, "speed_reason": "  "}, "rotation_speed_unjustified"),
            ({"speed": 1.15, "speed_reason": "faster"}, "rotation_speed_out_of_bounds"),
            ({"speed": 1.09, "speed_reason": "faster"}, "rotation_speed_out_of_bounds"),
            ({"speed": 0.9, "speed_reason": "slower"}, "rotation_speed_out_of_bounds"),
            ({"speed": True}, "rotation_speed_invalid"),
            ({"speed": float("nan")}, "rotation_speed_invalid"),
            ({"speed": "1.0"}, "rotation_speed_invalid"),
        ):
            with self.subTest(declared=declared), self.assertRaisesRegex(ValueError, f"^{error}$"):
                voice.rotation_speed(declared)

    def _render(self, declared_voice):
        document = render.storyboard.load_storyboard(FIXTURE)
        document["purpose"] = "technical_demo"
        document["voice"] = {**document["voice"], **declared_voice}
        calls = []

        def segment(text, speaker, path, **options):
            calls.append((speaker, options["speed"]))
            return dict(duration_seconds=1, engine=options["provider"], voice=speaker,
                        speed=options["speed"])

        with tempfile.TemporaryDirectory() as tmp, patch.object(voice, "catalog", return_value={
            "kokoro": "0.6.1", "piper": "1.0", "american_english": ["af_heart", "af_bella"],
        }), patch.object(voice.rotation, "select", return_value=("af_heart", "af_bella", "fixture")), patch.object(
            render.provenance, "digest", return_value=MODEL,
        ), patch.object(voice.rotation, "history", return_value=[]), patch.object(
            voice.rotation, "append",
        ), patch.object(voice, "tts_segment", side_effect=segment), patch.object(
            render, "assembly", side_effect=ValueError("assembly reached"),
        ) as assembly:
            with self.assertRaisesRegex(ValueError, "assembly reached"):
                render.narration(document, render.visual.frame_plan(document["scenes"]), Path(tmp),
                                 binary="", python="", models="", threads=1)
        return calls, assembly.call_args.args[4]

    def test_rotation_render_uses_one_natural_speed(self):
        calls, records = self._render({})
        self.assertEqual({speaker for speaker, _ in calls}, {"af_heart"})
        self.assertEqual({speed for _, speed in calls}, {1.0})
        self.assertEqual({record["speed_reason"] for record in records}, {"natural"})

    def test_justified_adjustment_is_recorded(self):
        calls, records = self._render({"speed": 1.04, "speed_reason": "pilot window"})
        self.assertEqual({speed for _, speed in calls}, {1.04})
        self.assertEqual({record["speed_reason"] for record in records}, {"pilot window"})

    def test_unjustified_speed_stops_before_any_synthesis_or_fallback(self):
        for declared in ({"speed": 1.15}, {"speed": 1.15, "speed_reason": "legacy"}, {"speed": 1.05}):
            with self.subTest(declared=declared), patch.object(voice, "catalog", return_value={
                "kokoro": "0.6.1", "piper": "1.0", "american_english": ["af_heart", "af_bella"],
            }), patch.object(voice.rotation, "select", return_value=("af_heart", "af_bella", "fixture")), patch.object(
                render.provenance, "digest", return_value=MODEL,
            ), patch.object(voice.rotation, "history", return_value=[]), patch.object(
                voice, "tts_segment",
            ) as tts, tempfile.TemporaryDirectory() as tmp:
                document = render.storyboard.load_storyboard(FIXTURE)
                document["purpose"] = "technical_demo"
                document["voice"] = {**document["voice"], **declared}
                with self.assertRaisesRegex(ValueError, "^rotation_speed_"):
                    render.narration(document, render.visual.frame_plan(document["scenes"]), Path(tmp),
                                     binary="", python="", models="", threads=1)
                tts.assert_not_called()


if __name__ == "__main__":
    unittest.main()
