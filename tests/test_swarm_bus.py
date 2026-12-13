import hashlib
import io
import json
import sys
from contextlib import redirect_stdout
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from twpipe.swarm.agents import enqueue, init, run_once
from twpipe.swarm.bus import Bus, CIRCUIT, canonical
from twpipe.swarm.__main__ import main

RENDER = """
import hashlib,json,pathlib,sys
p=pathlib.Path(sys.argv[1])
v=b'fake-video'
(p/'video.mp4').write_bytes(v)
(p/'manifest.json').write_text(json.dumps({
'qa':{'ok':True},'published':False,
'video_sha256':hashlib.sha256(v).hexdigest(),
'post_id':'1','video_file':'video.mp4','product':{'asin':'B012345678'},
'duration_seconds':22,'width':1080,'height':1920}))
(p/'render-count').write_text(str(int((p/'render-count').read_text())+1)
if (p/'render-count').exists() else '1')
"""


class BusTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = init(self.temp.name)
        self.bus = Bus(self.root / "missions.db")

    def tearDown(self):
        self.bus.close()
        self.temp.cleanup()

    def test_idempotence_and_atomic_successor(self):
        mid = self.bus.dispatch("1", "RADAR", {"x": 1})
        self.assertEqual(mid, self.bus.dispatch("1", "RADAR", {"x": 1}))
        self.bus.claim("RADAR")
        self.bus.complete(mid, {"ok": True})
        self.bus.complete(mid, {"ignored": True})
        self.assertEqual(mid, self.bus.dispatch("1", "RADAR", {"x": 1}))
        self.assertEqual(len(self.bus.rows()), 2)
        self.assertEqual(self.bus.rows()[1]["parent_id"], mid)

    def test_claim_two_connections(self):
        mid = self.bus.dispatch("1", "RADAR", {})
        ready = threading.Event()
        start = threading.Event()
        attempted = threading.Event()
        finished = threading.Event()
        results = []
        errors = []

        def competing_claim():
            other = None
            try:
                other = Bus(self.root / "missions.db")

                def trace(statement):
                    if statement.strip().upper() == "BEGIN IMMEDIATE":
                        attempted.set()

                other.connection.set_trace_callback(trace)
                ready.set()
                if not start.wait(5):
                    raise AssertionError("Premier claim non démarré")
                results.append(other.claim("RADAR"))
            except BaseException as error:
                errors.append(error)
            finally:
                if other is not None:
                    other.close()
                finished.set()

        worker = threading.Thread(target=competing_claim)
        worker.start()
        original_get = self.bus.get

        def inspect_while_locked(mission_id):
            row = original_get(mission_id)
            self.assertTrue(self.bus.connection.in_transaction)
            self.assertEqual(row["statut"], "EN_COURS")
            start.set()
            self.assertTrue(
                attempted.wait(5),
                "La seconde connexion doit tenter BEGIN IMMEDIATE",
            )
            self.assertFalse(
                finished.wait(0.2),
                "Le second claim doit attendre le verrou du premier",
            )
            self.assertEqual(
                sum(r["statut"] == "EN_COURS" for r in self.bus.rows()), 1,
            )
            return row

        try:
            self.assertTrue(ready.wait(5), "Seconde connexion non prête")
            with patch.object(self.bus, "get", side_effect=inspect_while_locked):
                claimed = self.bus.claim("RADAR")
            self.assertEqual(claimed["id"], mid)
        finally:
            start.set()
            self.bus.connection.rollback()
            worker.join(6)

        self.assertFalse(worker.is_alive(), "Le second claim doit terminer")
        self.assertEqual(errors, [])
        self.assertEqual(results, [None])
        rows = self.bus.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["statut"], "EN_COURS")
        self.assertEqual(rows[0]["tentatives"], 1)

    def test_three_attempts(self):
        mid = self.bus.dispatch("1", "RADAR", {})
        for attempt in range(1, 4):
            self.assertEqual(self.bus.claim("RADAR")["tentatives"], attempt)
            self.bus.fail(mid, "test")
        self.assertEqual(self.bus.get(mid)["statut"], "ECHEC")
        self.assertEqual(self.bus.get(mid)["erreur"], "test")
        self.assertIsNone(self.bus.claim("RADAR"))

    def test_recover_age_and_exhaustion(self):
        mid = self.bus.dispatch("1", "RADAR", {})
        self.bus.claim("RADAR")
        self.assertEqual(self.bus.recover_stale(3600), 0)
        self.assertEqual(self.bus.recover_stale(0), 1)
        self.assertEqual(self.bus.get(mid)["tentatives"], 1)
        self.bus.claim("RADAR")
        self.bus.recover_stale(0)
        self.bus.claim("RADAR")
        self.bus.recover_stale(0)
        self.assertEqual(self.bus.get(mid)["statut"], "ECHEC")
        self.assertEqual(self.bus.get(mid)["erreur"], "stale_max_tentatives")

    def test_existing_database_migration(self):
        import sqlite3
        path = self.root / "legacy.db"
        connection = sqlite3.connect(path)
        connection.executescript("""
            CREATE TABLE missions (
                id INTEGER PRIMARY KEY,
                post_id TEXT NOT NULL,
                cible TEXT NOT NULL,
                statut TEXT NOT NULL CHECK (
                    statut IN ('EN_ATTENTE','EN_COURS','TERMINE','ECHEC')
                ),
                cle TEXT NOT NULL UNIQUE,
                charge TEXT NOT NULL,
                resultat TEXT,
                tentatives INTEGER NOT NULL DEFAULT 0,
                erreur TEXT,
                cree_le TEXT NOT NULL,
                maj_le TEXT NOT NULL,
                parent_id INTEGER REFERENCES missions(id)
            );
            INSERT INTO missions VALUES (
                1,'1','HOOK','EN_ATTENTE','legacy','{}',NULL,0,NULL,
                '2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00',NULL
            );
        """)
        connection.close()
        migrated = Bus(path)
        try:
            self.assertEqual(migrated.get(1)["cle"], "legacy")
            migrated.claim("HOOK")
            migrated.block(1, "brief_absent")
            self.assertEqual(migrated.get(1)["statut"], "BLOQUE")
            self.assertEqual(migrated.get(1)["tentatives"], 0)
        finally:
            migrated.close()
        reopened = Bus(path)
        try:
            self.assertEqual(len(reopened.rows()), 1)
            self.assertEqual(reopened.get(1)["erreur"], "brief_absent")
        finally:
            reopened.close()

    def test_claim_noop_returns_none_without_consuming_attempt(self):
        mid = self.bus.dispatch("1", "RADAR", {})
        self.bus.connection.executescript("""
            CREATE TRIGGER refuse_claim BEFORE UPDATE OF statut ON missions
            WHEN NEW.statut='EN_COURS'
            BEGIN SELECT RAISE(IGNORE); END;
        """)
        self.assertIsNone(self.bus.claim("RADAR"))
        self.assertEqual(self.bus.get(mid)["tentatives"], 0)
        self.assertEqual(self.bus.get(mid)["statut"], "EN_ATTENTE")

    def test_recover_does_not_change_completed_missions(self):
        mid = self.bus.dispatch("1", "RADAR", {})
        self.bus.claim("RADAR")
        self.bus.complete(mid, {}, advance=False)
        self.assertEqual(self.bus.recover_stale(0), 0)
        self.assertEqual(self.bus.get(mid)["statut"], "TERMINE")

    def test_complete_noop_does_not_dispatch_successor(self):
        mid = self.bus.dispatch("1", "RADAR", {})
        self.bus.claim("RADAR")
        self.bus.connection.executescript("""
            CREATE TRIGGER refuse_complete BEFORE UPDATE OF statut ON missions
            WHEN NEW.statut='TERMINE'
            BEGIN SELECT RAISE(IGNORE); END;
        """)
        with self.assertRaisesRegex(ValueError, "^mission_non_active$"):
            self.bus.complete(mid, {})
        self.assertEqual(len(self.bus.rows()), 1)
        self.assertEqual(self.bus.get(mid)["statut"], "EN_COURS")

    def test_reserved(self):
        for target in ("SYSTEM", "SENTINEL"):
            with self.assertRaisesRegex(ValueError, "^cible_interdite$"):
                self.bus.dispatch("1", target, {})


