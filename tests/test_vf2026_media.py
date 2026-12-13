"""Exclusion registry, exact file admission and rights rechecks."""
import copy
from pathlib import Path
import tempfile
import unittest

from twpipe.videoforge import media, storyboard_render

ROOT = Path(__file__).resolve().parents[1]


class MediaTests(unittest.TestCase):
    def test_staging_exclusion_registry_is_complete(self):
        registry = media.load_registry()
        self.assertEqual(len(registry), 285)
        self.assertEqual(len({item["asin"] for item in registry}), 95)
        self.assertEqual(len({item["sha256"] for item in registry}), 285)
        for item in registry:
            self.assertTrue(media.registered(item["sha256"], registry))
            self.assertTrue(item["path"].startswith(item["asin"] + "/"))

    def test_snapshot_refuses_renamed_excluded_bytes_and_links(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "renamed.png").write_bytes(b"denied")
            sha = media.digest(root / "renamed.png")
            registry = [{"sha256": sha, "status": media.DENIED}]
            with self.assertRaisesRegex(ValueError, "unlicensed_registry_image"):
                media.snapshot(root, "renamed.png", "0"*64, registry, root / "copy.png")
            (root / "link.png").symlink_to(root / "renamed.png")
            with self.assertRaises(OSError):
                media.snapshot(root, "link.png", sha, [], root / "symlink-copy.png")
            for unsafe in ("/tmp/path", "../path", "x/./y"):
                self.assertFalse(media.safe_path(unsafe))

    def test_resolve_rechecks_changed_evidence_and_excluded_lineage(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "plate.png"
            source.write_bytes(b"media bytes")
            proof = root / "rights.txt"
            proof.write_text("Agreement for worldwide use.")
            rights = dict(license="example license", authorized_by="owner", evidence="agreement 1")
            item = dict(path=source.name, sha256=media.digest(source), kind="photo", depiction="ambience",
                        provenance=dict(rights, source_type="owner", scope_video=True))
            entry = dict(rights, path=source.name, sha256=item["sha256"], license_verified=True,
                         depicts="ambience", evidence_path=proof.name, evidence_sha256=media.digest(proof),
                         lineage_verified=True, ancestor_sha256=[], video_scope=dict(
                             commercial_video=True, transformations=True, platforms=["shorts"],
                             territory="worldwide", valid_from="2020-01-01", valid_until=None))
            context = dict(admitted_media=[entry], registry=media.load_registry())
            doc = dict(product={"asin": "B00DEMO001"}, scenes=[{"scene_id": "test", "media": item}])
            stage = root / "stage"
            stage.mkdir()
            sources, _ = storyboard_render.resolve_media(doc, context, root, stage, "shorts")
            self.assertEqual(sources["test"].read_bytes(), source.read_bytes())
            proof.write_text("Changed.")
            with self.assertRaisesRegex(ValueError, "media_evidence_hash_mismatch"):
                storyboard_render.resolve_media(doc, context, root, stage, "shorts")
            changed = copy.deepcopy(context)
            changed["admitted_media"][0]["ancestor_sha256"] = [changed["registry"][0]["sha256"]]
            with self.assertRaisesRegex(ValueError, "unlicensed_registry_image"):
                storyboard_render.resolve_media(doc, changed, root, stage, "shorts")


if __name__ == "__main__":
    unittest.main()
