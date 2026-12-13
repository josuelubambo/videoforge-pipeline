"""Local rendering contract tests; real encoding is explicitly opt-in."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import wave

from twpipe.videoforge import prototype, qa, render


PROBE = """codec_type=video
width=1080
height=1920
codec_type=audio
duration=4.000000
"""
FFMPEG_TEXT = """Duration: 00:00:04.00, start: 0.000000
Stream #0:0: Video: h264, yuv420p, 1080x1920, 30 fps
Stream #0:1: Audio: aac, 22050 Hz, mono
"""


class RenderTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name) / "package"
        self.directory.mkdir()
        self.script = {
            "title": "Titre relu", "article_slug": "relu",
            "total_seconds": 4.0, "publication": {"enabled": False},
            "voice": {"engine": "none", "silent": True},
            "scenes": [
                {"id": "scene-001", "heading": "Un", "script": "Texte relu.",
                 "skipped": False, "start_seconds": 0.0, "duration_seconds": 2.0},
                {"id": "scene-999", "heading": "Disclosure",
                 "script": prototype.DISCLOSURE, "skipped": False,
                 "start_seconds": 2.0, "duration_seconds": 2.0},
            ],
        }
        self.artifacts = {
            "script.json": prototype._json_bytes(self.script),
            "voice-track.wav": prototype._render_audio(self.script),
            "subtitles.srt": prototype._render_subtitles(self.script),
        }
        for scene in self.script["scenes"]:
            self.artifacts[scene["id"] + ".svg"] = prototype._render_svg(scene)
            # Unit tests mock encoding; real test replaces these with actual PNGs.
            self.artifacts[scene["id"] + ".png"] = b"unit-test-image"
        self.save()

    def save(self):
        self.artifacts["script.json"] = prototype._json_bytes(self.script)
        for name, raw in self.artifacts.items():
            (self.directory / name).write_bytes(raw)
        self.manifest = prototype._manifest(self.script, self.artifacts)
        self.write_manifest()

    def write_manifest(self):
        (self.directory / "manifest.json").write_bytes(
            prototype._json_bytes(self.manifest)
        )

    def snapshot(self):
        return {p.name: p.read_bytes() for p in self.directory.iterdir()}

    def test_command_and_no_shell_or_network_imports(self):
        argv = render.ffmpeg_argv(self.script, "/local/ffmpeg", self.directory)
        self.assertIsInstance(argv, list)
        for item in ("libx264", "aac", "mov_text", "1080x1920", "30", "+faststart"):
            self.assertIn(item, argv)
        self.assertEqual(argv.count("-protocol_whitelist"), 4)
        for index, value in enumerate(argv):
            if value == "-protocol_whitelist":
                self.assertEqual(argv[index + 1], "file")
        self.assertEqual([argv[i + 1] for i, v in enumerate(argv) if v == "-t"],
                         ["2.00", "2.00", "4.00"])
        self.assertIn("concat=n=2:v=1:a=0", argv[argv.index("-filter_complex") + 1])
        for module in (render, qa):
            source = Path(module.__file__).read_text()
            self.assertNotIn("shell=True", source)
            for forbidden in ("import requests", "import socket",
                              "import urllib.request", "import http.client"):
                self.assertNotIn(forbidden, source)

    def test_unreviewed(self):
        for text in ("placeholder", "place\u200bholder"):
            with self.subTest(text=text):
                self.script["title"] = text
                self.save()
                with self.assertRaises(ValueError):
                    render.assert_renderable(self.directory)

    def test_manifest_refusals(self):
        changes = [
            lambda m: m["files"][0].update(sha256="incorrect"),
            lambda m: m.update(video_file="video.mp4"),
            lambda m: m.update(publication={"enabled": True}),
            lambda m: m.update(render="rendered_local", video_file=None),
        ]
        for change in changes:
            self.save()
            change(self.manifest)
            self.write_manifest()
            with self.assertRaises(ValueError):
                render.assert_renderable(self.directory)

    def test_timeline_and_missing_visual(self):
        self.script["scenes"][0]["duration_seconds"] = None
        self.save()
        with self.assertRaises(ValueError):
            render.assert_renderable(self.directory)
        self.script["scenes"][0]["duration_seconds"] = 2.0
        self.save()
        for ext in (".png", ".svg"):
            (self.directory / ("scene-001" + ext)).unlink()
        with self.assertRaises(ValueError):
            render.assert_renderable(self.directory)

    def test_silent_voice(self):
        path = Path(self.temporary.name) / "silence.wav"
        render.SilentVoice().synthesize_scene({"duration_seconds": 2.37}, path)
        with wave.open(str(path), "rb") as stream:
            self.assertEqual(stream.getnframes(), round(2.37 * 22050))
            self.assertEqual((stream.getnchannels(), stream.getsampwidth()), (1, 2))
            self.assertEqual(stream.readframes(stream.getnframes()),
                             b"\0\0" * round(2.37 * 22050))
        with self.assertRaisesRegex(ValueError, "non simulé"):
            render.voice_engine("piper")

    def test_qa(self):
        video = self.directory / "video.mp4"
        video.write_bytes(b"measurable")
        with (
            patch.dict(os.environ, {"TWPIPE_FFMPEG": ""}),
            patch("shutil.which", return_value=None),
            patch("subprocess.run") as run,
        ):
            for description in (PROBE, FFMPEG_TEXT):
                result = qa.evaluate(self.directory, video, description, 4)
                self.assertTrue(result["claimed_ok"])
                self.assertFalse(result["ok"])
                self.assertFalse(result["file_verified"])
                self.assertIn("probe_unverified", result["errors"])
            for description in (PROBE.replace("4.000000", "8.000000"),
                                PROBE.replace("1080", "720"), ""):
                result = qa.evaluate(self.directory, video, description, 4)
                self.assertFalse(result["claimed_ok"])
                self.assertFalse(result["ok"])
            video.write_bytes(b"")
            result = qa.evaluate(self.directory, video, PROBE, 4)
            self.assertFalse(result["claimed_ok"])
            self.assertFalse(result["ok"])
            video.write_bytes(b"x")
            for text in (qa.NOTICE, qa.DISCLOSURE):
                for path in self.directory.glob("*.svg"):
                    path.write_text(
                        '<svg xmlns="http://www.w3.org/2000/svg"><text>'
                        + text + "</text></svg>"
                    )
                result = qa.evaluate(self.directory, video, PROBE, 4)
                self.assertFalse(result["claimed_ok"])
                self.assertFalse(result["ok"])
            run.assert_not_called()

    def test_dry_run_does_not_write(self):
        before = self.snapshot()
        with patch.object(render, "resolve_ffmpeg", return_value="/local/ffmpeg"):
            result = render.render_package(self.directory)
        self.assertTrue(result["dry_run"])
        self.assertEqual(before, self.snapshot())

    def fake_run(self, argv):
        Path(argv[-1]).write_bytes(b"encoded-video")
        return subprocess.CompletedProcess(argv, 0, "", "")

    def test_manifest_only_after_qa(self):
        actual = subprocess.CompletedProcess([], 1, "", PROBE)
        with (
            patch.object(render, "resolve_ffmpeg", return_value="/local/ffmpeg"),
            patch.object(render, "_run", side_effect=self.fake_run),
            patch.object(render, "_probe", return_value=PROBE),
            patch.dict(os.environ, {"TWPIPE_FFMPEG": "/local/ffmpeg"}),
            patch("subprocess.run", return_value=actual),
        ):
            result = render.render_package(self.directory, dry_run=False)
        self.assertTrue(result["qa"]["ok"])
        self.assertTrue(result["qa"]["file_verified"])
        stored = json.loads((self.directory / "manifest.json").read_text())
        self.assertEqual(stored["render"], "rendered_local")
        self.assertIs(stored["published"], False)
        self.assertIs(stored["publication"]["enabled"], False)
        self.assertEqual(stored["video_sha256"],
                         hashlib.sha256(b"encoded-video").hexdigest())
        render.assert_renderable(self.directory)
        self.assertTrue(list(self.directory.glob("manifest.json.backup-*")))

    def test_failed_qa_preserves_package(self):
        before = self.snapshot()
        with patch.object(render, "resolve_ffmpeg", return_value="/local/ffmpeg"), \
                patch.object(render, "_run", side_effect=self.fake_run), \
                patch.object(render, "_probe", return_value=PROBE.replace("1080", "720")):
            result = render.render_package(self.directory, dry_run=False)
        self.assertFalse(result["qa"]["ok"])
        self.assertEqual(before, self.snapshot())
        self.assertEqual(result["manifest"]["render"], "not_rendered")
        self.assertIsNone(result["manifest"]["video_file"])

    def test_real_render(self):
        executable = os.environ.get("TWPIPE_FFMPEG")
        if not executable or not Path(executable).is_file() or not os.access(executable, os.X_OK):
            self.skipTest("TWPIPE_FFMPEG executable absent; real rendering unverified")
        for scene, color in zip(self.script["scenes"], ("red", "blue")):
            png = self.directory / (scene["id"] + ".png")
            subprocess.run(
                [executable, "-hide_banner", "-nostdin", "-y",
                 "-f", "lavfi", "-i", f"color=c={color}:s=1080x1920",
                 "-frames:v", "1", "-threads", "1", str(png)],
                shell=False, capture_output=True, check=True,
            )
            self.artifacts[png.name] = png.read_bytes()
        self.save()
        result = render.render_package(
            self.directory, ffmpeg=executable, dry_run=False,
        )
        self.assertTrue(result["qa"]["ok"], result["qa"])
        self.assertEqual(result["manifest"]["render"], "rendered_local")


if __name__ == "__main__":
    unittest.main()
