import ast
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from twpipe.swarm import agents
from twpipe.swarm.agents import init
from twpipe.swarm.social import Rejection, sha, write_outbox


class SocialTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = init(self.temp.name)
        work = self.root / "work/1/out"
        work.mkdir(parents=True)
        self.video = b"fake-video"
        (work / "video.mp4").write_bytes(self.video)
        # These outbox I/O tests use a byte fixture in place of a commercial render.
        self.commercial_check = patch("twpipe.swarm.social.verify_commercial_manifest")
        self.journal_check = patch("twpipe.swarm.social.render_journal.verify")
        self.journal_check.start()
        self.addCleanup(self.journal_check.stop)
        self.commercial_check.start()
        self.addCleanup(self.commercial_check.stop)
        self.manifest = {
            "product": {"asin": "B012345678"},
            "qa": {"ok": True}, "published": False,
            "video_sha256": sha(self.video),
            "post_id": "1", "video_file": "video.mp4",
            "duration_seconds": 22, "width": 1080, "height": 1920,
        }
        self.manifest_path = work / "manifest.json"
        self.manifest_path.write_text(json.dumps(self.manifest))
        self.brief = {
            "asin": "B012345678",
            "hook": {"text": "Découvrez cet outil"},
            "beats": [{"text": "Présentation"}],
            "cta": {"text": "Consultez la sélection"},
            "disclosure": "Lien affilié : commission possible.",
            "hashtags": ["#outil"],
        }

    def tearDown(self):
        self.temp.cleanup()

    def snapshot(self):
        return {
            path.name: path.read_bytes()
            for path in (self.root / "outbox").iterdir()
        }

    def test_commercial_manifest_refusals(self):
        self.commercial_check.stop()
        self.journal_check.stop()
        for fields in (
            {"purpose": "technical_demo", "commercial_status": "BLOCKED", "publishable": False},
            {"commercial_status": "PASS", "publishable": True},
            {"commercial_status": "BLOCKED"}, {"commercial_status": "REJECT"},
            {"commercial_status": "PASS"}, {"published": True, "commercial_status": "PASS"},
        ):
            with self.subTest(fields=fields):
                self.manifest_path.write_text(json.dumps({**self.manifest, **fields}))
                with self.assertRaisesRegex(Rejection, "^render_journal_mismatch$"):
                    write_outbox(self.root, "1", self.brief)
                self.assertEqual(self.snapshot(), {})

    def test_native_storyboard_without_swarm_metadata_is_refused(self):
        nested = self.manifest_path.parent / "storyboard"
        nested.mkdir()
        self.manifest_path.unlink()
        (nested / "manifest.json").write_text(json.dumps({"qa": {"ok": True}}))
        (nested / "video.mp4").write_bytes(self.video)
        with self.assertRaisesRegex(Rejection, "^storyboard_swarm_metadata_missing$"):
            agents.quality_gate({"post_id": "1"}, {"racine": self.root})
        self.assertEqual(self.snapshot(), {})

    def test_currency_and_rating_variants_are_refused(self):
        from twpipe.swarm.social import validate_text
        for text in (
            "USD 10", "EUR 10", "15000 FCFA", "GBP 4", "one buck",
            "price", "20% off", "discount", "deal", "dollar", "euro",
            "4,8 sur 5", "4.8 out of 5", "4.8/5", "stars",
            "rating", "reviews", "avis",
        ):
            with self.subTest(text=text):
                with self.assertRaises(Rejection):
                    validate_text(text)
        self.assertEqual(self.snapshot(), {})

    def test_manifest_hash_is_checked_on_the_single_used_read(self):
        from unittest.mock import patch
        from twpipe.swarm import social as module
        original = module.read_bytes
        expected = sha(self.manifest_path.read_bytes())
        changed = dict(self.manifest, duration_seconds=23)
        changed_raw = json.dumps(changed).encode()
        reads = []

        def read(path):
            if Path(path) == self.manifest_path:
                reads.append(path)
                return changed_raw
            return original(path)

        charge = {
            "post_id": "1", "accumule": {
                "QUALITY_GATE": {"manifest_sha256": expected},
                "FORGE": {"brief": self.brief},
            },
        }
        with patch("twpipe.swarm.social.read_bytes", side_effect=read):
            with self.assertRaisesRegex(Rejection, "^manifeste_modifie$"):
                agents.social(charge, {"racine": self.root})
        self.assertEqual(len(reads), 1)
        self.assertEqual(self.snapshot(), {})

    def test_second_outbox_write_failure_cleans_new_files(self):
        from unittest.mock import patch
        from twpipe.swarm import social as module
        original = module.atomic
        calls = []

        def failing(path, data):
            calls.append(path)
            original(path, data)
            if len(calls) == 2:
                self.assertFalse((self.root / "outbox/1_tiktok.json").exists())
                raise OSError("fixture")

        with patch("twpipe.swarm.social.atomic", side_effect=failing):
            with self.assertRaises(OSError):
                write_outbox(self.root, "1", self.brief)
        self.assertEqual(self.snapshot(), {})

        replace = module.os.replace

        def fail_install(source, destination, **options):
            if options.get("dst_dir_fd") is not None and destination == "1_youtube.json":
                raise OSError("fixture: second installation")
            return replace(source, destination, **options)

        with patch.object(module.os, "replace", side_effect=fail_install):
            with self.assertRaisesRegex(OSError, "second installation"):
                write_outbox(self.root, "1", self.brief)
        self.assertEqual(self.snapshot(), {})
        write_outbox(self.root, "1", self.brief)
        self.assertEqual(len(self.snapshot()), 3)

    def test_outbox_rollback_keeps_preexisting_identical_files(self):
        from unittest.mock import patch
        write_outbox(self.root, "1", self.brief)
        preserved = self.root / "outbox/1_tiktok.json"
        before = preserved.read_bytes()
        (self.root / "outbox/1_youtube.json").unlink()
        (self.root / "outbox/1.mp4").unlink()
        with patch("twpipe.swarm.social.atomic", side_effect=OSError("fixture")):
            with self.assertRaises(OSError):
                write_outbox(self.root, "1", self.brief)
        self.assertEqual(self.snapshot(), {"1_tiktok.json": before})

    def test_hardlinked_reads_are_refused(self):
        import os
        from twpipe.swarm.social import quality, read_bytes
        duplicate = self.root / "manifest-copy.json"
        os.link(self.manifest_path, duplicate)
        with self.assertRaisesRegex(Rejection, "^chemin_interdit$"):
            quality(self.root, "1")
        with self.assertRaisesRegex(Rejection, "^chemin_interdit$"):
            read_bytes(duplicate)
        self.assertEqual(self.snapshot(), {})

    def test_symlink_exchange_before_open_is_refused(self):
        import os
        from unittest.mock import patch
        from twpipe.swarm.social import read_bytes
        original = os.open
        target = self.root / "replacement.json"
        target.write_bytes(b"outside")
        exchanged = False

        def swapping(path, flags, *args, **kwargs):
            nonlocal exchanged
            if path == "manifest.json" and kwargs.get("dir_fd") is not None:
                if not exchanged:
                    exchanged = True
                    self.manifest_path.unlink()
                    self.manifest_path.symlink_to(target)
            return original(path, flags, *args, **kwargs)

        with patch("twpipe.swarm.social.os.open", side_effect=swapping):
            with self.assertRaisesRegex(Rejection, "^chemin_interdit$"):
                read_bytes(self.manifest_path)
        self.assertTrue(exchanged)

    def test_fields_and_idempotence(self):
        write_outbox(self.root, "1", self.brief)
        before = self.snapshot()
        write_outbox(self.root, "1", self.brief)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(before["1.mp4"], self.video)
        common = {
            "post_id", "platform", "video_file", "video_sha256",
            "duration_seconds", "width", "height", "hook", "caption",
            "hashtags", "disclosures", "status", "published",
            "created_from_manifest_sha256",
        }
        tiktok = json.loads(before["1_tiktok.json"])
        youtube = json.loads(before["1_youtube.json"])
        self.assertEqual(set(tiktok), common)
        self.assertEqual(set(youtube), common | {
            "title", "description", "made_for_kids", "privacy_status",
        })
        self.assertTrue(tiktok["caption"].endswith("Link in bio."))
        self.assertLessEqual(len(tiktok["caption"]), 2200)
        self.assertEqual(tiktok["disclosures"], {
            "commercial_content": True, "brand_organic": False,
            "affiliate": True, "text": self.brief["disclosure"],
        })
        self.assertEqual(tiktok["video_file"], "outbox/1.mp4")
        self.assertEqual(tiktok["video_sha256"], sha(self.video))
        self.assertEqual(
            tiktok["created_from_manifest_sha256"],
            sha(self.manifest_path.read_bytes()),
        )
        for payload in (tiktok, youtube):
            self.assertFalse(payload["published"])
            self.assertEqual(payload["status"], "pending_manual_approval")
        self.assertIn("#Shorts", youtube["title"])
        self.assertLessEqual(len(youtube["title"]), 100)
        self.assertTrue(youtube["description"].startswith(self.brief["disclosure"]))
        self.assertIn("/go/B012345678", youtube["description"])
        self.assertFalse(youtube["made_for_kids"])
        self.assertEqual(youtube["privacy_status"], "private")

    def test_changed_manifest_preserves_files(self):
        write_outbox(self.root, "1", self.brief)
        before = self.snapshot()
        self.manifest["duration_seconds"] = 23
        self.manifest_path.write_text(json.dumps(self.manifest))
        with self.assertRaisesRegex(Rejection, "^outbox_conflit$"):
            write_outbox(self.root, "1", self.brief)
        self.assertEqual(before, self.snapshot())

    def test_forbidden_text(self):
        for text, code in (
            ("Seulement 19,99 €", "prix_interdit"),
            ("Seulement $19.99", "prix_interdit"),
            ("Une note de 4/5", "note_interdite"),
            ("Déjà 120 avis", "avis_interdits"),
            ("Résultats garantis", "promesse_interdite"),
            ("Visitez https://example.com", "url_interdite"),
            ("Visitez amzn.to/produit", "url_interdite"),
        ):
            with self.subTest(text=text):
                brief = dict(self.brief, hook={"text": text})
                with self.assertRaisesRegex(Rejection, "^" + code + "$"):
                    write_outbox(self.root, "1", brief)
                self.assertEqual(self.snapshot(), {})

    def test_beats_appear_in_caption_and_are_filtered(self):
        write_outbox(self.root, "1", self.brief)
        payload = json.loads(self.snapshot()["1_tiktok.json"])
        self.assertEqual(payload["hook"], self.brief["hook"]["text"])
        self.assertIn("Présentation", payload["caption"])

    def test_forbidden_beat_prevents_all_output(self):
        brief = dict(self.brief, beats=[{"text": "Seulement 19 €"}])
        with self.assertRaisesRegex(Rejection, "^prix_interdit$"):
            write_outbox(self.root, "1", brief)
        self.assertEqual(self.snapshot(), {})

    def test_quality_limits_and_failed_marker(self):
        from twpipe.swarm.social import quality
        for field, value in (
            ("width", 720), ("height", 1080),
            ("duration_seconds", 19.9), ("duration_seconds", 24.1),
        ):
            with self.subTest(field=field, value=value):
                manifest = dict(self.manifest, **{field: value})
                self.manifest_path.write_text(json.dumps(manifest))
                with self.assertRaisesRegex(Rejection, "^qa_echec$"):
                    quality(self.root, "1")
        self.manifest_path.write_text(json.dumps(self.manifest))
        marker = self.manifest_path.with_name("qa-failed.json")
        marker.write_text("{}")
        with self.assertRaisesRegex(Rejection, "^qa_echec$"):
            quality(self.root, "1")
        marker.unlink()
        self.manifest_path.unlink()
        with self.assertRaisesRegex(Rejection, "^qa_echec$"):
            quality(self.root, "1")
        self.assertEqual(self.snapshot(), {})

    def test_network_imports_and_shell(self):
        forbidden = ("urllib.request", "http.client", "socket", "requests")
        for path in Path(agents.__file__).parent.glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    module = node.module or ""
                    names = [module] + [
                        module + "." + alias.name for alias in node.names
                    ]
                for name in names:
                    self.assertFalse(any(
                        name == banned or name.startswith(banned + ".")
                        for banned in forbidden
                    ), (path.name, name))
                if isinstance(node, ast.Call):
                    for keyword in node.keywords:
                        if keyword.arg == "shell":
                            self.assertIsInstance(keyword.value, ast.Constant)
                            self.assertIs(keyword.value.value, False)


if __name__ == "__main__":
    unittest.main()
