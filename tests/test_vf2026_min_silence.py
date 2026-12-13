"""A 4 ms hard gap inside speech is a speech cut; a shorter one is not a silence."""
from array import array
import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave

from twpipe.videoforge import storyboard_render as render, subs, voice_check

FFMPEG = os.environ.get("TWPIPE_FFMPEG", "/usr/bin/ffmpeg")
RATE = 16000


def speech_with_gap(gap_frames):
    start, stop = int(.3 * RATE), int(.3 * RATE) + gap_frames
    for index in range(2 * RATE):
        if index < RATE / 10 or index >= 1.9 * RATE or start <= index < stop:
            yield 0
            continue
        gain = min(1, (index - 1600) / 320, (30400 - index) / 320)
        yield round(gain * 10000 * math.sin(index * math.tau * 440 / RATE))


class MinimumSilenceTests(unittest.TestCase):
    def measure(self, gap_frames):
        text = "Acme Precision. " + render.storyboard.DISCLOSURE
        manifest = dict(tempo=1, narration=[dict(text=text, segment_id="one", start=0, end=2, ffmpeg_tempo=1)])
        observed = subs.Transcription([dict(word=word, start=.1, end=1.8) for word in text.split()], "fixture")
        with tempfile.TemporaryDirectory() as tmp, patch.object(subs, "transcribe", return_value=observed):
            audio = Path(tmp) / "signal.wav"
            with wave.open(str(audio), "wb") as output:
                output.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
                output.writeframes(array("h", speech_with_gap(gap_frames)).tobytes())
            return voice_check.measure(audio, manifest, binary=FFMPEG, python="", models="fixture")

    def test_threshold_is_four_ms_and_reported(self):
        self.assertEqual(voice_check.MIN_SILENCE_MS, 4)
        self.assertEqual(voice_check.BOUNDARY_WINDOW_MS, 5)
        self.assertEqual(self.measure(0)["min_silence_seconds"], .004)

    def test_four_ms_hard_gap_fails_at_stop_and_restart(self):
        result = self.measure(64)
        self.assertIn("speech_cut_at_boundary", result["failures"])
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(len(result["speech_cut_points"]), 2, result["speech_cut_points"])
        self.assertAlmostEqual(result["speech_cut_points"][0], .3, delta=2 / RATE)
        self.assertAlmostEqual(result["speech_cut_points"][1], .304, delta=2 / RATE)

    def test_gap_shorter_than_four_ms_is_not_a_silence(self):
        result = self.measure(63)
        self.assertEqual(result["speech_cut_points"], [])
        self.assertNotIn("speech_cut_at_boundary", result["failures"])


if __name__ == "__main__":
    unittest.main()
