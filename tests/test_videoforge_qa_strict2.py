"""Synthetic regression cases; execution and independent review remain UNKNOWN."""
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from twpipe.videoforge import qa


PROBE = (
    "Duration: 00:00:22.00\n"
    "  Stream #0:0: Video: h264, yuv420p, 1080x1920, 30 fps\n"
    "  Stream #0:1: Audio: aac, 48000 Hz, mono\n"
)


class StrictQASecondTests(unittest.TestCase):
    def test_present_subtitle_on_textured_background(self):
        without = bytes((20, 180, 40, 160)) * 100
        with_subtitles = bytes((240, 240, 40, 160)) * 100
        final = bytes((238, 239, 41, 159)) * 100
        value = qa.subtitle_pixel_measurement(final, without, with_subtitles)
        self.assertTrue(qa.subtitle_difference_ok([value]))
        self.assertEqual(set(value), {"d_sans", "d_avec", "reference_mad"})

    def test_absent_subtitle_on_textured_background(self):
        without = bytes((20, 180, 40, 160)) * 100
        with_subtitles = bytes((240, 240, 40, 160)) * 100
        final = bytes((21, 179, 41, 159)) * 100
        value = qa.subtitle_pixel_measurement(final, without, with_subtitles)
        self.assertFalse(qa.subtitle_difference_ok([value]))

    def test_invisible_reference(self):
        without = bytes((20, 180, 40, 160)) * 100
        value = qa.subtitle_pixel_measurement(without, without, without)
        self.assertEqual(value["reference_mad"], 0)
        self.assertFalse(qa.subtitle_difference_ok([value]))
        with self.assertRaises(ValueError):
            qa.subtitle_pixel_measurement(b"", b"", b"")
        with self.assertRaises(ValueError):
            qa.subtitle_pixel_measurement(b"a", b"ab", b"a")

    def test_each_sample_must_pass(self):
        visible = {"d_sans": 20, "d_avec": 1, "reference_mad": 20}
        absent = {"d_sans": 1, "d_avec": 20, "reference_mad": 20}
        self.assertFalse(qa.subtitle_difference_ok([visible, absent, visible]))

    def test_missing_raw_render_fails(self):
        groups = [
            {"start": index, "end": index + .5}
            for index in range(3)
        ]
        command = [
            "ffmpeg", "-i", "source.png", "-filter_complex",
            "[0:v]ass=filename='subtitles.ass'[video]",
            "-map", "[video]", "output.mp4",
        ]
        with patch("subprocess.run", return_value=SimpleNamespace(stdout=b"")):
            ok, value = qa.burned_subtitle_check(
                "output.mp4", "ffmpeg", command, groups, 1,
            )
        self.assertFalse(ok)
        self.assertIn("unavailable", value)

    def test_voice_without_manifest_is_unknown_and_counts_decide(self):
        with patch("os.open", side_effect=OSError("unavailable")):
            ok, value = qa.voice_track_measurement(PROBE, "voice.wav")
            self.assertTrue(ok)
            self.assertEqual(value["voice_file_verified"], "UNKNOWN")
            self.assertFalse(value["manifest_sha256_provided"])
            extra = "  Stream #0:2: Audio: aac, 48000 Hz, mono\n"
            self.assertFalse(qa.voice_track_measurement(
                PROBE + extra, "voice.wav",
            )[0])

    def evaluate_with_probe(self, ffmpeg, actual=None):
        from contextlib import nullcontext

        directory = Path("/synthetic-package")
        svg = (
            "<svg><text>" + qa.DISCLOSURE + " " + qa.NOTICE
            + "</text></svg>"
        ).encode()

        def existing(fd, name):
            return svg if name.endswith(".svg") else b"synthetic mp4"

        with (
            patch.object(qa.prototype, "_directory", return_value=directory),
            patch.object(qa.prototype, "_locked_directory",
                         return_value=nullcontext(1)),
            patch.object(qa.prototype, "_existing", side_effect=existing),
            patch.object(Path, "glob", return_value=[directory / "card.svg"]),
            patch.dict("os.environ", {"TWPIPE_FFMPEG": ""}),
            patch("shutil.which", return_value=ffmpeg),
            patch("subprocess.run",
                  return_value=SimpleNamespace(stderr=actual or "")) as run,
        ):
            result = qa.evaluate(directory, directory / "video.mp4", PROBE, 22)
        return result, run

    def test_caller_probe_without_ffmpeg_is_only_a_claim(self):
        result, run = self.evaluate_with_probe(None)
        self.assertTrue(result["claimed_ok"])
        self.assertFalse(result["ok"])
        self.assertFalse(result["file_verified"])
        self.assertIn("probe_unverified", result["errors"])
        self.assertEqual(result["probe_source"], "caller")
        run.assert_not_called()

    def test_real_probe_takes_precedence(self):
        actual = PROBE.replace("1080x1920", "720x1280")
        result, run = self.evaluate_with_probe("ffmpeg", actual)
        self.assertFalse(result["ok"])
        self.assertEqual(result["probe_source"], "ffmpeg")
        self.assertEqual((result["width"], result["height"]), (720, 1280))
        self.assertIn("Caller probe differs from actual MP4", result["errors"])
        run.assert_called_once()

    def test_real_probe_stream_mismatch_fails(self):
        actual = PROBE + "  Stream #0:2: Audio: aac, 48000 Hz, mono\n"
        result, _ = self.evaluate_with_probe("ffmpeg", actual)
        self.assertFalse(result["ok"])
        self.assertEqual(result["audio_tracks"], 2)

    def test_matching_real_probe(self):
        result, _ = self.evaluate_with_probe("ffmpeg", PROBE)
        self.assertTrue(result["ok"])
        self.assertTrue(result["file_verified"])
        self.assertEqual(result["probe_source"], "ffmpeg")

    def test_render_graph_external_media_filters_are_rejected(self):
        for injected in ("amovie=extra.wav", "movie=extra.mp4"):
            command = [
                "ffmpeg", "-filter_complex",
                "[0:v]null[video];" + injected + "[extra]",
            ]
            self.assertFalse(qa.audio_construction_ok(
                command, [], [], Path("/synthetic-package"),
            ))
