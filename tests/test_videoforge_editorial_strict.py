"""Strict editorial and commit regression tests; no external executables.

Execution status of this delivery: UNKNOWN (files mode).
Independent review remains required before closure.
"""
import contextlib
import io
import os
from pathlib import Path
import re
import stat
import tempfile
import unittest
from unittest.mock import patch

from twpipe.videoforge import compose, short


class EditorialStrictTests(unittest.TestCase):
    def test_ratings_refused_even_when_present_in_source(self):
        cases = (
            "4.5/10", "9 out of 10", "five out of five",
            "seven/eleven", "twenty-one out of thirty",
            "2/3", "four out of five", "10/100",
        )
        for text in cases:
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    short.validate_editorial(text, text)

    def test_number_words_require_source_presence(self):
        words = (
            "million millions billion billions thousand hundred dozen "
            "half double triple twice six"
        ).split()
        for word in words:
            with self.subTest(word=word):
                with self.assertRaises(ValueError):
                    short.validate_editorial(word, "Product description")
                short.validate_editorial(word, word)

    def test_french_text_is_refused(self):
        text = "Une lampe compacte avec des options"
        with self.assertRaisesRegex(ValueError, "English text required"):
            short.validate_english(
                {"product_name": "Lamp"}, [{"text": text}],
            )
        short.validate_english(
            {"product_name": "Lamp"}, [{"text": "A compact lamp with options"}],
        )

    def test_unit_aliases_share_quantity_canonical_form(self):
        for group in short.UNIT_GROUPS:
            canonical = group[0]
            for alias in group:
                text = "20 " + alias
                with self.subTest(text=text):
                    short.validate_editorial(text, "20 " + canonical)
                    with self.assertRaises(ValueError):
                        short.validate_editorial(text, "20 unrelated objects")
                    with self.assertRaises(ValueError):
                        short.validate_editorial(text, "19 " + canonical + " and 20")

    def test_quantity_and_existing_render_text_acceptance(self):
        for text, source in (
            ("40 oz", "Product holds 40 oz"),
            ("40 ounces", "Product holds 40 oz"),
            ("20 kilograms", "Product weighs 20 kg"),
            ("4,5 liters", "Capacity 4,5 l"),
            ("five pounds", "Weight five lb"),
            ("A simple product", "A simple product"),
            ("Disclosure: This demo contains partner links.", ""),
        ):
            with self.subTest(text=text):
                short.validate_editorial(text, source)

    def test_attached_prices_refused_even_when_sourced(self):
        for text in (
            "20bucks", "20dollars", "USD20", "20usd",
            "20€", "€20", "$20", "USD20.50", "20,50dollars",
        ):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    short.validate_editorial(text, text)

    def test_hook_padding_and_transition_availability(self):
        brief = {"beats": [{}, {}]}
        media = [{"file": "hook.mp4"}, {"file": "one.png"}, {"file": "two.png"}]
        durations = [1.0, 2.1, 1.7, 1.2]
        records = [{"duration_seconds": value} for value in durations]
        with patch.object(compose, "resolve_font", return_value="/font.ttf"):
            command = compose.argv("ffmpeg", media, records, "/tmp/cards", brief)
        graph = command[command.index("-filter_complex") + 1]
        hook = graph.split(";")[0]
        padding = float(re.search(r"stop_duration=([\d.]+)", hook)[1])
        handle = float(re.search(r"trim=duration=([\d.]+)", hook)[1])
        self.assertAlmostEqual(handle, durations[0] + 0.30)
        self.assertAlmostEqual(padding, handle)
        for source_duration in (0.1, durations[0], 30.0):
            with self.subTest(source_duration=source_duration):
                self.assertAlmostEqual(
                    min(source_duration + padding, handle), handle,
                )
        handles = [
            float(value)
            for value in re.findall(r"trim=duration=([\d.]+)", graph)
        ]
        transitions = re.findall(
            r"xfade=transition=fade:duration=([\d.]+):offset=([\d.]+)",
            graph,
        )
        self.assertEqual(len(transitions), len(durations) - 1)
        available = handles[0]
        expected_offset = 0.0
        for index, (duration, offset) in enumerate(transitions, 1):
            duration, offset = float(duration), float(offset)
            expected_offset += durations[index - 1] + 0.15
            self.assertAlmostEqual(offset, expected_offset)
            self.assertLessEqual(offset + duration, available + 1e-9)
            self.assertGreaterEqual(handles[index], duration)
            available = offset + handles[index]
        # The first -t bounds the CTA input; the last bounds the output.
        output_limit = max(
            index for index, argument in enumerate(command) if argument == "-t"
        )
        total = float(command[output_limit + 1])
        self.assertAlmostEqual(available, total)

    def test_invalid_segments_fail_before_text_assets(self):
        base = {
            "post_id": "example", "asin": "B000000001",
            "product_name": "Product", "source_text": "Product",
            "disclosure": "Disclosure: This demo contains partner links.",
            "hook": {"text": "Product"}, "cta": {"text": "Product"},
            "beats": [{"text": "Product"}, {"text": "Product"}],
        }
        for field in ("hook", "cta"):
            for value in (None, [], "text", 1, {}):
                brief = dict(base)
                brief[field] = value
                with self.subTest(field=field, value=value):
                    with patch.object(compose, "text_assets") as assets:
                        with self.assertRaises(ValueError):
                            short.validate_brief(brief)
                        assets.assert_not_called()
            brief = dict(base)
            del brief[field]
            with patch.object(compose, "text_assets") as assets:
                with self.assertRaisesRegex(ValueError, field):
                    short.validate_brief(brief)
                assets.assert_not_called()

    def test_main_validation_errors_have_exit_two_without_traceback(self):
        for error in (ValueError("invalid"), TypeError("invalid"), KeyError("invalid")):
            with self.subTest(error=type(error).__name__):
                stderr = io.StringIO()
                with patch.object(short, "render_short", side_effect=error):
                    with contextlib.redirect_stderr(stderr):
                        self.assertEqual(short.main(["brief.json", "output"]), 2)
                self.assertIn("invalid", stderr.getvalue())
                self.assertNotIn("Traceback", stderr.getvalue())


