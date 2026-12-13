"""Porte de qualité des pilotes : un manifeste conforme, un échec par contrôle, une mesure lavfi."""

from __future__ import annotations

import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.vf_pilot_gate import (
    DEFAULT_FFMPEG,
    DEFAULT_REGISTRY,
    evaluate,
    main,
    measure_video,
)


DISCLOSURE = "Disclosure: This demo contains partner links."
SHA_MEDIA = "11" * 32
SHA_VIDEO = "22" * 32
GUIDE = (
    "https://media-demo.org/acme-precision-timer-pro/"
    "?utm_source=shorts&utm_medium=video&utm_campaign=vf2026_pilot&utm_content=pilote-1"
)
ASS = """[Script Info]
ScriptType: v4.00+
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:00.50,Default,,0,0,0,,Alpha
Dialogue: 0,0:00:00.50,0:00:01.00,Default,,0,0,0,,Grillers
"""
GOOD = {
    "width": 1080,
    "height": 1920,
    "fps": 30.0,
    "duration_seconds": 22.0,
    "freeze_starts": [],
    "freeze_count": 0,
    "error": None,
    "filter": "freezedetect=n=-60dB:d=0.5",
}


def title(role, text, size=72):
    return {
        "role": role,
        "text": text,
        "font_px": size,
        "ink_box": [120, 400, 900, 700],
        "slot": [80, 360, 980, 760],
        "slot_margin": [40, 40, 80, 60],
        "safe_margin": [40, 40, 40, 40],
        "scene_id": "product-01" if role != "cta" else "cta-01",
    }


def conforming():
    return {
        "published": False,
        "publishable": False,
        "prototype_technique": True,
        "validation": {
            "publishable": False,
            "holds": ["listening_pending", "media_withheld", "identity_unresolved"],
        },
        "video_sha256": SHA_VIDEO,
        "width": 1080,
        "height": 1920,
        "duration_seconds": 22.0,
        "measurements": {"fps": 30.0, "width": 1080, "height": 1920, "duration_seconds": 22.0},
        "frame0_disclosure": True,
        "safe_area": [65, 173, 939, 1593],
        "guide_destination": GUIDE,
        "product": {
            "guide_url": "https://media-demo.org/acme-precision-timer-pro/",
            "utm": {
                "utm_source": "shorts",
                "utm_medium": "video",
                "utm_campaign": "vf2026_pilot",
                "utm_content": "pilote-1",
            },
        },
        "disclosure": {"repeat_on_cta": True, "overlay_start": 0, "spoken_start_max": 3},
        "text_layout": [
            title("product", "Acme Precision Timer Pro Digital."),
            {
                "role": "disclosure",
                "text": DISCLOSURE,
                "font_px": 40,
                "scene_id": "hook-01",
                "enabled": "lt(n,90)",
                "safe_margin": [10, 10, 10, 10],
                "slot_margin": [10, 10, 10, 10],
            },
            {
                "role": "disclosure",
                "text": DISCLOSURE,
                "font_px": 40,
                "scene_id": "cta-01",
                "enabled": None,
                "safe_margin": [10, 10, 10, 10],
                "slot_margin": [10, 10, 10, 10],
            },
            {
                "role": "subtitle",
                "text": "Alpha",
                "font_px": 52,
                "scene_id": "hook-01",
                "enabled": "gte(n,0)*lt(n,15)",
                "safe_margin": [10, 10, 10, 10],
                "slot_margin": [10, 10, 10, 10],
            },
        ],
        "subtitle_words": [
            {"word": "Alpha", "start": 0.0, "end": 0.5},
            {"word": "Grillers", "start": 0.5, "end": 1.0},
        ],
        "scenes": [
            {
                "scene_id": "hook-01",
                "role": "hook",
                "start_frame": 0,
                "end_frame": 90,
                "intentional_static": False,
                "freeze_starts": [],
            },
            {
                "scene_id": "cta-01",
                "role": "cta",
                "start_frame": 540,
                "end_frame": 660,
                "intentional_static": True,
                "freeze_starts": [0.0],
            },
        ],
        "narration": [
            {
                "segment_id": "n-hook",
                "effective_voice": "af_heart",
                "voice": "af_heart",
                "text": "Wondering if the meat is cooked through?",
            },
            {
                "segment_id": "n-disclosure",
                "effective_voice": "af_heart",
                "voice": "af_heart",
                "text": DISCLOSURE,
                "start": 1.2,
            },
            {
                "segment_id": "n-cta",
                "effective_voice": "af_heart",
                "voice": "af_heart",
                "text": "Read the full guide.",
            },
        ],
        "audio": {
            "coverage": 0.95,
            "disclosure_first_word_seconds": 1.2,
            "voice": {
                "effective_voice": "af_heart",
                "voice_id": "af_heart",
                "listening_validation": {
                    "status": "pending_human",
                    "by": None,
                    "date": None,
                    "render_sha256": None,
                    "evidence_ref": None,
                },
            },
        },
        "media": [
            {
                "scene_id": "hook-01",
                "depiction": "ambience",
                "kind": "illustration",
                "label": "Illustration",
                "generated_local": True,
                "rendered_scene_sha256": SHA_MEDIA,
                "provenance": {
                    "source_type": "generated_local",
                    "scope_video": False,
                    "evidence": "Plat local. Pas une photo du produit.",
                },
            }
        ],
    }


