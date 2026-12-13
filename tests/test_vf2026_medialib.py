from contextlib import redirect_stdout
import copy
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from twpipe.videoforge import medialib, visual, voice

FFMPEG = os.environ.get("TWPIPE_FFMPEG")


def generate(source, output, *options):
    voice.run(visual.ffmpeg_args(FFMPEG, 2) + ["-f", "lavfi", "-i", source,
              *options, "-threads", "2", output], threads=2)


def fixture(path, kind, sha=None):
    return dict(file=path.name, sha256=sha or medialib.digest(path), kind=kind, depicts="ambiance",
                asin=None, description="Synthetic fixture", tags=["grill", "steak"],
                source=dict(provider="owner", page_url="https://example.test/page",
                            file_url="https://example.test/file", author=None, retrieved_on="2026-11-18"),
                license=dict(name="Test fixture", url="https://example.test/license", quote="Test evidence",
                             commercial_use=True, modification=True, attribution_required=False,
                             attribution_text=None, restrictions=[]),
                authorization=None, scope=dict(commercial_video=True, platforms=["shorts"]),
                content_checks=dict(identifiable_faces=False, visible_brands=False,
                                    device_resembling_product=False, ai_generated=False),
                verification=dict(by="grok", status="admissible", reason="Test fixture"))


class AdmissionTests(unittest.TestCase):
    def test_exact_product_requires_local_regular_proof_and_no_lookalikes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "media"
            folder.mkdir()
            path = folder / "product.png"
            outside = root / "proof.txt"
            outside.write_text("outside")
            local = folder / "proof.txt"
            local.write_text("fixture permission")
            (folder / "link.txt").symlink_to(local)
            (folder / "parent").symlink_to(root, target_is_directory=True)
            os.mkfifo(folder / "fifo.txt")
            rights = fixture(path, "photo", "a"*64)
            rights.update(depicts="exact_product", asin="B00DEMO001", authorization=dict(
                type="owner_shot", by="Fixture author", date="2026-11-18",
                scope=["commercial_video"], evidence_path=local.name,
                evidence_sha256=medialib.digest(local), recorded_by="Fixture recorder",
                reviewed_by_human=True))
            medialib.check_rights(rights, path, rights["sha256"], {})
            (folder / "hardlink.txt").hardlink_to(local)
            for candidate in ("hardlink.txt", str(local), "../proof.txt", "link.txt", "parent/proof.txt", "fifo.txt", "README.md"):
                with self.subTest(candidate=candidate), self.assertRaisesRegex(
                    medialib.MediaRefusal, "^exact_product_unauthorized$"
                ):
                    rights["authorization"]["evidence_path"] = candidate
                    medialib.check_rights(rights, path, rights["sha256"], {})
            rights["content_checks"]["device_resembling_product"] = True
            with self.assertRaisesRegex(medialib.MediaRefusal, "^device_resembling_product$"):
                medialib.check_rights(rights, path, rights["sha256"], {})

    def test_refusals(self):
        path = Path("fixture.png")
        sha = "a"*64
        baseline = fixture(path, "photo", sha)
        rules = [
            (("file",), "wrong", "file_mismatch"),
            (("verification", "status"), "uncertain", "verification_not_admissible"),
            (("sha256",), "b"*64, "sha256_mismatch"),
            (("license", "quote"), " ", "license_quote_missing"),
            (("source", "page_url"), "http://example.test", "https_required"),
            (("source", "file_url"), "https://m.media-amazon.com/a", "forbidden_source"),
            (("source", "page_url"), "https://a.media-demo.org/a", "forbidden_source"),
            (("license", "url"), "http://example.test", "https_required"),
            (("license", "commercial_use"), False, "commercial_use_unproven"),
            (("license", "modification"), False, "modification_unproven"),
            (("scope", "commercial_video"), False, "commercial_video_unproven"),
            (("content_checks", "identifiable_faces"), True, "identifiable_faces"),
            (("content_checks", "visible_brands"), True, "visible_brands"),
            (("content_checks", "ai_generated"), True, "ai_generated"),
            (("content_checks", "device_resembling_product"), True, "device_resembling_product"),
            (("depicts",), "exact_product", "exact_product_unauthorized"),
            (("kind",), "unknown", "invalid_kind"),
            (("source", "provider"), "unknown", "invalid_provider"),
            (("license", "attribution_required"), True, "attribution_unproven"),
        ]
        for fields, value, code in rules:
            with self.subTest(code=code):
                data = copy.deepcopy(baseline)
                node = data if len(fields) == 1 else data[fields[0]]
                node[fields[-1]] = value
                with self.assertRaisesRegex(medialib.MediaRefusal, "^"+code+"$"):
                    medialib.check_rights(data, path, sha, {})
        with self.assertRaisesRegex(medialib.MediaRefusal, "registered_refusal"):
            medialib.check_rights(baseline, path, sha, {sha})
        del baseline["content_checks"]["ai_generated"]
        with self.assertRaisesRegex(medialib.MediaRefusal, "rights_incomplete"):
            medialib.check_rights(baseline, path, sha, {})


