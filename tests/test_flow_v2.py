"""Regression tests supplied in files mode; execution remains unverified."""
import json
import socket
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

from twpipe.flow import CheckFailed, SECTIONS, build_draft, run_flow
from twpipe.jobs import JobError, run_job


class SimulatedInterruption(BaseException):
    pass


class FlowTests(unittest.TestCase):
    def test_complete_dry_run_and_repeat(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            data = root / "tests/data/v2"
            data.mkdir(parents=True)
            source = data / "products.csv"
            source.write_text(
                "asin,title,category,source,verified\n"
                "B000000001,Desk lamp,Home,local,0\n",
                encoding="utf-8",
            )
            sentinel = root / "outside.txt"
            sentinel.write_text("unchanged", encoding="utf-8")
            output = root / "output"
            before = {
                path.relative_to(root): path.read_bytes()
                for path in root.rglob("*") if path.is_file()
            }
            kwargs = {
                "title": "Desk lighting", "slug": "desk-lighting",
                "category": "Home", "site_url": "https://shop.example",
            }
            real_open = __import__("builtins").open
            real_io_open = __import__("io").open
            real_sql_connect = sqlite3.connect
            writes = []

            def check_write(file, mode):
                if isinstance(file, int):
                    return
                if any(flag in str(mode) for flag in ("w", "a", "x", "+")):
                    path = Path(file).resolve()
                    self.assertTrue(path.is_relative_to(output.resolve()))
                    writes.append(path)

            def checked_open(file, mode="r", *args, **options):
                check_write(file, mode)
                return real_open(file, mode, *args, **options)

            def checked_io_open(file, mode="r", *args, **options):
                check_write(file, mode)
                return real_io_open(file, mode, *args, **options)

            def checked_connect(database, *args, **options):
                path = Path(database).resolve()
                self.assertTrue(path.is_relative_to(output.resolve()))
                writes.append(path)
                return real_sql_connect(database, *args, **options)

            with (
                patch("builtins.open", side_effect=checked_open),
                patch("io.open", side_effect=checked_io_open),
                patch("sqlite3.connect", side_effect=checked_connect),
                patch.object(
                    socket, "socket",
                    side_effect=AssertionError("Network forbidden"),
                ),
            ):
                result = run_flow(source, output, **kwargs)
                repeated = run_flow(source, output, **kwargs)
                third = run_flow(source, output, **kwargs)
            self.assertTrue(writes)
            self.assertEqual(result, repeated)
            self.assertEqual(result, third)
            self.assertTrue(result["export"]["dry_run"])
            self.assertEqual(result["checks"], {"errors": [], "duplicates": []})
            after = {
                path.relative_to(root): path.read_bytes()
                for path in root.rglob("*")
                if path.is_file() and not path.is_relative_to(output)
            }
            self.assertEqual(before, after)
            article = json.loads(
                (output / "desk-lighting.json").read_text(encoding="utf-8")
            )
            self.assertEqual(article["status"], "draft")
            wxr = ET.parse(output / "desk-lighting.xml")
            ns = {"wp": "http://wordpress.org/export/1.2/"}
            self.assertEqual(wxr.findtext(".//wp:status", namespaces=ns), "draft")
            self.assertIsNone(wxr.find(".//wp:post_id", ns))
            with sqlite3.connect(output / "jobs.sqlite3") as connection:
                rows = connection.execute(
                    "SELECT kind, status, attempts FROM jobs ORDER BY kind"
                ).fetchall()
            self.assertEqual(rows, [
                ("check", "done", 1),
                ("draft", "done", 1),
                ("export", "done", 1),
                ("research", "done", 1),
            ])

    def test_running_check_recovers_original_snapshot(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "products.csv"
            source.write_text(
                "asin,title,category\nB000000001,Lamp,Home\n",
                encoding="utf-8",
            )
            output = root / "out"
            kwargs = {
                "title": "Desk lighting",
                "slug": "desk-lighting",
                "category": "Home",
            }

            def interrupted_job(kind, payload, handler, db, **options):
                self.assertEqual(options["max_attempts"], 3)
                if kind == "check":
                    def interrupt(data, context):
                        self.assertEqual(context.attempts, 1)
                        self.assertEqual(context.checkpoint["previous"], [])
                        raise SimulatedInterruption()

                    return run_job(kind, payload, interrupt, db, **options)
                return run_job(kind, payload, handler, db, **options)

            with patch("twpipe.flow.run_job", side_effect=interrupted_job):
                with self.assertRaises(SimulatedInterruption):
                    run_flow(source, output, **kwargs)

            with sqlite3.connect(output / "jobs.sqlite3") as connection:
                row = connection.execute(
                    "SELECT status, attempts, payload, checkpoint "
                    "FROM jobs WHERE kind='check'"
                ).fetchone()
            self.assertEqual(row[:2], ("running", 1))
            self.assertEqual(set(json.loads(row[2])), {
                "csv", "slug", "title", "category", "html_sha256",
            })
            self.assertEqual(json.loads(row[3])["previous"], [])

            # Recovery must not reread exports or rebuild the catalogue snapshot.
            with (
                patch.object(
                    Path, "glob",
                    side_effect=AssertionError("Snapshot must be reused"),
                ),
                patch(
                    "twpipe.flow.Catalog.articles",
                    side_effect=AssertionError("Snapshot must be reused"),
                ),
            ):
                result = run_flow(source, output, **kwargs)
            self.assertEqual(result["checks"], {"errors": [], "duplicates": []})
            with sqlite3.connect(output / "jobs.sqlite3") as connection:
                rows = connection.execute(
                    "SELECT kind, status, attempts FROM jobs ORDER BY kind"
                ).fetchall()
            self.assertEqual(rows, [
                ("check", "done", 2),
                ("draft", "done", 1),
                ("export", "done", 1),
                ("research", "done", 1),
            ])
            self.assertTrue((output / "desk-lighting.html").exists())

    def test_structure_and_escaping(self):
        html = build_draft("<Lamp>", [
            {"asin": "B000000001", "title": "<script>"},
        ])
        self.assertIn("&lt;Lamp&gt;", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn(
            '<p class="tw-disclosure"><em>Disclosure: This demo contains partner '
            'links.</em></p>',
            html,
        )
        for section in SECTIONS:
            self.assertIn(f"<h2>{section}</h2>", html)
        self.assertIn("PLACEHOLDER", html)
        self.assertIn('/go/B000000001?l=en', html)

    def test_duplicate_export_is_blocked_with_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            data = root / "tests/data/v2"
            data.mkdir(parents=True)
            source = data / "products.csv"
            source.write_text(
                "asin,title,category\nB000000001,Lamp,Home\n",
                encoding="utf-8",
            )
            output = root / "out"
            run_flow(
                source, output, title="Desk lamps", slug="desk-lamps",
                category="Home",
            )
            with self.assertRaises(JobError) as caught:
                run_flow(
                    source, output, title="Lighting guide", slug="lighting-guide",
                    category="Home",
                )
            self.assertIsInstance(caught.exception.__cause__, CheckFailed)
            self.assertFalse((output / "lighting-guide.html").exists())
            evidence = json.loads(
                (output / "lighting-guide.checks.json").read_text(encoding="utf-8")
            )
            self.assertIn(
                "same_asins", {pair["reason"] for pair in evidence["duplicates"]},
            )


if __name__ == "__main__":
    unittest.main()
