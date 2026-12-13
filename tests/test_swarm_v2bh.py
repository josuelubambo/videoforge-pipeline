"""Contrat V2b-h de reprise du rendu."""
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from twpipe.swarm import agents
from twpipe.swarm.bus import Bus
from twpipe.swarm.social import Rejection


RENDERER = r'''
import json
import pathlib
import sys
import time

brief = json.loads(pathlib.Path(sys.argv[1]).read_text())
out = pathlib.Path(sys.argv[2])
calls = out.parent / "calls.txt"
with calls.open("a") as stream:
    stream.write("render\n")
mode = brief["hook"]["voice"]
if mode == "timeout":
    time.sleep(30)
elif mode == "qa":
    (out / "qa-failed.json").write_text(json.dumps({"error": "voix 25,2 s"}))
    sys.exit(1)
elif mode == "checks":
    (out / "qa-failed.json").write_text(json.dumps({
        "checks": {"duration": False}
    }))
    sys.exit(1)
elif mode != "ok":
    print("premiere ligne", file=sys.stderr)
    print("hook: maximum 3 lines of 16 characters", file=sys.stderr)
    print("", file=sys.stderr)
    sys.exit(2)
else:
    (out / "manifest.json").write_text("{}")
    (out / "video.mp4").write_bytes(b"video")
'''


class RenderCorrectionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = agents.init(Path(self.temporary.name) / "circuit")
        self.script = Path(self.temporary.name) / "renderer.py"
        self.script.write_text(RENDERER)
        self.brief = {
            "post_id": "p1",
            "asin": "B000000001",
            "product_name": "Produit",
            "source_text": "Texte source confidentiel de cet article.",
            "hook": {"text": "Accroche", "voice": "refuse", "clip": "media/a.mp4"},
            "beats": [{"text": "Plan", "voice": "Voix", "image": "media/b.png"}],
            "cta": {"text": "Suite", "voice": "Suite"},
            "disclosure": "Affiliation",
        }
        media = self.root / "briefs" / "media"
        media.mkdir()
        for name in ("a.mp4", "b.png"):
            (media / name).write_bytes(b"media")
            (media / (name + ".provenance.json")).write_text(
                '{"authorized": true}',
            )
        self.save_brief()
        self.charge = {
            "post_id": "p1",
            "accumule": {"MATCH": {
                "asin": self.brief["asin"],
                "product_name": self.brief["product_name"],
            }},
        }
        validated = agents.load_brief(self.charge, {"racine": self.root})
        self.charge["accumule"].update(HOOK=validated, FORGE=validated)
        self.charge["accumule"]["STUDIO"] = agents.studio(
            self.charge, {"racine": self.root},
        )
        bus = Bus(self.root / "missions.db")
        try:
            self.mission = bus.dispatch("p1", "VIDEOFORGE", self.charge)
        finally:
            bus.close()

    def save_brief(self):
        (self.root / "briefs" / "p1.json").write_text(json.dumps(self.brief))

    def row(self):
        bus = Bus(self.root / "missions.db")
        try:
            return bus.get(self.mission)
        finally:
            bus.close()

    def run_render(self, timeout=5):
        return agents.run_once(
            self.root,
            render_command=[sys.executable, str(self.script), "{brief}", "{work}"],
            timeout_s=timeout,
        )

    def calls(self):
        return (self.root / "work" / "p1" / "calls.txt").read_text().splitlines()

    def test_exit_two_blocks_without_attempt_and_preserves_reason(self):
        self.run_render()
        row = self.row()
        self.assertEqual(row["statut"], "BLOQUE")
        self.assertEqual(row["tentatives"], 0)
        self.assertEqual(
            row["erreur"],
            "rendu_a_corriger: hook: maximum 3 lines of 16 characters",
        )
        summary = agents.summaries([row])[0]
        self.assertEqual(summary["raison"], row["erreur"])

    def test_qa_error_blocks_without_attempt(self):
        self.brief["hook"]["voice"] = "qa"
        # Réinitialiser aussi la préparation avant le premier rendu.
        self.reprepare()
        self.run_render()
        self.assertEqual(self.row()["statut"], "BLOQUE")
        self.assertEqual(self.row()["tentatives"], 0)
        self.assertEqual(self.row()["erreur"], "rendu_a_corriger: voix 25,2 s")

    def reprepare(self):
        self.save_brief()
        self.charge["accumule"].pop("HOOK")
        self.charge["accumule"].pop("FORGE")
        validated = agents.load_brief(self.charge, {"racine": self.root})
        self.charge["accumule"].update(HOOK=validated, FORGE=validated)
        self.charge["accumule"]["STUDIO"] = agents.studio(
            self.charge, {"racine": self.root},
        )
        bus = Bus(self.root / "missions.db")
        try:
            bus.update_charge(self.mission, self.charge)
        finally:
            bus.close()

    def test_qa_failed_controls(self):
        self.brief["hook"]["voice"] = "checks"
        self.reprepare()
        self.run_render()
        self.assertIn("duration", self.row()["erreur"])
        self.assertEqual(self.row()["tentatives"], 0)

    def test_unchanged_brief_does_not_execute(self):
        self.run_render()
        before = self.row()
        self.assertEqual(self.run_render(), 0)
        self.assertEqual(self.calls(), ["render"])
        self.assertEqual(self.row(), before)

    def test_corrected_brief_archives_and_finishes_once(self):
        self.run_render()
        out = self.root / "work" / "p1" / "out"
        (out / "evidence.txt").write_text("ancien rendu")
        self.brief["hook"]["voice"] = "ok"
        self.save_brief()

        def gate(charge, context):
            work = context["racine"] / "work" / charge["post_id"] / "out"
            self.assertEqual((work / "video.mp4").read_bytes(), b"video")
            return {"manifest_sha256": "test", "video_sha256": "test"}

        def social(charge, context):
            path = context["racine"] / "outbox" / "p1.json"
            with path.open("x") as stream:
                json.dump({"post_id": charge["post_id"]}, stream)
            return {"outbox": str(path)}

        with patch.dict(agents.AGENTS, QUALITY_GATE=gate, SOCIAL=social):
            self.run_render()
            self.run_render()
        self.assertEqual(self.row()["statut"], "TERMINE")
        self.assertEqual(self.calls(), ["render", "render"])
        archived = out.parent / "out.rejete-1"
        self.assertEqual((archived / "evidence.txt").read_text(), "ancien rendu")
        self.assertTrue((out / "video.mp4").exists())
        self.assertEqual(len(list((self.root / "outbox").iterdir())), 1)
        self.assertEqual(
            json.loads((out.parent / "brief.json").read_text()), self.brief,
        )
        bus = Bus(self.root / "missions.db")
        try:
            self.assertTrue(all(row["statut"] == "TERMINE" for row in bus.rows()))
        finally:
            bus.close()

    def test_timeout_keeps_three_attempt_policy(self):
        self.brief["hook"]["voice"] = "timeout"
        self.reprepare()
        calls_path = self.root / "work" / "p1" / "calls.txt"

        class StartedRenderer(subprocess.Popen):
            def communicate(self, input=None, timeout=None):
                if timeout is not None:
                    # Start the short timeout after the fixture has logged this attempt.
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline and self.poll() is None:
                        if calls_path.exists() and len(calls_path.read_text().splitlines()) == number:
                            break
                        time.sleep(.01)
                    else:
                        self.kill()
                        super().communicate()
                        raise AssertionError("renderer did not log its attempt")
                return super().communicate(input=input, timeout=timeout)

        for number in range(1, 4):
            with patch.object(agents.subprocess, "Popen", StartedRenderer):
                self.run_render(timeout=0.1)
            row = self.row()
            self.assertEqual(row["tentatives"], number)
            self.assertEqual(row["erreur"], "TimeoutExpired")
            self.assertEqual(
                row["statut"], "ECHEC" if number == 3 else "EN_ATTENTE",
            )
        self.assertEqual(len(self.calls()), 3)

    def test_reason_is_bounded_and_source_is_not_disclosed(self):
        work = self.root / "work" / "p1" / "out"
        reason = agents.render_reason(work, self.brief, b"x" * 400)
        self.assertEqual(len(reason), 300)
        reason = agents.render_reason(
            work, self.brief, self.brief["source_text"].encode(),
        )
        self.assertEqual(reason, "diagnostic_masque")

    def test_corrected_brief_still_requires_authorized_media(self):
        self.run_render()
        self.brief["hook"]["voice"] = "ok"
        self.save_brief()
        provenance = self.root / "briefs" / "media" / "a.mp4.provenance.json"
        provenance.write_text('{"authorized": false}')
        self.run_render()
        self.assertEqual(self.row()["statut"], "BLOQUE")
        self.assertEqual(self.row()["erreur"], "media_non_autorise")
        self.assertEqual(self.calls(), ["render"])
        self.assertFalse((self.root / "work" / "p1" / "out.rejete-1").exists())


if __name__ == "__main__":
    unittest.main()