@unittest.skipUnless(FFMPEG and os.environ.get("VIDEOFORGE_LIMITED_RUN"), "limited local FFmpeg")
class LibraryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.refusals = self.root / "refusals.json"
        self.refusals.write_text("[]")
        self.lib = medialib.MediaLibrary(self.root / "library", refusals=self.refusals,
                                        ffmpeg=FFMPEG, threads=2)

    def add(self, path, kind, **fields):
        rights = self.root / f"{path.stem}.json"
        rights.write_text(json.dumps({**fixture(path, kind), **fields}))
        return self.lib.import_media(path, rights)

    def test_photo_duplicate_search_preview_and_sheet(self):
        a, b, banned = (self.root / f"{name}.png" for name in ("a", "b", "refused"))
        for path, color in zip((a, b, banned), ("red", "blue", "green")):
            generate(f"color={color}:s=1920x720", path, "-frames:v", "1")
        self.lib.reference_root = self.root
        self.refusals.write_text(json.dumps([{"path": banned.name, "sha256": medialib.digest(banned)}]))
        self.assertEqual(len(self.lib.refused_reference_hashes(self.lib.banned())), 1)
        one = self.add(a, "photo")
        stored = self.lib.resolve(one["sha256"])
        stamp = stored["path"].stat().st_mtime_ns
        self.assertEqual(self.lib.import_media(a), one)
        self.assertEqual(stored["path"].stat().st_mtime_ns, stamp)
        self.assertEqual(stored["badge"], "Ambiance")
        self.add(b, "photo")
        self.assertEqual(len(self.lib.search(kind="photo", tags=["grill"], min_size=(1920, 700),
                                             depicts="ambiance", admitted_only=True)), 2)
        self.assertEqual(self.lib.search(min_duration=1), [])
        pairs = self.lib.duplicates()
        self.assertEqual(len(pairs), 3)
        self.assertEqual(sum(row["refused_reference"] for row in pairs), 2)
        poster = Path(self.lib.preview(one["sha256"])["poster"])
        stamp = poster.stat().st_mtime_ns
        self.lib.preview(one["sha256"])
        self.assertEqual(poster.stat().st_mtime_ns, stamp)
        sheet = self.lib.sheet(self.root / "sheet.png")
        self.assertEqual(medialib.digest(sheet["path"]), sheet["sha256"])
        stored["path"].write_bytes(b"tampered")
        self.assertEqual(self.lib.verify(one["sha256"])[one["sha256"]]["code"], "sha256_mismatch")

    def test_clip_preview_and_authorization(self):
        path = self.root / "a.mp4"
        generate("testsrc2=s=720x720:r=24:d=2.1", path, "-f", "lavfi", "-i",
                 "sine=frequency=440:duration=2.1", "-c:a", "aac", "-c:v", "libx264", "-shortest")
        evidence = self.root / "authorization.txt"
        evidence.write_text("Synthetic fixture permission")
        asin = "B000000001"
        entry = self.add(path, "clip", depicts="exact_product", asin=asin, authorization=dict(
            type="owner_shot", by="Fixture author", date="2026-11-18",
            evidence_path=evidence.name, evidence_sha256=medialib.digest(evidence),
            recorded_by="Fixture recorder", reviewed_by_human=True,
            scope=["commercial_video"], platforms=["shorts"]))
        self.assertEqual(entry["probe"]["fps"], 24)
        self.assertTrue(entry["probe"]["audio"])
        self.assertEqual(len(entry["dhash"]), 3)
        with self.assertRaisesRegex(medialib.MediaRefusal, "exact_product_unauthorized"):
            self.lib.resolve(entry["sha256"], asin="B012345678")
        with self.assertRaisesRegex(medialib.MediaRefusal, "platform_unproven"):
            self.lib.resolve(entry["sha256"], asin=asin, platform="tiktok")
        result = self.lib.preview(entry["sha256"])
        measured = medialib.probe(result["video"], "clip", ffmpeg=FFMPEG, threads=2)
        self.assertEqual((measured["width"], measured["height"]), (540, 960))
        self.assertFalse(measured["audio"])
        self.assertLessEqual(measured["duration"], 6)
        evidence.unlink()
        self.assertEqual(self.lib.search(asin=asin, admitted_only=True), [])
        with self.assertRaisesRegex(medialib.MediaRefusal, "exact_product_unauthorized"):
            self.lib.resolve(entry["sha256"], asin=asin)

    def test_missing_proof_resolution_and_duration(self):
        image, clip, tiny = (self.root / name for name in ("tiny.png", "short.mp4", "slow.mp4"))
        generate("color=blue:s=320x240", image, "-frames:v", "1")
        generate("color=blue:s=720x720:r=24:d=1.5", clip, "-c:v", "libx264")
        generate("color=blue:s=720x720:r=15:d=2.2", tiny, "-c:v", "libx264")
        self.assertEqual(self.add(image, "photo")["admission"]["code"], "resolution_too_low")
        self.assertEqual(self.add(clip, "clip")["admission"]["code"], "clip_too_short")
        self.assertEqual(self.add(tiny, "clip")["admission"]["code"], "resolution_too_low")
        path = self.root / "missing.png"
        path.write_bytes(b"no proof")
        self.assertEqual(self.lib.import_media(path)["admission"]["code"], "rights_missing_or_invalid")

    def test_registered_refusal_overrides_prior_admission_through_each_entry_point(self):
        path = self.root / "photo.png"
        generate("testsrc2=s=1920x720", path, "-frames:v", "1")
        admitted = self.add(path, "photo")
        sha = admitted["sha256"]
        expected = dict(status="refused", code="registered_refusal")
        for operation in ("import", "verify", "resolve"):
            with self.subTest(operation=operation):
                medialib.atomic_json(self.lib.registry, {sha: admitted})
                self.refusals.write_text(json.dumps([{"path": path.name, "sha256": sha}]))
                if operation == "import":
                    self.assertEqual(self.lib.import_media(path)["admission"], expected)
                elif operation == "verify":
                    self.assertEqual(self.lib.verify(sha)[sha], expected)
                else:
                    with self.assertRaisesRegex(medialib.MediaRefusal, "^registered_refusal$"):
                        self.lib.resolve(sha)
                self.assertEqual(self.lib.records()[sha]["admission"], expected)

        from tools import vf_media
        for command, value in (("import", str(path)), ("verify", sha), ("preview", sha)):
            with self.subTest(command=command), patch.object(
                vf_media, "MediaLibrary", return_value=self.lib
            ), patch.object(sys, "argv", ["vf_media.py", command, value]), redirect_stdout(StringIO()):
                self.assertEqual(vf_media.main(), 2)

    def test_probe_without_numeric_duration(self):
        for duration in ({}, {"duration": None}, {"duration": "2"}, {"duration": float("inf")}):
            with self.subTest(duration=duration):
                path = self.root / "clip.mp4"
                path.write_bytes(repr(duration).encode())
                with patch.object(medialib, "probe", return_value=dict(width=720, height=720, fps=24,
                                                                     **duration)):
                    result = self.add(path, "clip")
                self.assertEqual(result["admission"]["code"], "clip_too_short")
