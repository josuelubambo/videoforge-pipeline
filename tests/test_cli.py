from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

from twpipe.cli import main

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "tests" / "data"


class CliTests(unittest.TestCase):
    def invoke(self, args):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(args)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_research(self):
        code, output, errors = self.invoke([
            "research", "--csv", str(DATA / "products.csv")
        ])
        self.assertEqual(code, 0, errors)
        self.assertEqual(json.loads(output)["count"], 2)

    def test_draft_then_check(self):
        code, html, errors = self.invoke([
            "draft",
            "--csv", str(DATA / "products.csv"),
            "--whitelist", str(DATA / "whitelist.txt"),
        ])
        self.assertEqual(code, 0, errors)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "draft.html"
            path.write_text(html, encoding="utf-8")
            code, output, errors = self.invoke([
                "check", "--html", str(path),
                "--whitelist", str(DATA / "whitelist.txt"),
            ])
            self.assertEqual(code, 1, errors)
            self.assertIn("placeholder_remaining", json.loads(output)["errors"])

    def test_prepare_defaults_to_dry_run(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            html = directory / "draft.html"
            html.write_text("<p>Incomplete draft</p>", encoding="utf-8")
            config = directory / "config.toml"
            config.write_text(
                (ROOT / "config.example.toml").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            code, output, errors = self.invoke([
                "prepare", "--config", str(config),
                "--html", str(html),
                "--whitelist", str(DATA / "whitelist.txt"),
                "--title", "Example", "--slug", "example",
            ])
            self.assertEqual(code, 0, errors)
            self.assertTrue(json.loads(output)["dry_run"])
            self.assertFalse((directory / "drafts").exists())

    def test_metrics(self):
        code, output, errors = self.invoke([
            "metrics", "--config", str(ROOT / "config.example.toml"),
            "--csv", str(DATA / "clicks.csv"),
        ])
        self.assertEqual(code, 0, errors)
        self.assertEqual(json.loads(output)["total_clicks"], 4)

    def test_invalid_input_returns_error(self):
        code, output, errors = self.invoke([
            "research", "--csv", str(DATA / "invalid_products.csv")
        ])
        self.assertEqual(code, 2)
        self.assertEqual(output, "")
        self.assertIn("Erreur", errors)


if __name__ == "__main__":
    unittest.main()
