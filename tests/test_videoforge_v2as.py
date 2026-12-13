"""V2a-s regressions. Execution and independent review remain UNKNOWN.

No commands or filesystem changes were performed when preparing this patch.
Independent review is required before closure.
"""
import hashlib
import os
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from twpipe.videoforge import qa


PROBE = (
    "Duration: 00:00:22.00\n"
    "  Stream #0:0: Video: h264, yuv420p, 1080x1920, 30 fps\n"
    "  Stream #0:1: Audio: aac, 48000 Hz, mono\n"
)


class EvaluateVerificationTests(unittest.TestCase):
    def evaluate(self, configured="", discovered=None, actual=PROBE,
                 supplied=PROBE, failure=None):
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
            patch.dict(os.environ, {"TWPIPE_FFMPEG": configured}),
            patch("shutil.which", return_value=discovered) as which,
            patch("subprocess.run",
                  return_value=SimpleNamespace(stderr=actual),
                  side_effect=failure) as run,
        ):
            result = qa.evaluate(directory, directory / "video.mp4", supplied, 22)
        return result, which, run

    def test_unavailable_probe_cannot_verify_a_valid_claim(self):
        result, _, run = self.evaluate()
        self.assertIs(result["claimed_ok"], True)
        self.assertIs(result["ok"], False)
        self.assertIs(result["file_verified"], False)
        self.assertIn("probe_unverified", result["errors"])
        run.assert_not_called()

    def test_invalid_or_missing_claim_is_false(self):
        for supplied in (None, "", PROBE.replace("1080x1920", "720x1280")):
            with self.subTest(supplied=supplied):
                result, _, _ = self.evaluate(supplied=supplied)
                self.assertIs(result["claimed_ok"], False)
                self.assertIs(result["ok"], False)
                self.assertIn("probe_unverified", result["errors"])

    def test_environment_precedes_path_discovery(self):
        result, which, run = self.evaluate(
            configured="/configured/ffmpeg", discovered="/path/ffmpeg",
        )
        self.assertTrue(result["ok"])
        self.assertTrue(result["file_verified"])
        which.assert_not_called()
        self.assertEqual(run.call_args.args[0][3], "/configured/ffmpeg")

    def test_path_discovery_is_fallback(self):
        result, which, run = self.evaluate(discovered="/path/ffmpeg")
        self.assertTrue(result["ok"])
        which.assert_called_once_with("ffmpeg")
        self.assertEqual(run.call_args.args[0][3], "/path/ffmpeg")

    def test_failed_configured_probe_does_not_trust_claim(self):
        result, which, _ = self.evaluate(
            configured="/missing/ffmpeg", failure=OSError("unavailable"),
        )
        self.assertTrue(result["claimed_ok"])
        self.assertFalse(result["ok"])
        self.assertFalse(result["file_verified"])
        self.assertIn("probe_unverified", result["errors"])
        which.assert_not_called()

    def test_empty_actual_probe_cannot_verify_claim(self):
        result, _, _ = self.evaluate(discovered="ffmpeg", actual="")
        self.assertTrue(result["claimed_ok"])
        self.assertFalse(result["ok"])
        self.assertFalse(result["file_verified"])
        self.assertIn("probe_unverified", result["errors"])

    def test_actual_failure_preserves_separate_claim_result(self):
        result, _, _ = self.evaluate(
            discovered="ffmpeg", actual=PROBE.replace("1080x1920", "720x1280"),
        )
        self.assertTrue(result["claimed_ok"])
        self.assertFalse(result["ok"])
        self.assertIn("Caller probe differs from actual MP4", result["errors"])


class BurnedSubtitleBindingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.video = self.directory / "output.mp4"
        self.ass = self.directory / "subtitles.ass"
        self.ass.write_bytes(b"inspected subtitle content")
        self.groups = [
            {"start": index, "end": index + .5} for index in range(3)
        ]

    def command(self, path=None, graph=None):
        path = self.ass if path is None else path
        if graph is None:
            graph = f"[0:v]ass=filename='{path}'[video]"
        return [
            "ffmpeg", "-i", "source.png", "-filter_complex", graph,
            "-map", "[video]", str(self.video),
        ]

    def rejected_before_render(self, command, groups=None):
        with patch("subprocess.run") as run:
            ok, value = qa.burned_subtitle_check(
                self.video, "ffmpeg", command,
                self.groups if groups is None else groups, 1,
            )
        self.assertFalse(ok)
        run.assert_not_called()
        return value

    def test_different_content_is_rejected(self):
        other = self.directory / "other.ass"
        other.write_bytes(b"different subtitle content")
        value = self.rejected_before_render(self.command(other))
        self.assertEqual(value["error"], "ass_content_mismatch")
        self.assertEqual(
            value["ass_sha256"], hashlib.sha256(other.read_bytes()).hexdigest(),
        )

    def test_missing_file_is_rejected(self):
        value = self.rejected_before_render(
            self.command(self.directory / "missing.ass"),
        )
        self.assertIn("unavailable", str(value))

    def test_symlink_and_nonregular_files_are_rejected(self):
        link = self.directory / "link.ass"
        link.symlink_to(self.ass)
        for path in (link, self.directory):
            with self.subTest(path=path):
                self.rejected_before_render(self.command(path))

    def test_expected_file_symlink_is_rejected(self):
        other = self.directory / "other.ass"
        self.ass.rename(other)
        self.ass.symlink_to(other)
        self.rejected_before_render(self.command(other))

    def test_zero_and_multiple_subtitle_filters_are_rejected(self):
        valid = f"[0:v]ass=filename='{self.ass}'[video]"
        graphs = (
            "[0:v]null[video]",
            valid + ";[1:v]ass=filename='extra.ass'[extra]",
            valid + ";[1:v]subtitles=filename='extra.ass'[extra]",
        )
        for graph in graphs:
            with self.subTest(graph=graph):
                self.rejected_before_render(self.command(graph=graph))

    def test_map_before_graph_and_truncated_graph_are_rejected(self):
        commands = (
            ["ffmpeg", "-map", "[video]", "-filter_complex",
             f"[0:v]ass=filename='{self.ass}'[video]"],
            ["ffmpeg", "-map", "[video]", "-filter_complex"],
            ["ffmpeg", "-filter_complex"],
        )
        for command in commands:
            with self.subTest(command=command):
                value = self.rejected_before_render(command)
                self.assertEqual(value, "render_command_unsupported")

    def test_group_analysis_errors_are_returned_as_failures(self):
        cases = (
            [{}, {}, {}],
            [{"start": "invalid", "end": 1}] * 3,
            [{"start": float("nan"), "end": 1}] * 3,
        )
        for groups in cases:
            with self.subTest(groups=groups):
                self.rejected_before_render(self.command(), groups)

    def test_file_read_errors_are_returned_as_failures(self):
        with patch("os.open", side_effect=OSError("read denied")):
            value = self.rejected_before_render(self.command())
        self.assertIn("read denied", str(value))

    def test_same_content_at_another_path_passes_pixel_check(self):
        other = self.directory / "identical.ass"
        other.write_bytes(self.ass.read_bytes())
        size = 1080 * 220
        calls = []

        def run(argv, **options):
            calls.append(argv)
            if "-vf" not in argv:
                Path(argv[-1]).write_bytes(b"lossless reference")
                return SimpleNamespace(stdout=b"")
            filters = argv[argv.index("-vf") + 1]
            source = argv[argv.index("-i") + 1]
            visible = source == str(self.video) or "ass=" in filters
            return SimpleNamespace(stdout=bytes([200 if visible else 20]) * size)

        with patch("subprocess.run", side_effect=run):
            ok, value = qa.burned_subtitle_check(
                self.video, "ffmpeg", self.command(other), self.groups, 1,
            )
        self.assertTrue(ok, value)
        self.assertEqual(
            value["ass_sha256"], hashlib.sha256(self.ass.read_bytes()).hexdigest(),
        )
        self.assertEqual(len(value["samples"]), 3)
        self.assertEqual(len(calls), 10)
        self.assertIn("null[video]", calls[0][calls[0].index("-filter_complex") + 1])

    def test_analysis_exceptions_do_not_escape(self):
        for error in (IndexError("bad index"), KeyError("bad field"),
                      ValueError("bad value"), OSError("bad read")):
            with self.subTest(error=type(error).__name__):
                with patch("re.findall", side_effect=error):
                    self.rejected_before_render(self.command())


if __name__ == "__main__":
    unittest.main()
