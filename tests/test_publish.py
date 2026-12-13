import json
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

from twpipe.content import run as draft
from twpipe.publish import CONTENT, WP, publish, run


class PublishTests(unittest.TestCase):
    def context(self, directory):
        html = draft({
            "products": [{"asin": "B012345678", "title": "Candidate & sample"}],
            "whitelist": {"B012345678"},
        })["html"]
        return {
            "config": {
                "drafts_dir": Path(directory) / "drafts",
                "site_url": "https://example.invalid",
            },
            "html": html,
            "whitelist": {"B012345678"},
            "slug": "sample-draft",
            "title": "Sample & draft",
        }

    def test_publication_refused(self):
        with self.assertRaises(RuntimeError):
            publish()

    def test_dry_run_creates_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            context = self.context(directory)
            result = run(context)
            self.assertFalse(result["written"])
            self.assertFalse(context["config"]["drafts_dir"].exists())

    def test_wxr_and_metadata_remain_drafts(self):
        with tempfile.TemporaryDirectory() as directory:
            context = self.context(directory)
            result = run(context, dry_run=False)
            paths = result["files"]
            root = ET.parse(paths["wxr"]).getroot()
            self.assertEqual(root.tag, "rss")
            self.assertEqual(
                root.findtext(f"channel/{{{WP}}}wxr_version"), "1.2"
            )
            item = root.find("channel/item")
            self.assertEqual(item.findtext(f"{{{WP}}}status"), "draft")
            self.assertEqual(item.findtext(f"{{{WP}}}post_type"), "post")
            self.assertEqual(item.findtext(f"{{{CONTENT}}}encoded"), context["html"])
            metadata = json.loads(
                Path(paths["metadata"]).read_text(encoding="utf-8")
            )
            self.assertEqual(metadata["status"], "draft")
            self.assertFalse(metadata["quality"]["ready"])
            self.assertFalse(metadata["publish_enabled"])
            self.assertEqual(
                Path(paths["html"]).read_text(encoding="utf-8"), context["html"]
            )

    def test_existing_files_are_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            context = self.context(directory)
            first = run(context, dry_run=False)
            original = Path(first["files"]["html"]).read_bytes()
            second = run(context, dry_run=False)
            self.assertNotEqual(first["files"], second["files"])
            self.assertEqual(Path(first["files"]["html"]).read_bytes(), original)

    def test_slug_traversal_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            context = self.context(directory)
            context["slug"] = "../escape"
            with self.assertRaises(ValueError):
                run(context, dry_run=False)


if __name__ == "__main__":
    unittest.main()