def status(report, check_id):
    found = [item for item in report["checks"] if item["id"] == check_id]
    if len(found) != 1:
        raise AssertionError(check_id)
    return found[0]


def run(manifest=None, measured=None, ass=ASS, **kwargs):
    document = conforming() if manifest is None else manifest
    probe = copy.deepcopy(GOOD) if measured is None else measured
    kwargs.setdefault("journal", [])
    return evaluate(None, document, ass=ass, measured=probe, **kwargs)


class GateTests(unittest.TestCase):
    def test_module_does_not_import_twpipe_or_ffprobe(self):
        source = Path("tools/vf_pilot_gate.py").read_text(encoding="utf-8")
        self.assertNotIn("twpipe", source)
        self.assertNotIn("ffprobe", source)
        self.assertIn("FIELD_PATHS", source)

    def test_conforming_manifest_passes_without_simulating_approval(self):
        report = run()
        self.assertEqual(report["exit_code"], 0, report["checks"])
        self.assertTrue(report["ok"])
        self.assertFalse(report["human_approval_simulated"])
        self.assertFalse(report["automatic_qa_grants_approval"])
        self.assertEqual([item["status"] for item in report["checks"]], ["PASS"] * 13)
        self.assertEqual([item["id"] for item in report["checks"]], [
            "resolution", "frame_rate", "duration", "titles", "subtitles", "voice",
            "freeze", "disclosure", "cta", "media", "published", "commercial", "listening",
        ])
        self.assertNotIn("listening_state", report)
        self.assertEqual(report["field_sources"]["alignment_coverage"], "audio.coverage")
        self.assertEqual(report["field_sources"]["guide_destination"], "guide_destination")

    def test_measurement_unknown_without_a_video(self):
        report = evaluate(None, conforming(), ass=ASS, measured=None, journal=[])
        for check_id in ("resolution", "frame_rate", "duration", "freeze"):
            self.assertEqual(status(report, check_id)["status"], "UNKNOWN", check_id)
        for item in report["checks"]:
            if item["id"] not in {"resolution", "frame_rate", "duration", "freeze"}:
                self.assertEqual(item["status"], "PASS", item)
        self.assertEqual(report["exit_code"], 2)
        self.assertFalse(report["human_approval_simulated"])

    def test_resolution_fail(self):
        manifest = conforming()
        manifest["width"] = 540
        manifest["height"] = 960
        report = run(manifest, {**GOOD, "width": 540, "height": 960})
        self.assertEqual(status(report, "resolution")["evidence"]["reason"], "resolution_mismatch")
        self.assertEqual(report["exit_code"], 1)
        self._others_pass(report, "resolution")

    def test_frame_rate_fail(self):
        manifest = conforming()
        manifest["measurements"]["fps"] = 25
        report = run(manifest, {**GOOD, "fps": 25})
        self.assertEqual(status(report, "frame_rate")["evidence"]["reason"], "frame_rate_mismatch")
        self.assertEqual(report["exit_code"], 1)
        self._others_pass(report, "frame_rate")

    def test_duration_fail_and_bounds(self):
        manifest = conforming()
        manifest["duration_seconds"] = 19.44
        manifest["measurements"]["duration_seconds"] = 19.44
        report = run(manifest, {**GOOD, "duration_seconds": 19.44})
        self.assertEqual(status(report, "duration")["evidence"]["reason"], "duration_out_of_range")
        self.assertEqual(report["exit_code"], 1)
        self._others_pass(report, "duration")
        for edge in (20.0, 24.0):
            manifest = conforming()
            manifest["duration_seconds"] = edge
            manifest["measurements"]["duration_seconds"] = edge
            held = run(manifest, {**GOOD, "duration_seconds": edge})
            self.assertEqual(status(held, "duration")["status"], "PASS", edge)
        manifest = conforming()
        manifest["duration_seconds"] = 24.2
        manifest["measurements"]["duration_seconds"] = 24.2
        over = run(manifest, {**GOOD, "duration_seconds": 24.2})
        self.assertEqual(status(over, "duration")["status"], "FAIL")

    def test_titles_fail_when_too_small(self):
        manifest = conforming()
        manifest["text_layout"][0]["font_px"] = 10
        report = run(manifest)
        self.assertEqual(status(report, "titles")["evidence"]["reason"], "title_font_below_threshold")
        self.assertEqual(report["exit_code"], 1)
        self._others_pass(report, "titles")

    def test_titles_fail_outside_safe_zone(self):
        manifest = conforming()
        manifest["text_layout"][0]["safe_margin"] = [8, -4, 8, 8]
        report = run(manifest)
        self.assertEqual(status(report, "titles")["evidence"]["reason"], "title_outside_safe_zone")

    def test_titles_unknown_without_metrics(self):
        manifest = conforming()
        del manifest["text_layout"]
        report = run(manifest)
        self.assertEqual(status(report, "titles")["status"], "UNKNOWN")
        self.assertEqual(report["exit_code"], 2)
        self._others_pass(report, "titles")

    def test_subtitles_fail_when_coverage_is_low(self):
        manifest = conforming()
        manifest["audio"]["coverage"] = 0.5
        report = run(manifest)
        found = status(report, "subtitles")
        self.assertEqual(found["status"], "FAIL")
        self.assertEqual(found["evidence"]["reason"], "subtitle_coverage_low")
        self.assertEqual(report["exit_code"], 1)
        self._others_pass(report, "subtitles")

    def test_subtitles_fail_when_ass_offset_exceeds_bound(self):
        late = ASS.replace("0:00:00.00", "0:00:01.00").replace("0:00:00.50", "0:00:01.50")
        report = run(ass=late)
        found = status(report, "subtitles")
        self.assertEqual(found["status"], "FAIL")
        self.assertEqual(found["evidence"]["reason"], "subtitle_offset")
        self.assertGreater(found["evidence"]["offset_max_s"], 0.12)

    def test_subtitles_absent(self):
        manifest = conforming()
        manifest["text_layout"] = [item for item in manifest["text_layout"] if item["role"] != "subtitle"]
        del manifest["subtitle_words"]
        report = run(manifest, ass=None)
        self.assertEqual(status(report, "subtitles")["evidence"]["reason"], "subtitles_absent")

    def test_voice_fail_when_disclosure_uses_another_voice(self):
        manifest = conforming()
        manifest["narration"][1]["effective_voice"] = "af_bella"
        manifest["narration"][1]["voice"] = "af_bella"
        report = run(manifest)
        found = status(report, "voice")
        self.assertEqual(found["status"], "FAIL")
        self.assertEqual(found["evidence"]["reason"], "voice_mismatch")
        self.assertEqual(report["exit_code"], 1)
        self._others_pass(report, "voice")

    def test_freeze_fail_when_not_declared(self):
        report = run(measured={**GOOD, "freeze_starts": [1.0], "freeze_count": 1})
        found = status(report, "freeze")
        self.assertEqual(found["status"], "FAIL")
        self.assertEqual(found["evidence"]["reason"], "involuntary_freeze")
        self.assertEqual(found["evidence"]["involuntary"], [1.0])
        self.assertEqual(report["exit_code"], 1)
        self._others_pass(report, "freeze")

    def test_freeze_ignores_declared_static_card(self):
        report = run(measured={**GOOD, "freeze_starts": [18.1], "freeze_count": 1})
        self.assertEqual(status(report, "freeze")["status"], "PASS")

    def test_disclosure_fail_when_flag_is_false(self):
        manifest = conforming()
        manifest["frame0_disclosure"] = False
        report = run(manifest)
        found = status(report, "disclosure")
        self.assertEqual(found["status"], "FAIL")
        self.assertEqual(found["evidence"]["reason"], "disclosure_not_on_frame0")
        self.assertEqual(report["exit_code"], 1)
        self._others_pass(report, "disclosure")

    def test_disclosure_fail_when_spoken_start_is_late(self):
        manifest = conforming()
        manifest["audio"]["disclosure_first_word_seconds"] = 3.4
        report = run(manifest)
        self.assertEqual(status(report, "disclosure")["evidence"]["reason"], "disclosure_spoken_late")

    def test_disclosure_passes_at_three_seconds(self):
        manifest = conforming()
        manifest["audio"]["disclosure_first_word_seconds"] = 3.0
        report = run(manifest)
        self.assertEqual(status(report, "disclosure")["status"], "PASS")

    def test_cta_fail_on_go_path(self):
        manifest = conforming()
        manifest["guide_destination"] = (
            "https://media-demo.org/go/B00DEMO001"
            "?utm_source=shorts&utm_medium=video&utm_campaign=vf2026_pilot&utm_content=pilote-1"
        )
        report = run(manifest)
        self.assertEqual(status(report, "cta")["evidence"]["reason"], "cta_forbidden_go")
        self.assertEqual(report["exit_code"], 1)
        self._others_pass(report, "cta")

    def test_cta_fail_on_amazon(self):
        manifest = conforming()
        manifest["guide_destination"] = (
            "https://www.amazon.com/dp/B00DEMO001"
            "?utm_source=shorts&utm_medium=video&utm_campaign=vf2026_pilot&utm_content=pilote-1"
        )
        report = run(manifest)
        self.assertEqual(status(report, "cta")["evidence"]["reason"], "cta_forbidden_amazon")

    def test_media_fail_on_registry_hash(self):
        registry = json.loads(DEFAULT_REGISTRY.read_text(encoding="utf-8"))
        banned = registry[0]["sha256"]
        manifest = conforming()
        manifest["media"].append({
            "scene_id": "feature-01",
            "depiction": "ambience",
            "kind": "photo",
            "sha256": banned,
            "provenance": {"source_type": "owner", "scope_video": False, "evidence": "fixture"},
        })
        report = run(manifest, registry=None)
        found = status(report, "media")
        self.assertEqual(found["status"], "FAIL")
        self.assertEqual(found["evidence"]["reason"], "media_registry")
        self.assertGreater(found["evidence"]["registry_size"], 100)
        self.assertEqual(report["exit_code"], 1)
        self._others_pass(report, "media")

    def test_media_fail_when_illustration_is_the_product(self):
        manifest = conforming()
        manifest["media"].append({
            "scene_id": "product-01",
            "depiction": "product",
            "kind": "illustration",
            "label": "Illustration",
            "rendered_scene_sha256": "33" * 32,
            "provenance": {"source_type": "generated_local", "scope_video": False, "evidence": "dessin"},
        })
        report = run(manifest)
        self.assertEqual(status(report, "media")["evidence"]["reason"], "media_illustration_as_product")

    def test_published_fail(self):
        manifest = conforming()
        manifest["published"] = True
        report = run(manifest)
        self.assertEqual(status(report, "published")["evidence"]["reason"], "published_not_false")
        self.assertEqual(report["exit_code"], 1)
        self._others_pass(report, "published")

    def test_commercial_fail_without_authorized_product_media(self):
        manifest = conforming()
        manifest["prototype_technique"] = False
        manifest["publishable"] = True
        manifest["validation"]["publishable"] = True
        manifest["validation"]["holds"] = []
        report = run(manifest)
        self.assertEqual(status(report, "commercial")["evidence"]["reason"], "commercial_not_prototype")
        self.assertFalse(status(report, "commercial")["evidence"]["authorized_product"])
        self.assertEqual(report["exit_code"], 1)
        self._others_pass(report, "commercial")

    def test_listening_fail_without_imported_human_decision(self):
        manifest = conforming()
        manifest["audio"]["voice"]["listening_validation"]["status"] = "validated_by_ear"
        report = run(manifest, journal=[])
        found = status(report, "listening")
        self.assertEqual(found["status"], "FAIL")
        self.assertEqual(found["evidence"]["reason"], "listening_state_without_human")
        self.assertEqual(found["evidence"]["imported"], [])
        self.assertFalse(report["human_approval_simulated"])
        self.assertFalse(report["automatic_qa_grants_approval"])
        self.assertEqual(report["exit_code"], 1)
        self._others_pass(report, "listening")

    def test_imported_listening_decision_is_not_simulated(self):
        manifest = conforming()
        manifest["audio"]["voice"]["listening_validation"]["status"] = "validated_by_ear"
        journal = [{
            "event": "short_listening",
            "listening_state": "validated_by_ear",
            "approved_by": "Josué",
            "decision_statement": "J'ai écouté ce MP4 et je valide cette vidéo.",
            "date": "2026-11-18",
            "video_sha256": SHA_VIDEO,
        }]
        report = run(manifest, journal=journal)
        found = status(report, "listening")
        self.assertEqual(found["status"], "PASS")
        self.assertEqual(found["evidence"]["imported"][0]["approved_by"], "Josué")
        self.assertFalse(report["human_approval_simulated"])
        self.assertEqual(report["exit_code"], 0)
        self.assertNotIn("listening_state", report)

    def test_wav_qualification_does_not_approve_the_video(self):
        manifest = conforming()
        manifest["audio"]["voice"]["listening_validation"]["status"] = "validated_by_ear"
        journal = [{
            "event": "candidate_listening",
            "candidate_status": "qualified",
            "approved_by": "Josué",
            "decision_statement": "J'ai écouté ce WAV et je qualifie cette candidate.",
            "date": "2026-11-18",
            "wav_sha256": SHA_VIDEO,
            "video_sha256": SHA_VIDEO,
            "listening_state": "validated_by_ear",
        }]
        report = run(manifest, journal=journal)
        self.assertEqual(status(report, "listening")["status"], "FAIL")

    def _others_pass(self, report, check_id):
        for item in report["checks"]:
            if item["id"] != check_id:
                self.assertEqual(item["status"], "PASS", item)


