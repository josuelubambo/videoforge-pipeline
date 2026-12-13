from contextlib import closing, redirect_stdout
from datetime import date
from io import StringIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests.test_vf2026_medialib import FFMPEG, fixture, generate
from tests.test_vf2026_montage import shot
from tests.test_vf2026_voice_selection import write_selection
from tools import vf_media
from twpipe.swarm import agents
from twpipe.swarm.bus import Bus
from twpipe.swarm.social import Rejection, verify_commercial_manifest, write_outbox
from twpipe.videoforge import commercial, medialib, readiness, render_journal, short, storyboard_render, visual, voice_selection

ASIN = "B000000001"
TODAY = date(2026, 11, 19)


class ProductMediaReadyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.object(readiness, "REFERENCE_HASHES", self.root / "refused-hashes.json"))
        self.refusals = self.root / "refusals.json"
        self.refusals.write_text("[]")
        self.library = medialib.MediaLibrary(self.root / "library", refusals=self.refusals)
        self.library.root.mkdir()
        self.records = {}
        self.ids = [self.fixture(index, kind) for index, kind in enumerate(("photo", "clip", "photo"))]
        self.save()
        shots = [dict(depicts="exact_product", asin=ASIN, media_sha256=sha,
                      kind=self.records[sha]["kind"], weight=weight)
                 for sha, weight in zip(self.ids, (.3, .3, .4))]
        self.document = dict(product=dict(asin=ASIN), scenes=[
            dict(duration=dict(target=8), shots=shots),
            dict(duration=dict(target=12)),
        ])

    def fixture(self, index, kind):
        directory = self.root / str(index)
        directory.mkdir()
        extension = "mp4" if kind == "clip" else "png"
        media = directory / f"fixture.{extension}"
        media.write_bytes(f"Synthetic {kind} payload {index}".encode())
        proof = directory / "permission.txt"
        proof.write_text("Synthetic test fixture only")
        row = fixture(media, kind)
        row.update(depicts="exact_product", asin=ASIN, authorization=dict(
            type="owner_shot", by="Fixture author", date="2026-11-18",
            evidence_path=proof.name, evidence_sha256=medialib.digest(proof),
            recorded_by="Fixture recorder", reviewed_by_human=True, scope=["commercial_video"], platforms=["shorts"],
        ))
        sha = row["sha256"]
        rights = directory / "rights.json"
        rights.write_text(json.dumps(row))
        self.records[sha] = dict(row, origin_path=str(media), rights_path=str(rights),
                                 stored_extension=extension, dhash=[f"{index:016x}"],
                                 admission=dict(status="admissible", code=None), probe={})
        (self.library.root / f"{sha}.{extension}").write_bytes(media.read_bytes())
        return sha

    def save(self):
        self.library.registry.write_text(json.dumps(self.records))

    def evaluate(self, document=None, platform="shorts"):
        self.save()
        return readiness.product_media_ready(self.library, ASIN, document, platform=platform, today=TODAY)

    def test_ready_and_shared_thresholds(self):
        result = self.evaluate(self.document, "shorts")
        self.assertEqual(result["status"], "PRODUCT_MEDIA_READY")
        self.assertEqual(result["media"], sorted(self.ids))
        self.assertEqual(result["counts"]["planned_product_share"], .4)
        with patch.object(commercial, "MIN_EXACT_PRODUCT_SHARE", .41):
            self.assertIn("planned_product_share_low", self.evaluate(self.document)["reasons"])
        with patch.object(commercial, "MIN_EXACT_PRODUCT_SHOTS", 4):
            self.assertIn("planned_product_shots_low", self.evaluate(self.document)["reasons"])

    def test_no_exact_product_media(self):
        self.records.clear()
        self.assertIn("no_exact_product_media", self.evaluate()["reasons"])

    def test_insufficient_exact_product_media(self):
        del self.records[self.ids[2]]
        self.assertEqual(self.evaluate()["reasons"], ["insufficient_exact_product_media"])

    def test_exact_product_photo_missing(self):
        for sha in self.ids[::2]:
            del self.records[sha]
        self.assertIn("exact_product_photo_missing", self.evaluate()["reasons"])

    def test_exact_product_clip_missing(self):
        del self.records[self.ids[1]]
        self.assertIn("exact_product_clip_missing", self.evaluate()["reasons"])

    def test_authorization_scope_missing(self):
        self.records[self.ids[0]]["authorization"]["scope"] = []
        self.assertIn("authorization_scope_missing", self.evaluate()["reasons"])

    def test_authorization_expired(self):
        self.records[self.ids[0]]["authorization"]["expires_on"] = TODAY.isoformat()
        self.assertTrue(self.evaluate()["ready"])
        self.records[self.ids[0]]["authorization"]["expires_on"] = "2026-11-18"
        self.assertIn("authorization_expired", self.evaluate()["reasons"])

    def test_platform_not_covered(self):
        self.assertIn("platform_not_covered", self.evaluate(platform="reels")["reasons"])
        del self.records[self.ids[0]]["authorization"]["platforms"]
        self.assertIn("platform_not_covered", self.evaluate(platform="shorts")["reasons"])
        for platform in (None, "default", "unknown"):
            with self.subTest(platform=platform):
                self.assertIn("platform_not_covered", self.evaluate(platform=platform)["reasons"])

    def test_planned_weights_invalid(self):
        plans = self.document["scenes"][0]["shots"]
        for weights in ((1, 1, 1), (0, .5, .5), (True, .3, .4),
                        (float("inf"), .3, .4), (float("nan"), .3, .4)):
            with self.subTest(weights=weights):
                for plan, weight in zip(plans, weights):
                    plan["weight"] = weight
                result = self.evaluate(self.document)
                self.assertIn("planned_weights_invalid", result["reasons"])
                self.assertLessEqual(result["counts"]["planned_product_share"], 1)

    def test_proof_cannot_be_a_library_media(self):
        row = self.records[self.ids[0]]
        proof = Path(row["origin_path"]).with_name("permission.png")
        for sha in (self.ids[0], self.ids[1]):
            with self.subTest(sha=sha):
                proof.write_bytes(Path(self.records[sha]["origin_path"]).read_bytes())
                row["authorization"].update(evidence_path=proof.name, evidence_sha256=sha)
                self.assertIn("exact_product_unauthorized", self.evaluate()["reasons"])

    def test_human_review_and_matching_proof_are_required(self):
        row = self.records[self.ids[0]]
        for field, value in (("evidence_sha256", "0" * 64), ("recorded_by", ""),
                             ("reviewed_by_human", False), ("reviewed_by_human", 1)):
            with self.subTest(field=field, value=value), patch.dict(row["authorization"], {field: value}):
                self.assertIn("exact_product_unauthorized", self.evaluate()["reasons"])

    def test_planned_product_shots_low(self):
        self.document["scenes"][0]["shots"].pop()
        self.assertIn("planned_product_shots_low", self.evaluate(self.document)["reasons"])

    def test_planned_product_share_low(self):
        self.document["scenes"][1]["duration"]["target"] = 13
        self.assertIn("planned_product_share_low", self.evaluate(self.document)["reasons"])

    def test_planned_media_not_ready(self):
        self.document["scenes"][0]["shots"][0]["media_sha256"] = "f" * 64
        self.assertIn("planned_media_not_ready", self.evaluate(self.document)["reasons"])

    def test_asin_mismatch(self):
        self.document["scenes"][0]["shots"][0]["asin"] = "B000000002"
        self.assertIn("asin_mismatch", self.evaluate(self.document)["reasons"])

    def test_outside_proof_and_symlink_refused(self):
        row = self.records[self.ids[0]]
        outside = self.root / "permission.txt"
        outside.write_text("Synthetic evidence outside the media directory")
        (self.root / "0" / "link").symlink_to(outside)
        for path in ("../permission.txt", "link"):
            with self.subTest(path=path):
                row["authorization"]["evidence_path"] = path
                self.assertNotIn(self.ids[0], self.evaluate()["media"])

    def test_stored_sha_is_recalculated(self):
        (self.library.root / f"{self.ids[0]}.png").write_bytes(b"changed")
        self.assertNotIn(self.ids[0], self.evaluate()["media"])

    def test_registered_and_perceptual_refusals(self):
        self.refusals.write_text(json.dumps([dict(sha256=self.ids[0], path="refused.png",
                                                   dhash=["0000000000000000"])]))
        self.assertEqual(self.evaluate()["media"], [])
        self.assertEqual(self.library.records()[self.ids[0]]["admission"]["status"], "admissible")

    def test_live_expiry_cannot_be_hidden_by_registry(self):
        path = Path(self.records[self.ids[0]]["rights_path"])
        row = json.loads(path.read_text())
        row["authorization"]["expires_on"] = "2026-11-18"
        path.write_text(json.dumps(row))
        self.assertIn("authorization_expired", self.evaluate()["reasons"])

    def test_ready_catalogue_empty_library(self):
        catalogue = self.root / "catalogue-source.json"
        catalogue.write_text(json.dumps([{"asin": ASIN}, {"asin": ASIN}]))
        stdout = StringIO()
        with patch.object(medialib, "ROOT", self.root), redirect_stdout(stdout), patch(
            "sys.argv", ["vf_media.py", "--library", str(self.root / "empty"),
                         "ready", "--catalogue", str(catalogue)]
        ):
            self.assertEqual(vf_media.main(), 2)
        result = json.loads(stdout.getvalue())
        self.assertEqual((result["total"], result["ready"]), (1, 0))
        output = self.root / "essais/readiness"
        self.assertEqual(json.loads((output / "catalogue.json").read_text()), result)
        self.assertEqual(result["ready_by_platform"], dict(shorts=0, tiktok=0, reels=0))
        self.assertEqual(set(result["products"][ASIN]), set(readiness.PLATFORMS))
        report = (output / "catalogue.md").read_text()
        self.assertIn("0/1", report)
        self.assertIn("| ASIN | Shorts | TikTok | Reels |", report)


class StoryboardReadinessTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        workspace = Path(temp.name)
        self.root = workspace / "essais"
        self.root.mkdir()
        self.enterContext(patch.object(storyboard_render, "ROOT", workspace))
        self.enterContext(patch.object(storyboard_render, "EXPERIMENTS", self.root))
        self.enterContext(patch.object(readiness, "REFERENCE_HASHES", self.root / "refused-hashes.json"))
        self.brief = self.root / "brief.json"
        self.output = self.root / "output"
        journal = patch.object(render_journal, "JOURNAL", self.root / "journal.jsonl")
        journal.start()
        self.addCleanup(journal.stop)
        url = "https://media-demo.org/synthetic-test-fixture/"
        self.document = dict(
            version=1, video_id="synthetic-test", product=dict(
                asin=ASIN, product_id=None, guide_url=url,
                utm=dict(utm_source="shorts", utm_medium="video",
                         utm_campaign="fixture", utm_content="demo"),
            ),
            voice=dict(voice_id="af_heart", engine="kokoro", model="fixture", version="fixture",
                       selection_reason="Synthetic fixture",
                       listening_validation=dict(status="pending_human", by=None, date=None,
                                                 render_sha256=None, evidence_ref=None)),
            disclosure=dict(text=storyboard_render.storyboard.DISCLOSURE,
                            narration=dict(segment_id="disclosure"), overlay_start=0,
                            spoken_start_max=3, repeat_on_cta=True),
            scenes=[],
        )
        self.guide_text = []
        for name, role, caption, seconds in [
            ("hook", "hook", "A practical example", 2),
            ("product", "product", "Synthetic display", 5),
            ("feature-a", "feature", "Simple setup", 4),
            ("feature-b", "feature", "Clear display", 3),
            ("tradeoff", "tradeoff", "No battery included", 3),
            ("cta", "cta", "Full guide in bio.", 4),
        ]:
            claims = [] if role in {"hook", "cta"} else [
                dict(text=caption, source_url=url, source_quote=caption)
            ]
            self.guide_text.extend(claim["source_quote"] for claim in claims)
            self.document["scenes"].append(dict(
                scene_id=name, role=role, approved_text=caption, media=None, claims=claims,
                duration=dict(target=seconds, min=seconds, max=seconds),
                subtitles=dict(style="none", max_lines=0, max_chars=0),
                narration=dict(segment_id=name),
            ))
        self.options = dict(execute=True, binary=FFMPEG, python=None, models=None, threads=2,
                            font=None, quality="preview", platform="shorts")
        environment = patch.dict(os.environ, {
            "VIDEOFORGE_MEDIA_LIBRARY": str(self.root / "empty"),
            "VIDEOFORGE_VOICE_HISTORY": str(self.root / "voices.jsonl"),
        })
        environment.start()
        self.addCleanup(environment.stop)

    def render(self):
        self.brief.write_text(json.dumps(self.document))
        return storyboard_render.render(self.brief, self.output, {"guide_text": "\n".join(self.guide_text)}, **self.options)

    def test_refusal_before_tts_ffmpeg_or_writes(self):
        for flag in ("0", "1"):
            if flag == "1":
                self.document["scenes"][0]["shots"] = [{"depicts": "graphic"}]
            with self.subTest(flag=flag), patch.dict(os.environ, {"VIDEOFORGE_MONTAGE_ENABLED": flag}), patch.object(
                storyboard_render, "narration"
            ) as narration, patch.object(storyboard_render.voice, "run") as ffmpeg:
                with self.assertRaisesRegex(ValueError, "^PRODUCT_MEDIA_NOT_READY: .*no_exact_product_media"):
                    self.render()
                narration.assert_not_called()
                ffmpeg.assert_not_called()
                self.assertFalse(self.output.exists())

    def test_legacy_execute_requires_explicit_demo(self):
        with patch.dict(os.environ, {"VIDEOFORGE_STORYBOARD_ENABLED": "0"}), patch.object(
            short.voice, "synthesize", side_effect=AssertionError("unexpected synthesis"),
        ):
            self.assertEqual(short.main([str(self.brief), str(self.output), "--execute"]), 2)
            with self.assertRaisesRegex(ValueError, "^PRODUCT_MEDIA_NOT_READY:"):
                short.render_short(self.brief, self.output, execute=True)
        self.assertFalse(self.output.exists())

    def test_cli_gates_before_resolving_runtime(self):
        self.brief.write_text(json.dumps(self.document))
        with patch.dict(os.environ, {"VIDEOFORGE_STORYBOARD_ENABLED": "1"}), patch.object(
            short, "executable", side_effect=AssertionError("runtime should not be resolved"),
        ):
            with self.assertRaisesRegex(ValueError, "^PRODUCT_MEDIA_NOT_READY:"):
                short.render_short(self.brief, self.output, execute=True,
                                   storyboard_context={"guide_text": "\n".join(self.guide_text)})
        self.assertFalse(self.output.exists())

    def synthetic_narration(self, document, timeline, work, *, frequency=440, **options):
        audio = work / "narration.wav"
        generate(f"sine=frequency={frequency}:duration=21", audio)
        records = [dict(segment_id=scene["narration"]["segment_id"], start=start / 30, end=end / 30)
                   for scene, (start, end) in zip(document["scenes"], timeline)]
        records.insert(1, dict(segment_id="disclosure", start=.5, end=3))
        report = dict(disclosure_first_word_seconds=.5, voice=dict(listening_state="pending_human"))
        return audio, records, [], timeline, report

    @unittest.skipUnless(FFMPEG and os.environ.get("VIDEOFORGE_LIMITED_RUN"), "limited local FFmpeg")
    def test_explicit_technical_demo_renders_private_blocked_manifest(self):
        self.document["purpose"] = "technical_demo"

        with patch.object(storyboard_render, "narration", side_effect=self.synthetic_narration):
            manifest = self.render()["manifest"]
            with self.assertRaisesRegex(ValueError, "^render_journal_mismatch$"):
                self.render()
            path = self.output / "storyboard/manifest.json"
            for field, value in (("commercial_status", "PASS"), ("publishable", True),
                                 ("published", True), ("purpose", "commercial"),
                                 ("product_media_ready", {})):
                with self.subTest(field=field):
                    path.write_text(json.dumps({**manifest, field: value}))
                    with self.assertRaisesRegex(ValueError, "^render_journal_mismatch$"):
                        self.render()
        self.assertEqual(manifest["purpose"], "technical_demo")
        self.assertEqual(manifest["product_media_ready"]["status"], "PRODUCT_MEDIA_NOT_READY")
        self.assertEqual(manifest["commercial_status"], "BLOCKED")
        self.assertEqual(manifest["voice"]["listening_state"], "pending_human")
        self.assertIs(manifest["published"], False)
        self.assertIs(manifest["publishable"], False)
        self.assertTrue((self.output / "storyboard/video.mp4").is_file())
        self.assertTrue((self.output / "storyboard/narration.wav").is_file())
        entry, = [json.loads(line) for line in render_journal.JOURNAL.read_bytes().splitlines()]
        self.assertEqual(entry["purpose"], "technical_demo")
        self.assertEqual(entry["commercial_status"], "BLOCKED")
        self.assertEqual(entry["product_media_ready"], manifest["product_media_ready"])

    def authorized_assets(self, specs):
        refusals = self.root / "refusals.json"
        refusals.write_text("[]")
        library = medialib.MediaLibrary(self.root / "library", refusals=refusals, ffmpeg=FFMPEG, threads=2)
        assets = []
        for index, (kind, pattern) in enumerate(specs):
            directory = self.root / f"asset-{index}"
            directory.mkdir()
            if kind == "photo":
                path = directory / "media.png"
                source, _, extra_filter = pattern.partition(",")
                generate(f"{source}=s=1080x1920" + (f",{extra_filter}" if extra_filter else ""),
                         path, "-frames:v", "1")
            else:
                path = directory / "media.mp4"
                generate(f"{pattern}=s=720x1280:r=30:d=4.2", path, "-pix_fmt", "yuv420p")
            proof = directory / "permission.txt"
            proof.write_text(f"Synthetic test evidence {index}")
            row = fixture(path, kind)
            row["scope"]["platforms"] = ["shorts", "tiktok"]
            row.update(depicts="exact_product", asin=ASIN, authorization=dict(
                type="owner_shot", by="Fixture author", date="2026-11-18",
                evidence_path=proof.name, evidence_sha256=medialib.digest(proof),
                recorded_by="Fixture recorder", reviewed_by_human=True,
                scope=["commercial_video"], platforms=["shorts", "tiktok"],
            ))
            path.with_name("rights.json").write_text(json.dumps(row))
            self.assertEqual(library.import_media(path)["admission"]["status"], "admissible")
            assets.append((kind, row["sha256"], proof))

        return library, assets

    @unittest.skipUnless(FFMPEG and os.environ.get("VIDEOFORGE_LIMITED_RUN"), "limited local FFmpeg")
    def test_v1_renders_authorized_exact_product_media(self):
        library, assets = self.authorized_assets(
            (("photo", "testsrc2"), ("clip", "testsrc2"), ("photo", "smptebars")),
        )
        product = self.document["product"]
        product["product_id"] = "synthetic-product"
        context = dict(guide_text="\n".join(self.guide_text), admitted_media=[], catalog=[
            dict(product_id=product["product_id"], asin=ASIN, variant="Synthetic fixture",
                 guide_url=product["guide_url"]),
        ])
        shown = {}
        for scene, (kind, digest, proof) in zip(self.document["scenes"][1:4], assets):
            path = proof.with_name("media.mp4" if kind == "clip" else "media.png")
            relative = str(path.relative_to(self.root))
            origin = dict(source_type="owner", license="Synthetic fixture", authorized_by="Fixture author",
                          scope_video=True, evidence="Synthetic test authorization")
            scene["media"] = dict(
                path=relative, sha256=digest, provenance=origin, kind=kind, depiction="product",
                crop=dict(mode="contain", safe_zone=dict(x=.05, y=.05, width=.9, height=.86)),
                motion=dict(type="clip", params=dict(start_seconds=0)) if kind == "clip"
                else dict(type="none", params={}),
            )
            shown[scene["scene_id"]] = digest
            context["admitted_media"].append(dict(
                path=relative, sha256=digest, **origin, license_verified=True,
                depicts="product", asin=ASIN, product_id=product["product_id"], variant_verified=True,
                lineage_verified=True, ancestor_sha256=[], evidence_path=str(proof.relative_to(self.root)),
                evidence_sha256=medialib.digest(proof), decoded_type=path.suffix[1:],
                video_scope=dict(commercial_video=True, transformations=True, platforms=["shorts"],
                                 territory="worldwide", valid_from="2026-11-18"),
            ))
        self.brief.write_text(json.dumps(self.document))
        with patch.dict(os.environ, {"VIDEOFORGE_MONTAGE_ENABLED": "0",
                                     "VIDEOFORGE_MEDIA_LIBRARY": str(library.root)}), patch.dict(
            visual.CANVAS, {"preview": (540, 960)},
        ), patch.object(medialib.MediaLibrary, "banned", return_value={}), patch.object(
            storyboard_render, "narration", side_effect=self.synthetic_narration,
        ):
            manifest = storyboard_render.render(self.brief, self.output, context, **self.options)["manifest"]
            self.assertEqual(manifest["product_media_ready"]["status"], readiness.READY)
            self.assertEqual(manifest["commercial_status"], "prototype_technique")
            self.assertEqual(manifest["voice"]["listening_state"], "pending_human")
            self.assertIs(manifest["publishable"], False)
            self.assertIs(manifest["published"], False)
            self.assertEqual({row["scene_id"]: row["sha256"] for row in manifest["media"]}, shown)
            self.assertEqual(medialib.digest(self.output / "storyboard/video.mp4"), manifest["video_sha256"])
            with self.assertRaisesRegex(ValueError, "^render_journal_mismatch$"):
                storyboard_render.render(self.brief, self.output, context, **self.options)

    def check_swarm_recovery(self, stage, original, video, rejected, repaired, reason):
        swarm = agents.init(self.root / ("recovery-" + stage + "-" + reason))
        brief = dict(
            post_id="1", asin=ASIN, product_name="Synthetic display",
            source_text="Synthetic test fixture",
            hook=dict(text="A practical example", voice="Example", clip="media/hook.mp4"),
            beats=[dict(text="Simple setup", voice="Setup", image="media/product.jpg")],
            cta=dict(text="Full guide in bio", voice="Guide"), disclosure="Affiliate link",
        )
        (swarm / "briefs/1.json").write_text(json.dumps(brief))
        work = swarm / "work/1"
        out = work / "out"
        out.mkdir(parents=True)
        (work / "brief.json").write_text(json.dumps(brief))
        manifest_path = out / "manifest.json"
        video_path = out / "video.mp4"
        manifest_path.write_bytes(rejected[0])
        video_path.write_bytes(rejected[1])
        charge = {
            "post_id": "1",
            "accumule": {
                "MATCH": {"asin": ASIN, "product_name": brief["product_name"]},
                "FORGE": {"brief": brief},
                "STUDIO": {"media_sha256": {}},
            },
        }
        if stage == "SOCIAL":
            charge["accumule"]["QUALITY_GATE"] = {
                "manifest_sha256": render_journal.fingerprint(original),
                "video_sha256": render_journal.fingerprint(video),
            }
        with closing(Bus(swarm / "missions.db")) as bus:
            mission_id = bus.dispatch("1", stage, charge)
            with patch.object(agents, "render") as renderer:
                self.assertEqual(agents.run_once(swarm), 1)
                row = bus.get(mission_id)
                self.assertEqual(row["statut"], "BLOQUE")
                self.assertEqual(row["erreur"], "rendu_a_corriger: " + reason)
                self.assertEqual(row["tentatives"], 0)
                self.assertEqual(list((swarm / "outbox").iterdir()), [])
                if stage == "VIDEOFORGE":
                    self.assertEqual(agents.run_once(swarm), 0)
                manifest_path.write_bytes(repaired[0])
                video_path.write_bytes(repaired[1])
                self.assertEqual(agents.run_once(swarm), len(agents.CIRCUIT) - agents.CIRCUIT.index(stage))
                renderer.assert_not_called()
            self.assertEqual(bus.get(mission_id)["statut"], "TERMINE")
            self.assertEqual((swarm / "outbox/1.mp4").read_bytes(), repaired[1])
            for platform in ("youtube", "tiktok"):
                item = json.loads((swarm / f"outbox/1_{platform}.json").read_bytes())
                self.assertEqual(item["status"], "pending_manual_approval")
                self.assertIs(item["published"], False)
                self.assertEqual(item["created_from_manifest_sha256"],
                                 render_journal.fingerprint(repaired[0]))

    @unittest.skipUnless(FFMPEG and os.environ.get("VIDEOFORGE_LIMITED_RUN"), "limited local FFmpeg")
    def test_v2_commercial_renders_only_ready_exact_media(self):
        choice, _, _ = write_selection(self.root)
        selection = voice_selection.load_owner_selection(choice)
        self.enterContext(patch.object(voice_selection, "load_owner_selection", return_value=selection))
        library, assets = self.authorized_assets((
            ("photo", "testsrc2"), ("clip", "testsrc2"),
            ("photo", "smptebars,drawgrid=w=64:h=72:t=8:c=white"),
            ("photo", "testsrc"), ("photo", "smptehdbars"),
            ("photo", "testsrc2,hue=h=90,drawgrid=w=77:h=79:t=8:c=white"),
        ))

        for index, scene in enumerate(self.document["scenes"]):
            kind, sha, _ = assets[index]
            spec = shot(f"fixture-{index}", kind, weight=1,
                        motion="pan_left" if kind == "photo" else "none")
            spec.update(depicts="exact_product", asin=ASIN, media_sha256=sha, badge=None,
                        focus=dict(x=.5, y=.5, w=.24, h=.3),
                        audio_segment=scene["narration"]["segment_id"])
            scene["shots"] = [spec]

        with patch.dict(os.environ, {"VIDEOFORGE_MONTAGE_ENABLED": "1",
                                     "VIDEOFORGE_MEDIA_LIBRARY": str(library.root)}), patch.dict(
            visual.CANVAS, {"preview": (1080, 1920)},
        ), patch.object(medialib.MediaLibrary, "banned", return_value={}), patch.object(
            storyboard_render, "narration", side_effect=self.synthetic_narration,
        ) as narration:
            commercial_output = self.output
            self.options["post_id"] = "1"
            manifest = self.render()["manifest"]
            self.assertEqual((manifest["width"], manifest["height"]), (1080, 1920))
            self.assertEqual(manifest["purpose"], "commercial")
            self.assertEqual(manifest["product_media_ready"]["status"], "PRODUCT_MEDIA_READY")
            self.assertEqual(manifest["commercial_status"], "PASS", manifest["montage"]["commercial"])
            self.assertLessEqual(manifest["montage"]["commercial"]["metrics"]["max_share_same_media"], .25)
            self.assertIs(manifest["publishable"], False)
            self.assertEqual(manifest["voice"]["listening_state"], "pending_human")
            ready = set(manifest["product_media_ready"]["media"])
            self.assertEqual(ready, {sha for _, sha, _ in assets})
            shown = {plan["shot_id"]: plan["media_sha256"] for plan in manifest["montage"]["shots"]
                     if plan["depicts"] == "exact_product"}
            self.assertEqual(shown, {scene["shots"][0]["shot_id"]: scene["shots"][0]["media_sha256"]
                                     for scene in self.document["scenes"]})
            self.assertEqual(shown, {row["shot_id"]: row["sha256"] for row in manifest["media"]})
            verify_commercial_manifest(manifest)
            false_pass = json.loads(json.dumps(manifest))
            false_pass["montage"]["qa"]["repetition"]["max_share_same_media"] = .40
            with self.assertRaisesRegex(Rejection, "^statut_commercial_interdit$"):
                verify_commercial_manifest(false_pass)
            self.assertTrue(self.render()["cached"])
            path = self.output / "storyboard/manifest.json"
            original = path.read_bytes()
            video_path = path.with_name("video.mp4")
            video = video_path.read_bytes()
            swarm = agents.init(self.root / "swarm")
            flat = swarm / "work/1/out"
            flat.mkdir(parents=True)
            brief = dict(asin=ASIN, hook=dict(text="A practical example"),
                         beats=[dict(text="Simple setup")], cta=dict(text="Full guide in bio"),
                         disclosure="Affiliate link")
            (flat / "manifest.json").write_bytes(original)
            (flat / "video.mp4").write_bytes(video)

            # Reuse the reproduction from liaison.log: a valid, unrelated black MP4
            # and a copied PASS manifest updated to claim its hash and duration.
            generate("color=black:s=1080x1920:r=30:d=22", flat / "video.mp4",
                     "-y", "-pix_fmt", "yuv420p")
            black = (flat / "video.mp4").read_bytes()
            forged = json.dumps(dict(manifest, duration_seconds=22,
                                     video_sha256=render_journal.fingerprint(black))).encode()

            for replacement, mp4 in ((forged, black), (original + b" ", video)):
                (flat / "manifest.json").write_bytes(replacement)
                (flat / "video.mp4").write_bytes(mp4)
                path.write_bytes(replacement)
                video_path.write_bytes(mp4)
                with self.assertRaisesRegex(Rejection, "^render_journal_mismatch$"):
                    write_outbox(swarm, "1", brief)
                self.assertEqual(list((swarm / "outbox").iterdir()), [])
                with self.assertRaisesRegex(ValueError, "^render_journal_mismatch$"):
                    self.render()

            path.write_bytes(original)
            video_path.write_bytes(video)
            (flat / "manifest.json").write_bytes(original)
            (flat / "video.mp4").write_bytes(video)
            self.assertEqual(render_journal.JOURNAL.stat().st_mode & 0o777, 0o600)
            entry, = [json.loads(line) for line in render_journal.JOURNAL.read_bytes().splitlines()]
            self.assertEqual(entry["video_sha256"], render_journal.fingerprint(video))
            self.assertEqual(entry["manifest_sha256"], render_journal.fingerprint(original))
            self.assertEqual(set(entry["media_sha256"]), ready)
            for measurements in ((manifest["measurements"]["video_frames"] - 1, 21),
                                 (manifest["measurements"]["video_frames"], 20.9)):
                with patch.object(render_journal, "decoded_video", return_value=measurements):
                    with self.assertRaisesRegex(Rejection, "^render_journal_mismatch$"):
                        write_outbox(swarm, "1", brief)
                    self.assertEqual(list((swarm / "outbox").iterdir()), [])
            gate = agents.quality_gate({"post_id": "1"}, {"racine": swarm})
            result = write_outbox(swarm, "1", brief, manifest_sha256=gate["manifest_sha256"])
            self.assertIs(result["published"], False)
            for platform in ("youtube", "tiktok"):
                item = json.loads((swarm / f"outbox/1_{platform}.json").read_bytes())
                self.assertEqual(item["status"], "pending_manual_approval")
                self.assertIs(item["published"], False)
            malformed = json.loads(path.read_text())
            malformed["montage"]["shots"][0]["media_sha256"] = assets[2][1]
            path.write_text(json.dumps(malformed))
            with self.assertRaisesRegex(ValueError, "^render_journal_mismatch$"):
                self.render()
            path.write_bytes(original)

            fresh_output = self.root / "replacement"

            def replacement_narration(*args, **kwargs):
                return self.synthetic_narration(*args, frequency=550, **kwargs)

            with patch.object(self, "output", fresh_output), patch.object(
                storyboard_render, "narration", side_effect=replacement_narration,
            ):
                self.render()
            fresh = tuple((fresh_output / "storyboard" / name).read_bytes()
                          for name in ("manifest.json", "video.mp4"))
            self.assertNotEqual(fresh[0], original)
            self.assertNotEqual(fresh[1], video)
            for stage, rejected, repaired, reason in (
                ("VIDEOFORGE", (original, black), (original, video), render_journal.MISMATCH),
                ("QUALITY_GATE", (original, black), fresh, render_journal.MISMATCH),
                ("SOCIAL", (original, black), fresh, render_journal.MISMATCH),
                ("SOCIAL", fresh, fresh, "manifeste_modifie"),
            ):
                with self.subTest(stage=stage, reason=reason):
                    self.check_swarm_recovery(stage, original, video, rejected, repaired, reason)

            self.document["purpose"] = "technical_demo"
            self.output = self.root / "demo"
            with patch.dict(visual.CANVAS, {"preview": (270, 480)}):
                demo = self.render()["manifest"]
                with self.assertRaisesRegex(ValueError, "^render_journal_mismatch$"):
                    self.render()
            self.assertEqual(demo["commercial_status"], "BLOCKED")
            nested = demo["montage"]["commercial"]
            self.assertEqual(nested["status"], "BLOCKED")
            nested["status"] = "PASS"
            (self.output / "storyboard/manifest.json").write_text(json.dumps(demo))
            with patch.dict(visual.CANVAS, {"preview": (270, 480)}):
                with self.assertRaisesRegex(ValueError, "^render_journal_mismatch$"):
                    self.render()

            del self.document["purpose"]
            self.output = commercial_output
            narration.reset_mock()
            with patch.dict(self.options, {"platform": None}):
                with self.assertRaisesRegex(ValueError, "^PRODUCT_MEDIA_NOT_READY: .*platform_not_covered"):
                    self.render()
            spec = self.document["scenes"][0]["shots"][0]
            with patch.dict(spec, {"weight": float("inf")}):
                with self.assertRaisesRegex(ValueError, "^PRODUCT_MEDIA_NOT_READY: .*planned_weights_invalid"):
                    self.render()
            assets[0][2].unlink()
            gate_after_revocation = readiness.product_media_ready(library, ASIN, platform="shorts")
            self.assertEqual(gate_after_revocation["status"], readiness.READY)
            with self.assertRaisesRegex(Rejection, "^product_media_ready_non_revalide$"):
                verify_commercial_manifest(manifest)
            forged_gate = {**manifest, "product_media_ready": gate_after_revocation}
            with self.assertRaisesRegex(Rejection, "^product_media_ready_non_revalide$"):
                verify_commercial_manifest(forged_gate)
            with self.assertRaisesRegex(ValueError, "^PRODUCT_MEDIA_NOT_READY: .*exact_product_unauthorized"):
                self.render()
            self.output = self.root / "refused"
            with self.assertRaisesRegex(ValueError, "^PRODUCT_MEDIA_NOT_READY:"):
                self.render()
            narration.assert_not_called()
            self.assertFalse(self.output.exists())
