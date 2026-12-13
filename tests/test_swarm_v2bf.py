import contextlib
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from twpipe.swarm import agents
from twpipe.swarm.__main__ import main
from twpipe.swarm.bus import Bus
from twpipe.swarm.social import Rejection, validate_text


class SwarmV2bfTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = agents.init(Path(self.temporary.name) / "root")

    def video_mission(self):
        brief = {"fixture": True}
        directory = self.root / "work" / "p"
        directory.mkdir(parents=True)
        (directory / "brief.json").write_text(json.dumps(brief))
        (directory / "out").mkdir()
        charge = {
            "post_id": "p",
            "accumule": {
                "FORGE": {"brief": brief},
                "STUDIO": {"media_sha256": {}},
            },
        }
        bus = Bus(self.root / "missions.db")
        try:
            mission_id = bus.dispatch("p", "VIDEOFORGE", charge)
        finally:
            bus.close()
        return brief, mission_id, directory / "out"

    def row(self, mission_id):
        bus = Bus(self.root / "missions.db")
        try:
            return bus.get(mission_id)
        finally:
            bus.close()

    def test_timeout_artifact_blocks_then_resumes(self):
        self.check_timeout_resume(remove_output=False)

    def test_timeout_artifact_resumes_after_manual_output_removal(self):
        self.check_timeout_resume(remove_output=True)

    def check_timeout_resume(self, remove_output):
        _, mission_id, output = self.video_mission()
        brief = {
            "post_id": "p", "asin": "B012345678", "product_name": "Outil",
            "source_text": "Présentation de cet outil.",
            "hook": {
                "text": "Découvrez cet outil", "voice": "Voix",
                "clip": "media/hook.mp4",
            },
            "beats": [{
                "text": "Présentation", "voice": "Voix",
                "image": "media/image.png",
            }],
            "cta": {"text": "Découvrez la suite", "voice": "Voix"},
            "disclosure": "Lien affilié",
        }
        brief_path = self.root / "briefs/p.json"
        brief_path.write_text(json.dumps(brief))
        media = self.root / "briefs/media"
        media.mkdir()
        for name in ("hook.mp4", "image.png"):
            (media / name).write_bytes(b"fixture")
            (media / (name + ".provenance.json")).write_text(
                json.dumps({"authorized": True}),
            )
        charge = self.row(mission_id)["charge"]
        charge["accumule"]["MATCH"] = {
            "asin": brief["asin"], "product_name": brief["product_name"],
        }
        charge["accumule"]["FORGE"] = {"brief": brief}
        charge["accumule"]["STUDIO"] = agents.studio(
            charge, {"racine": self.root},
        )
        bus = Bus(self.root / "missions.db")
        try:
            bus.update_charge(mission_id, charge)
        finally:
            bus.close()

        def timeout(command, context):
            (output / "qa-failed.json").write_text("{}")
            raise subprocess.TimeoutExpired(command, 0.01)

        with patch.object(agents, "render", side_effect=timeout) as renderer:
            self.assertEqual(agents.run_once(self.root, max_missions=1), 1)
        renderer.assert_called_once()
        blocked = self.row(mission_id)
        self.assertEqual(blocked["statut"], "BLOQUE")
        self.assertEqual(blocked["erreur"], "rendu_a_corriger: qa_echec")
        self.assertEqual(blocked["tentatives"], 0)
        with patch.object(agents, "render") as renderer:
            self.assertEqual(agents.run_once(self.root, max_missions=1), 0)
        renderer.assert_not_called()
        self.assertEqual(self.row(mission_id), blocked)
        self.assertEqual((output / "qa-failed.json").read_text(), "{}")
        self.assertFalse((output.parent / "out.rejete-1").exists())

        original_brief = brief_path.read_bytes()
        if remove_output:
            (output / "qa-failed.json").unlink()
            output.rmdir()
        else:
            brief["source_text"] = "Nouvelle présentation de cet outil."
            brief_path.write_text(json.dumps(brief))
            self.assertNotEqual(brief_path.read_bytes(), original_brief)

        with patch.object(agents, "render") as renderer:
            self.assertEqual(agents.run_once(self.root, max_missions=1), 1)
        renderer.assert_called_once()
        self.assertEqual(self.row(mission_id)["statut"], "TERMINE")
        self.assertTrue(output.is_dir())
        self.assertFalse((output / "qa-failed.json").exists())
        archive = output.parent / "out.rejete-1"
        if remove_output:
            self.assertEqual(brief_path.read_bytes(), original_brief)
            self.assertFalse(archive.exists())
        else:
            self.assertEqual((archive / "qa-failed.json").read_text(), "{}")
            self.assertEqual(
                json.loads((output.parent / "brief.json").read_text()), brief,
            )

    def test_existing_invalid_outputs_block(self):
        for detail in (
            "qa_echec", "video_absente", "sha256_incoherent",
            "manifeste_invalide",
        ):
            with self.subTest(detail=detail):
                with patch.object(agents, "quality", side_effect=Rejection(detail)):
                    with self.assertRaisesRegex(
                        Rejection, "rendu_a_corriger: " + detail,
                    ):
                        agents.reusable_render(self.root, "p")
        for detail in ("published_interdit", "chemin_interdit"):
            with patch.object(agents, "quality", side_effect=Rejection(detail)):
                with self.assertRaisesRegex(Rejection, "^" + detail + "$"):
                    agents.reusable_render(self.root, "p")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Vérification /proc")
    def test_timeout_stops_grandchild(self):
        pid_file = self.root / "grandchild.pid"
        script = (
            "import pathlib,subprocess,sys,time;"
            "p=subprocess.Popen([sys.executable,'-c',"
            "'import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);"
            "time.sleep(60)']);"
            "pathlib.Path(sys.argv[1]).write_text(str(p.pid));"
            "time.sleep(60)"
        )
        try:
            with self.assertRaises(subprocess.TimeoutExpired):
                agents.render(
                    [sys.executable, "-c", script, str(pid_file)],
                    {"timeout_s": 3},
                )
            self.assertTrue(pid_file.exists())
            pid = int(pid_file.read_text())
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                status = Path(f"/proc/{pid}/stat")
                try:
                    if status.read_text().split()[2] == "Z":
                        break
                except FileNotFoundError:
                    # Reaped between two looks: the grandchild is gone.
                    break
                time.sleep(0.05)
            else:
                self.fail("Le petit-fils est encore actif")
        finally:
            if pid_file.exists():
                try:
                    os.kill(int(pid_file.read_text()), signal.SIGKILL)
                except ProcessLookupError:
                    pass

    def test_retry_clears_error_and_stale_keeps_attempt(self):
        bus = Bus(self.root / "missions.db")
        try:
            mission_id = bus.dispatch("p", "RADAR", {})
            bus.claim("RADAR")
            bus.block(mission_id, "brief_absent")
            bus.retry_blocked(mission_id)
            self.assertIsNone(bus.get(mission_id)["erreur"])
            bus.claim("RADAR")
            bus.recover_stale(0)
            self.assertEqual(bus.get(mission_id)["tentatives"], 1)
        finally:
            bus.close()

    def test_commercial_examples(self):
        accepted = (
            "result", "results", "Observe les results",
            "Présentation de cet outil", "#outil",
        )
        refused = (
            "15000FCFA", "10USD", "10€", "$10", "EUR 10",
            "4.8 stars", "4,8 sur 5", "4.5/5",
            "1200 reviews", "1 200 avis", "guaranteed",
            "results guaranteed", "garanti", "price 10", "10 deal",
            "#price 10", "10 #deal", "20% off",
            "one buck", "price", "discount", "deal", "dollar", "euro",
            "stars", "rating", "reviews", "avis", "star",
            "Mon avis sur cette star", "#deal", "#price",
            "#discount", "#dollar", "#euro", "#stars",
            "#rating", "#reviews", "#avis", "#buck",
        )
        for text in accepted:
            with self.subTest(accepted=text):
                validate_text(text)
        for text in refused:
            with self.subTest(refused=text):
                with self.assertRaises(Rejection):
                    validate_text(text)

    def test_enqueue_conflict_continues_and_returns_two(self):
        (self.root / "articles.jsonl").write_text("")
        (self.root / "allow.txt").write_text("B012345678\n")
        (self.root / "other.txt").write_text("B012345679\n")
        with contextlib.redirect_stdout(io.StringIO()):
            agents.enqueue(
                self.root, "articles.jsonl", "allow.txt", ["p"],
            )
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = main([
                "enqueue", str(self.root), "--articles", "articles.jsonl",
                "--whitelist", "other.txt", "--post-id", "p",
                "--post-id", "q",
            ])
        self.assertEqual(code, 2)
        reports = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual([item["post_id"] for item in reports], ["p", "q"])
        self.assertEqual(reports[0]["raison"], "post_id_deja_engage")
        bus = Bus(self.root / "missions.db")
        try:
            self.assertEqual({row["post_id"] for row in bus.rows()}, {"p", "q"})
        finally:
            bus.close()

    def snapshot(self):
        return {
            str(path.relative_to(self.root)): (
                path.read_bytes(), path.stat().st_mtime_ns,
            )
            for path in self.root.rglob("*") if path.is_file()
        }

    def test_zero_and_preview_leave_source_unchanged(self):
        import fcntl
        bus = Bus(self.root / "missions.db")
        try:
            bus.dispatch("p", "RADAR", {})
            bus.claim("RADAR")
        finally:
            bus.close()
        lock = self.root / ".swarm.lock"
        lock.touch()
        before = self.snapshot()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main([
                "run-once", str(self.root), "--max-missions", "0",
            ]), 0)
        self.assertEqual(self.snapshot(), before)
        with lock.open("rb") as stream:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            with patch.object(agents, "radar"):
                with patch.dict(agents.AGENTS, {"RADAR": lambda *args: {}}):
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(agents.run_once(
                            self.root, dry_run=True, max_missions=1,
                        ), 1)
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