def render_lavfi(ffmpeg, dest, source, seconds):
    completed = subprocess.run(
        [
            ffmpeg, "-hide_banner", "-nostdin", "-y",
            "-threads", "2",
            "-f", "lavfi", "-i", source,
            "-t", str(seconds),
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-an", str(dest),
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=90,
    )
    return completed


class LavfiMeasurementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.moving = root / "moving.mp4"
        cls.still = root / "still.mp4"
        cls.ffmpeg = DEFAULT_FFMPEG
        moving = render_lavfi(cls.ffmpeg, cls.moving, "testsrc=size=1080x1920:rate=30", 1)
        still = render_lavfi(cls.ffmpeg, cls.still, "color=c=black:s=1080x1920:r=30", 2)
        cls.render_errors = (moving.stderr[-500:], still.stderr[-500:])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_lavfi_measures_geometry_and_excludes_declared_freeze(self):
        self.assertTrue(self.moving.is_file(), self.render_errors[0])
        self.assertTrue(self.still.is_file(), self.render_errors[1])
        moving = measure_video(self.ffmpeg, self.moving)
        self.assertIsNone(moving["error"], moving.get("stderr_tail"))
        self.assertEqual(moving["width"], 1080)
        self.assertEqual(moving["height"], 1920)
        self.assertAlmostEqual(moving["fps"], 30.0, delta=0.01)
        self.assertGreater(moving["duration_seconds"], 0.5)
        self.assertLess(moving["duration_seconds"], 2.0)
        self.assertEqual(moving["freeze_starts"], [])
        still = measure_video(self.ffmpeg, self.still)
        self.assertIsNone(still["error"], still.get("stderr_tail"))
        self.assertTrue(still["freeze_starts"], still)
        manifest = conforming()
        manifest["scenes"] = [{
            "scene_id": "card",
            "role": "cta",
            "start_frame": 0,
            "end_frame": 120,
            "intentional_static": True,
            "freeze_starts": still["freeze_starts"],
        }]
        report = evaluate(
            self.still, manifest, ass=ASS, measured=still, journal=[],
        )
        self.assertEqual(status(report, "freeze")["status"], "PASS", status(report, "freeze"))
        self.assertEqual(status(report, "resolution")["status"], "PASS")
        self.assertEqual(status(report, "duration")["status"], "FAIL")
        out = Path(self.tmp.name) / "out"
        code = main([
            str(self.moving),
            "--manifest", str(self._write_manifest()),
            "--ass", str(self._write_ass()),
            "--out", str(out),
            "--listening", str(self._empty_journal()),
            "--ffmpeg", self.ffmpeg,
        ])
        self.assertEqual(code, 1)
        written = json.loads((out / "gate.json").read_text(encoding="utf-8"))
        self.assertEqual(status(written, "resolution")["status"], "PASS")
        self.assertEqual(status(written, "frame_rate")["status"], "PASS")
        self.assertEqual(written["measurement"]["width"], 1080)
        self.assertIn("Porte de qualité", (out / "gate.md").read_text(encoding="utf-8"))
        self.assertFalse(written["human_approval_simulated"])
        self.assertFalse(written["automatic_qa_grants_approval"])

    def _write_manifest(self):
        path = Path(self.tmp.name) / "manifest.json"
        path.write_text(json.dumps(conforming()), encoding="utf-8")
        return path

    def _write_ass(self):
        path = Path(self.tmp.name) / "subtitles.ass"
        path.write_text(ASS, encoding="utf-8")
        return path

    def _empty_journal(self):
        path = Path(self.tmp.name) / "voice.jsonl"
        path.write_text("", encoding="utf-8")
        return path


if __name__ == "__main__":
    unittest.main()