class CircuitTests(unittest.TestCase):
    def setUp(self):
        # The fake renderer exercises circuit orchestration and replay.
        commercial_check = patch("twpipe.swarm.social.verify_commercial_manifest")
        journal_check = patch("twpipe.swarm.social.render_journal.verify")
        journal_check.start()
        self.addCleanup(journal_check.stop)
        commercial_check.start()
        self.addCleanup(commercial_check.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.root = init(self.temp.name)
        (self.root / "articles.jsonl").write_text(json.dumps({
            "id": 1, "slug": "outil", "title": "Outil",
            "categories": ["home"], "asins": ["B012345678"],
            "content": "<h3>Outil</h3>",
        }) + "\n", encoding="utf-8")
        (self.root / "whitelist.txt").write_text("B012345678\n")
        self.brief = {
            "post_id": "1", "asin": "B012345678", "product_name": "Outil",
            "source_text": "Outil présenté dans la source.",
            "hook": {
                "text": "Découvrez cet outil", "voice": "Voix",
                "clip": "media/hook.mp4",
            },
            "beats": [{
                "text": "Présentation", "voice": "Voix",
                "image": "media/outil.jpg",
            }],
            "cta": {"text": "Découvrez la sélection", "voice": "Voix"},
            "disclosure": "Lien affilié : une commission peut être perçue.",
        }
        (self.root / "briefs/1.json").write_text(
            json.dumps(self.brief), encoding="utf-8",
        )
        media = self.root / "briefs/media"
        media.mkdir()
        for name in ("hook.mp4", "outil.jpg"):
            (media / name).write_bytes(b"media-fixture")
            (media / (name + ".provenance.json")).write_text(
                json.dumps({"authorized": True}),
            )
        enqueue(self.root, "articles.jsonl", "whitelist.txt", ["1"])
        self.command = [sys.executable, "-c", RENDER, "{work}"]

    def tearDown(self):
        self.temp.cleanup()

    def rows(self):
        bus = Bus(self.root / "missions.db")
        try:
            return bus.rows()
        finally:
            bus.close()

    def run_pipeline(self, **kwargs):
        return run_once(self.root, render_command=self.command, **kwargs)

    def test_second_worker_exits_without_mutation(self):
        import fcntl
        lock = self.root / ".swarm.lock"
        with lock.open("a+b") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            before = self.snapshot()
            with patch("twpipe.swarm.agents.AGENTS") as handlers:
                output = io.StringIO()
                with redirect_stdout(output):
                    self.assertEqual(main(["run-once", str(self.root)]), 0)
                handlers.__getitem__.assert_not_called()
            self.assertEqual(json.loads(output.getvalue()), {
                "raison": "deja_en_cours",
            })
            self.assertEqual(self.snapshot(), before)

    def test_existing_unsafe_render_never_runs_command(self):
        cases = (
            ({"published": True}, "published_interdit", "ECHEC"),
            ({"video_sha256": "wrong"}, "sha256_incoherent", "BLOQUE"),
            ({"qa": {"ok": False}}, "qa_echec", "BLOQUE"),
            (None, "chemin_interdit", "ECHEC"),
        )
        for index, (change, reason, status) in enumerate(cases):
            with self.subTest(reason=reason):
                if index:
                    self.tearDown()
                    self.setUp()
                self.assertEqual(self.run_pipeline(max_missions=5), 5)
                out = self.root / "work/1/out"
                if change is None:
                    (out / "unrelated-link").symlink_to(
                        self.root / "articles.jsonl",
                    )
                else:
                    (out / "video.mp4").write_bytes(b"video")
                    manifest = {
                        "qa": {"ok": True}, "published": False,
                        "video_sha256": hashlib.sha256(b"video").hexdigest(),
                        "post_id": "1", "video_file": "video.mp4",
                        "duration_seconds": 22, "width": 1080, "height": 1920,
                    }
                    manifest.update(change)
                    (out / "manifest.json").write_text(json.dumps(manifest))
                with patch("twpipe.swarm.agents.render") as renderer:
                    self.assertEqual(self.run_pipeline(), 1)
                    renderer.assert_not_called()
                row = self.rows()[-1]
                self.assertEqual(row["cible"], "VIDEOFORGE")
                self.assertEqual(row["statut"], status)
                expected = (
                    "rendu_a_corriger: " + reason
                    if status == "BLOQUE" else reason
                )
                self.assertEqual(row["erreur"], expected)
                if status == "BLOQUE":
                    self.assertEqual(row["tentatives"], 0)

    def test_render_exceptions_consume_one_attempt_per_run(self):
        import subprocess
        self.assertEqual(self.run_pipeline(max_missions=5), 5)
        mission_id = self.rows()[-1]["id"]
        for attempt, error in enumerate((
            subprocess.TimeoutExpired(["fixture"], 1),
            subprocess.CalledProcessError(1, ["fixture"]),
            subprocess.TimeoutExpired(["fixture"], 1),
        ), 1):
            with patch(
                "twpipe.swarm.agents.render", side_effect=error,
            ) as renderer:
                self.assertEqual(self.run_pipeline(), 1)
                renderer.assert_called_once()
            rows = self.rows()
            self.assertEqual(len(rows), 6)
            row = rows[-1]
            self.assertEqual(row["id"], mission_id)
            self.assertEqual(row["cible"], "VIDEOFORGE")
            self.assertEqual(row["tentatives"], attempt)
            self.assertEqual(
                row["statut"], "ECHEC" if attempt == 3 else "EN_ATTENTE",
            )
            self.assertEqual(row["erreur"], type(error).__name__)
        with patch("twpipe.swarm.agents.render") as renderer:
            self.assertEqual(self.run_pipeline(), 0)
            renderer.assert_not_called()

    def test_only_selected_blocked_mission_is_reactivated(self):
        bus = Bus(self.root / "missions.db")
        try:
            for post_id in ("2", "3"):
                mid = bus.dispatch(post_id, "HOOK", {})
                bus.claim("HOOK")
                bus.block(mid, "brief_absent")
        finally:
            bus.close()
        self.assertEqual(self.run_pipeline(max_missions=1), 1)
        blocked = [row for row in self.rows() if row["post_id"] in ("2", "3")]
        self.assertEqual([row["statut"] for row in blocked], ["BLOQUE", "BLOQUE"])
        self.assertEqual([row["tentatives"] for row in blocked], [0, 0])

    def test_changed_enqueue_is_refused_with_exit_two(self):
        before = self.rows()
        (self.root / "whitelist.txt").write_text("B999999999\n")
        output = io.StringIO()
        with redirect_stdout(output):
            code = main([
                "enqueue", str(self.root), "--articles", "articles.jsonl",
                "--whitelist", "whitelist.txt", "--post-id", "1",
            ])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(output.getvalue()), {
            "post_id": "1", "raison": "post_id_deja_engage",
        })
        self.assertEqual(self.rows(), before)

    def test_status_preserves_zero_attempts(self):
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["status", str(self.root)]), 0)
        self.assertEqual(
            output.getvalue().splitlines()[1],
            "1\tRADAR\tEN_ATTENTE\t0\t",
        )

    def test_render_receives_staged_brief_path(self):
        command = [
            sys.executable, "-c",
            "import pathlib,sys; "
            "pathlib.Path(sys.argv[2]).joinpath('brief-path').write_text(sys.argv[1])",
            "{brief}", "{work}",
        ]
        run_once(self.root, render_command=command, max_missions=6)
        self.assertEqual(
            (self.root / "work/1/out/brief-path").read_text(),
            str(self.root / "work/1/brief.json"),
        )

    def test_pulse_write_failure_rolls_back_completion(self):
        from unittest.mock import patch
        self.run_pipeline(max_missions=8)
        with patch(
            "twpipe.swarm.agents.write_pulse",
            side_effect=OSError("fixture"),
        ):
            with self.assertRaises(OSError):
                self.run_pipeline()
        self.assertEqual(self.rows()[-1]["statut"], "EN_COURS")
        self.assertFalse((self.root / "pulse/1.json").exists())
        self.assertEqual(self.run_pipeline(), 1)
        pulse = json.loads((self.root / "pulse/1.json").read_bytes())
        self.assertEqual(pulse["etapes"]["PULSE"]["statut"], "TERMINE")

    def test_complete_and_replay(self):
        self.assertEqual(self.run_pipeline(), 9)
        rows = self.rows()
        self.assertEqual(
            [r["cible"] for r in rows],
            [
                "RADAR", "MATCH", "HOOK", "FORGE", "STUDIO",
                "VIDEOFORGE", "QUALITY_GATE", "SOCIAL", "PULSE",
            ],
        )
        self.assertTrue(all(r["statut"] == "TERMINE" for r in rows))
        before = {
            p.name: p.read_bytes() for p in (self.root / "outbox").iterdir()
        }
        self.assertEqual(len(before), 3)
        self.assertEqual(self.run_pipeline(), 0)
        self.assertEqual([r["id"] for r in rows], [r["id"] for r in self.rows()])
        self.assertEqual(before, {
            p.name: p.read_bytes() for p in (self.root / "outbox").iterdir()
        })
        pulse = json.loads((self.root / "pulse/1.json").read_bytes())
        for name in ("vues", "clics", "ventes"):
            self.assertIsNone(pulse[name])
        self.assertEqual(pulse["mesures"], "UNKNOWN")
        self.assertEqual(set(pulse["etapes"]), set(CIRCUIT))
        for row in self.rows():
            stage = pulse["etapes"][row["cible"]]
            self.assertEqual(stage["statut"], "TERMINE")
            self.assertEqual(
                stage["resultat_sha256"],
                hashlib.sha256(canonical(row["resultat"]).encode()).hexdigest(),
            )
        pulse_before = (self.root / "pulse/1.json").read_bytes()
        self.assertEqual(self.run_pipeline(), 0)
        self.assertEqual(
            (self.root / "pulse/1.json").read_bytes(), pulse_before,
        )

    def test_missing_brief_blocks_then_resumes_without_duplicate(self):
        path = self.root / "briefs/1.json"
        path.unlink()
        self.assertEqual(self.run_pipeline(), 3)
        blocked = self.rows()[-1]
        self.assertEqual(blocked["statut"], "BLOQUE")
        self.assertEqual(blocked["erreur"], "brief_absent")
        self.assertEqual(blocked["tentatives"], 0)
        for _ in range(4):
            self.assertEqual(self.run_pipeline(), 1)
            self.assertEqual(self.rows()[-1]["tentatives"], 0)
            self.assertEqual(self.rows()[-1]["statut"], "BLOQUE")
        output = io.StringIO()
        with redirect_stdout(output):
            main(["status", str(self.root)])
        self.assertIn("HOOK\tBLOQUE\t0\tbrief_absent", output.getvalue())
        enqueue(self.root, "articles.jsonl", "whitelist.txt", ["1"])
        path.write_text(json.dumps(self.brief))
        self.assertEqual(self.run_pipeline(), 7)
        rows = self.rows()
        self.assertEqual(len(rows), 9)
        self.assertEqual(rows[2]["id"], blocked["id"])
        self.assertTrue(all(row["statut"] == "TERMINE" for row in rows))
        self.assertEqual(self.run_pipeline(), 0)

    def test_invalid_brief_schema_blocks(self):
        path = self.root / "briefs/1.json"
        for mutation in (
            {"hook": "ancien schéma"},
            {"cta": "ancien schéma"},
            {"beats": ["ancien schéma"]},
            {"music": "interdite.mp3"},
        ):
            with self.subTest(mutation=mutation):
                path.write_text(json.dumps(dict(self.brief, **mutation)))
                self.run_pipeline()
                self.assertEqual(self.rows()[-1]["statut"], "BLOQUE")
                self.assertEqual(self.rows()[-1]["erreur"], "brief_invalide")
                self.assertEqual(self.rows()[-1]["tentatives"], 0)
        path.write_text(json.dumps(self.brief))
        self.run_pipeline()
        self.assertTrue(all(row["statut"] == "TERMINE" for row in self.rows()))

    def test_missing_media_blocks_and_resumes(self):
        path = self.root / "briefs/media/outil.jpg"
        path.unlink()
        self.run_pipeline()
        self.assertEqual(self.rows()[-1]["cible"], "STUDIO")
        self.assertEqual(self.rows()[-1]["statut"], "BLOQUE")
        self.assertEqual(self.rows()[-1]["erreur"], "media_absent")
        self.assertEqual(self.rows()[-1]["tentatives"], 0)
        path.write_bytes(b"media-fixture")
        self.run_pipeline()
        self.assertTrue(all(row["statut"] == "TERMINE" for row in self.rows()))
        self.assertEqual(
            (self.root / "work/1/media/outil.jpg").read_bytes(), b"media-fixture",
        )
        self.assertTrue(
            (self.root / "work/1/media/outil.jpg.provenance.json").is_file(),
        )

    def test_qa_failed_file_prevents_social(self):
        self.run_pipeline(max_missions=6)
        out = self.root / "work/1/out"
        manifest = out / "manifest.json"
        original = manifest.read_bytes()
        manifest.unlink()
        marker = out / "qa-failed.json"
        marker.write_text('{"ok": false}')
        self.run_pipeline()
        self.assertEqual(self.rows()[-1]["statut"], "BLOQUE")
        self.assertEqual(self.rows()[-1]["erreur"], "rendu_a_corriger: qa_echec")
        self.assertFalse(any(row["cible"] == "SOCIAL" for row in self.rows()))
        self.assertEqual(list((self.root / "outbox").iterdir()), [])
        marker.unlink()
        manifest.write_bytes(original)
        self.assertEqual(self.run_pipeline(), 3)
        self.assertTrue(all(row["statut"] == "TERMINE" for row in self.rows()))

    def test_render_command_defaults(self):
        import subprocess
        self.assertEqual(self.run_pipeline(max_missions=5), 5)
        bus = Bus(self.root / "missions.db")
        try:
            mission = bus.claim("VIDEOFORGE")
            from twpipe.swarm.agents import videoforge
            with patch("twpipe.swarm.agents.subprocess.Popen") as popen:
                process = popen.return_value
                process.returncode = 0
                process.communicate.return_value = (None, b"")
                result = videoforge(mission["charge"], {
                    "racine": self.root, "threads": 2,
                })
            self.assertTrue(result["executed"])
            from twpipe.swarm import agents
            popen.assert_called_once_with(
                [
                    sys.executable, "-m", "twpipe.videoforge.short",
                    str(self.root / "work/1/brief.json"),
                    str(self.root / "work/1/out"),
                    "--execute", "--threads", "2",
                ],
                start_new_session=True,
                cwd=Path(agents.__file__).resolve().parents[2],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            process.communicate.assert_called_once_with(timeout=900)
        finally:
            bus.close()

    def test_invalid_cli_arguments_exit_two(self):
        from contextlib import redirect_stderr
        for options in (
            ["--max-missions", "-1"],
            ["--timeout-s", "0"],
            ["--threads", "0"],
            ["--render-command", "{}"],
            ["--render-command", "["],
        ):
            with self.subTest(options=options):
                with redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as error:
                        main(["run-once", str(self.root), *options])
                self.assertEqual(error.exception.code, 2)

    def test_bad_qa_or_hash(self):
        for field, value, code in (
            ("qa", {"ok": False}, "qa_echec"),
            ("video_sha256", "wrong", "sha256_incoherent"),
        ):
            with self.subTest(field=field):
                # Chaque sous-cas utilise un nouvel identifiant.
                self.run_pipeline(max_missions=6)
                path = self.root / "work/1/out/manifest.json"
                original = path.read_bytes()
                manifest = json.loads(original)
                manifest[field] = value
                path.write_text(json.dumps(manifest))
                self.run_pipeline()
                rows = self.rows()
                self.assertEqual(rows[-1]["erreur"], "rendu_a_corriger: " + code)
                self.assertFalse(any(r["cible"] == "SOCIAL" for r in rows))
                self.assertEqual(list((self.root / "outbox").iterdir()), [])
                # Remettre le fixture à zéro pour le second sous-cas.
                if field == "qa":
                    self.tearDown()
                    self.setUp()

    def test_interrupted_render_reuses_output(self):
        self.run_pipeline(max_missions=5)
        bus = Bus(self.root / "missions.db")
        try:
            mission = bus.claim("VIDEOFORGE")
            from twpipe.swarm.agents import videoforge
            videoforge(mission["charge"], {
                "racine": self.root, "render_command": self.command,
            })
            self.assertEqual(bus.recover_stale(0), 1)
        finally:
            bus.close()
        self.run_pipeline()
        self.assertEqual(
            (self.root / "work/1/out/render-count").read_text(), "1",
        )
        self.assertEqual(
            len([r for r in self.rows() if r["cible"] == "VIDEOFORGE"]), 1,
        )
        self.assertEqual(len(list((self.root / "work").rglob("video.mp4"))), 1)

    def snapshot(self):
        return {
            str(path.relative_to(self.root)): (
                hashlib.sha256(path.read_bytes()).hexdigest()
                if path.is_file() else None
            )
            for path in self.root.rglob("*")
        }

    def test_dry_run(self):
        before = self.snapshot()
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(self.run_pipeline(dry_run=True), 6)
        self.assertEqual(self.snapshot(), before)
        plan = json.loads(output.getvalue())
        self.assertEqual(
            [entry["etape"] for entry in plan["plan"]],
            list(CIRCUIT[:6]),
        )
        render = plan["plan"][-1]["resultat"]
        self.assertFalse(render["executed"])
        self.assertEqual(render["command"], [
            sys.executable, "-c", RENDER, str(self.root / "work/1/out"),
        ])
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(self.rows()[0]["statut"], "EN_ATTENTE")
        self.assertEqual(self.run_pipeline(), 9)
        self.assertTrue(all(row["statut"] == "TERMINE" for row in self.rows()))
        self.assertEqual(
            (self.root / "work/1/out/render-count").read_text(), "1",
        )

    def test_dry_run_predicts_missing_brief_without_changes(self):
        (self.root / "briefs/1.json").unlink()
        before = self.snapshot()
        output = io.StringIO()
        with redirect_stdout(output):
            self.run_pipeline(dry_run=True)
        self.assertEqual(self.snapshot(), before)
        plan = json.loads(output.getvalue())
        self.assertEqual(plan["plan"][-1]["raison"], "brief_absent")
        self.assertEqual(plan["synthese"][0]["statut"], "BLOQUE")

    def test_dry_run_predicts_missing_media_without_changes(self):
        (self.root / "briefs/media/outil.jpg").unlink()
        before = self.snapshot()
        output = io.StringIO()
        with redirect_stdout(output):
            self.run_pipeline(dry_run=True)
        self.assertEqual(self.snapshot(), before)
        plan = json.loads(output.getvalue())
        self.assertEqual(plan["plan"][-1]["etape"], "STUDIO")
        self.assertEqual(plan["plan"][-1]["raison"], "media_absent")

    def test_incoherent_brief_blocks_and_resumes(self):
        path = self.root / "briefs/1.json"
        for field, value in (
            ("asin", "B999999999"), ("product_name", "Autre outil"),
            ("post_id", "2"),
        ):
            with self.subTest(field=field):
                path.write_text(json.dumps(dict(self.brief, **{field: value})))
                self.run_pipeline()
                blocked = self.rows()[-1]
                self.assertEqual(blocked["statut"], "BLOQUE")
                self.assertEqual(blocked["tentatives"], 0)
                self.assertEqual(
                    blocked["erreur"],
                    f"brief_incoherent: {field} attendu "
                    + json.dumps(self.brief[field], ensure_ascii=False),
                )
        path.write_text(json.dumps(self.brief))
        self.assertEqual(self.run_pipeline(), 7)
        self.assertEqual(len(self.rows()), 9)
        self.assertTrue(all(row["statut"] == "TERMINE" for row in self.rows()))

    def test_unauthorized_media_blocks_and_resumes(self):
        path = self.root / "briefs/media/outil.jpg.provenance.json"
        path.write_text('{"authorized": false}')
        self.run_pipeline()
        blocked = self.rows()[-1]
        self.assertEqual(blocked["cible"], "STUDIO")
        self.assertEqual(blocked["statut"], "BLOQUE")
        self.assertEqual(blocked["erreur"], "media_non_autorise")
        self.assertEqual(blocked["tentatives"], 0)
        path.write_text('{"authorized": true}')
        self.run_pipeline()
        self.assertTrue(all(row["statut"] == "TERMINE" for row in self.rows()))

    def test_changed_validated_brief_remains_definitive(self):
        self.run_pipeline(max_missions=3)
        path = self.root / "briefs/1.json"
        path.write_text(json.dumps(dict(self.brief, product_name="Modifié")))
        self.run_pipeline()
        self.assertEqual(self.rows()[-1]["statut"], "ECHEC")
        self.assertEqual(self.rows()[-1]["erreur"], "brief_modifie")

    def test_blocked_cli_returns_zero_and_json_summary(self):
        (self.root / "briefs/1.json").unlink()
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["run-once", str(self.root)]), 0)
        summary = json.loads(output.getvalue())["synthese"]
        self.assertEqual(summary, [{
            "post_id": "1", "etape_courante": "HOOK",
            "statut": "BLOQUE", "raison": "brief_absent",
        }])
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["status", str(self.root)]), 0)
        self.assertEqual(
            json.loads(output.getvalue().splitlines()[-1])["synthese"],
            summary,
        )


if __name__ == "__main__":
    unittest.main()
