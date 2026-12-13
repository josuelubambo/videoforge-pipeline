"""tools/vf_pilot_fit.py applies the render's window fit and the ×1.08 ceiling."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import vf_pilot_fit
from twpipe.videoforge import voice

PILOTS = Path("tests/fixtures/pilots")


class PilotFitTests(unittest.TestCase):
    def run_fit(self, name, seconds):
        def segment(text, speaker, path, **options):
            self.assertEqual(options["speed"], 1.0)
            return dict(duration_seconds=seconds(text))

        with tempfile.TemporaryDirectory() as tmp, patch.object(voice, "tts_segment", side_effect=segment):
            return vf_pilot_fit.measure(PILOTS / name, Path(tmp), python="", models="", ffmpeg="")

    def test_short_pilots_fit_at_most_at_ceiling(self):
        for name in ("pilote-2-multiscenes.json", "pilote-3-comparatif.json"):
            with self.subTest(pilot=name):
                result = self.run_fit(name, lambda text: .3 * len(text.split()))
                self.assertTrue(result["fits"], result)
                self.assertLessEqual(result["tempo"], voice.MAX_NARRATION_TEMPO)
                self.assertTrue(20 <= result["video_seconds"] <= 24, result)

    def test_too_long_script_is_refused(self):
        result = self.run_fit("pilote-3-comparatif.json", lambda text: 1.0 * len(text.split()))
        self.assertFalse(result["fits"])
        self.assertIn("narration_too_long", result["error"])

    def test_fast_segments_are_flagged(self):
        result = self.run_fit("pilote-2-multiscenes.json", lambda text: .1 * len(text.split()))
        self.assertTrue(all(segment["fast"] for segment in result["segments"]))


if __name__ == "__main__":
    unittest.main()
