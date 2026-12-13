from pathlib import Path
import tempfile
import unittest

from twpipe import config

ROOT = Path(__file__).resolve().parents[1]


class ConfigTests(unittest.TestCase):
    def test_example_and_safety(self):
        result = config.run({"config_path": ROOT / "config.example.toml"})
        self.assertEqual(result["config"]["amazon_tag"], "example-20")
        self.assertIsInstance(result["config"]["drafts_dir"], Path)
        self.assertFalse(result["publish_enabled"])
        self.assertFalse(result["network_enabled"])
        self.assertTrue(result["dry_run"])

    def test_toml_cannot_enable_safety_flags(self):
        original = (ROOT / "config.example.toml").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.toml"
            path.write_text(original + "\nNETWORK_ENABLED = true\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                config.load_config(path)


if __name__ == "__main__":
    unittest.main()