class CommitStrictTests(unittest.TestCase):
    def test_atomic_manifest_removed_when_directory_sync_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            manifest = directory / "manifest.json"
            real_sync = os.fsync

            def fail_directory_sync(fd):
                if stat.S_ISDIR(os.fstat(fd).st_mode):
                    raise OSError("directory sync failed")
                return real_sync(fd)

            with patch.object(short.os, "fsync", side_effect=fail_directory_sync):
                with self.assertRaises(OSError):
                    short.atomic_json(manifest, {"qa": {"ok": True}})
            self.assertFalse(manifest.exists())

    def test_artifacts_synchronized_before_manifest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            staging = root / "staging"
            directory = root / "output"
            staging.mkdir()
            directory.mkdir()
            video = staging / "rendering.mp4"
            artifact = staging / "subtitles.ass"
            video.write_bytes(b"video")
            artifact.write_bytes(b"subtitles")
            events = []
            real_sync = os.fsync
            real_json = short.atomic_json

            def track_sync(fd):
                events.append(
                    "directory" if stat.S_ISDIR(os.fstat(fd).st_mode) else "file"
                )
                return real_sync(fd)

            def publish(path, value):
                self.assertEqual(events, ["file", "file", "directory"])
                self.assertEqual((directory / "video.mp4").read_bytes(), b"video")
                self.assertTrue((directory / "subtitles.ass").is_file())
                real_json(path, value)

            with patch.object(short.os, "fsync", side_effect=track_sync):
                with patch.object(short, "atomic_json", side_effect=publish), patch.object(
                    short.render_journal, "record",
                ) as journal:
                    short.install_approved(
                        [video, artifact], directory, {"qa": {"ok": True}}, brief={}, media=[],
                    )
            journal.assert_called_once()
            self.assertTrue((directory / "manifest.json").is_file())

    def test_post_manifest_failure_removes_marker_before_video(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory = root / "output"
            directory.mkdir()
            video = root / "rendering.mp4"
            video.write_bytes(b"video")
            events = []
            real_unlink = os.unlink

            def fail_after_publish(path, value):
                path.write_text('{"qa":{"ok":true}}', encoding="utf-8")
                raise OSError("post publication failure")

            def track_unlink(path, *args, **kwargs):
                events.append(str(path))
                return real_unlink(path, *args, **kwargs)

            with patch.object(short, "atomic_json", side_effect=fail_after_publish):
                with patch.object(short.os, "unlink", side_effect=track_unlink):
                    with self.assertRaises(OSError):
                        short.install_approved(
                            [video], directory, {"qa": {"ok": True}}, brief={}, media=[],
                        )
            self.assertEqual(events[:2], ["manifest.json", "video.mp4"])
            self.assertFalse((directory / "manifest.json").exists())
            self.assertFalse((directory / "video.mp4").exists())

    def test_manifest_removal_failure_keeps_video(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory = root / "output"
            directory.mkdir()
            video = root / "rendering.mp4"
            video.write_bytes(b"video")
            real_unlink = os.unlink

            def fail_after_publish(path, value):
                path.write_text('{"qa":{"ok":true}}', encoding="utf-8")
                raise OSError("post publication failure")

            def deny_manifest_removal(path, *args, **kwargs):
                if str(path) == "manifest.json":
                    raise PermissionError("manifest removal refused")
                return real_unlink(path, *args, **kwargs)

            with patch.object(short, "atomic_json", side_effect=fail_after_publish):
                with patch.object(short.os, "unlink", side_effect=deny_manifest_removal):
                    with self.assertRaises(PermissionError):
                        short.install_approved(
                            [video], directory, {"qa": {"ok": True}}, brief={}, media=[],
                        )
            self.assertTrue((directory / "video.mp4").is_file())

    def test_rejected_backup_uses_nofollow_descriptor(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            staging = root / "staging"
            staging.mkdir()
            (staging / "rendering.mp4").write_bytes(b"new")
            destination = root / "video.rejected.mp4"
            destination.write_bytes(b"old")
            calls = []
            real_open = os.open

            def track_open(path, flags, *args, **kwargs):
                calls.append((str(path), flags))
                return real_open(path, flags, *args, **kwargs)

            with patch.object(short.os, "open", side_effect=track_open):
                short.preserve_rejected(staging, root)
            reads = [flags for name, flags in calls if name == destination.name]
            self.assertEqual(len(reads), 1)
            self.assertTrue(reads[0] & os.O_NOFOLLOW)
            self.assertEqual(destination.read_bytes(), b"new")
            backups = list(root.glob("video.rejected.mp4.backup-*"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_bytes(), b"old")

    def test_rejected_symlink_is_refused(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            staging = root / "staging"
            staging.mkdir()
            (staging / "rendering.mp4").write_bytes(b"new")
            target = root / "target"
            target.write_bytes(b"original")
            (root / "video.rejected.mp4").symlink_to(target)
            with self.assertRaises((OSError, ValueError)):
                short.preserve_rejected(staging, root)
            self.assertEqual(target.read_bytes(), b"original")
            self.assertEqual((staging / "rendering.mp4").read_bytes(), b"new")


if __name__ == "__main__":
    unittest.main()
