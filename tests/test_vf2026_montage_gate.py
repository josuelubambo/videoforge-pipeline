"""Porte commerciale du montage multi-plans. Manifestes construits à la main."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from tests.test_vf2026_gate import ASS, GOOD, conforming
from tools.vf_pilot_gate import MONTAGE_FAMILIES, evaluate, load_library
from twpipe.videoforge.commercial import (
    MAX_CUT_OFFSET_S,
    MAX_DRESSING_ONLY_SHARE,
    MAX_FOCUS_OVERLAP,
    MAX_SHARE_SAME_MEDIA,
    MAX_SHOTS,
    MAX_STATIC_SHOT_S,
    MAX_USES_SAME_MEDIA,
    MIN_EXACT_PRODUCT_SHARE,
    MIN_EXACT_PRODUCT_SHOTS,
    MIN_SHOT_DURATION_S,
    MIN_SHOTS,
    commercial_status,
)


ASIN = "B00DEMO001"
TOTAL = 22.0
BASE_IDS = [
    "resolution", "frame_rate", "duration", "titles", "subtitles", "voice",
    "freeze", "disclosure", "cta", "media", "published", "commercial", "listening",
]
ROLES = {
    5: ["exact"] * 4 + ["ambiance"],
    6: ["exact"] * 4 + ["ambiance"] * 2,
    8: ["exact"] * 4 + ["ambiance"] * 3 + ["graphic"],
    14: ["exact"] * 7 + ["ambiance"] * 6 + ["graphic"],
    15: ["exact"] * 7 + ["ambiance"] * 7 + ["graphic"],
}


def digest(number):
    return f"{number:064x}"


def make_shot(index, role, start, duration):
    end = round(start + duration, 3)
    if role == "exact":
        kind = "clip" if index % 2 == 0 else "photo"
        depicts = "exact_product"
        media = digest(index + 1)
        badge = None
        asin = ASIN
        motion = "push_in"
        source_in = 0.0
        source_out = duration
    elif role == "ambiance":
        kind = "photo"
        depicts = "ambiance"
        media = digest(index + 1)
        badge = "Ambiance" if index % 2 == 0 else "Illustration"
        asin = None
        motion = "pan_left"
        source_in = None
        source_out = None
    else:
        kind = "graphic"
        depicts = "graphic"
        media = None
        badge = None
        asin = None
        motion = "push_in"
        source_in = None
        source_out = None
    scene = ("hook-01", "product-01", "feature-01", "tradeoff-01", "cta-01")[index % 5]
    return {
        "shot_id": scene + "-" + str(index),
        "scene_id": scene,
        "media_sha256": media,
        "kind": kind,
        "depicts": depicts,
        "asin": asin,
        "start": start,
        "end": end,
        "duration": duration,
        "source_in": source_in,
        "source_out": source_out,
        "motion": motion,
        "transition": {"type": "cut", "duration": 0.0},
        "focus": {"x": 0.5, "y": 0.45, "w": 0.6, "h": 0.5},
        "audio_segment": "n-" + scene,
        "cut_snap": {"target": start, "word_gap": start, "offset": 0.0},
        "rights": {
            "status": "admissible",
            "code": None,
            "provider": "owner",
            "license": "owner",
            "rights_path": "essais/medias/entrant/owner/rights.json",
        },
        "badge": badge,
    }


def counts_of(shots):
    seen = []
    for shot in shots:
        media = shot.get("media_sha256")
        if shot.get("kind") in ("photo", "clip") and isinstance(media, str) and media not in seen:
            seen.append(media)
    return {
        "shots": len(shots),
        "clips": sum(1 for shot in shots if shot.get("kind") == "clip"),
        "photos": sum(1 for shot in shots if shot.get("kind") == "photo"),
        "graphics": sum(1 for shot in shots if shot.get("kind") == "graphic"),
        "distinct_media": len(seen),
    }


def qa_of(shots):
    motion = []
    cuts = []
    for index, shot in enumerate(shots):
        motion.append({
            "shot_id": shot["shot_id"],
            "mean_frame_diff": 0.2,
            "static": False,
        })
        if index:
            cuts.append({
                "time": shot["start"],
                "offset_to_word_gap": 0.05,
                "mid_word": False,
            })
    clips = sum(
        1 for shot in shots
        if shot.get("kind") == "clip" and shot.get("depicts") == "exact_product"
    )
    return {
        "motion": motion,
        "repetition": {"max_uses_same_media": 1, "max_share_same_media": 0.0},
        "dressing_only_share": 0.0,
        "exact_product_share": 1.0,
        "exact_product_shots": 99,
        "exact_product_clips": clips,
        "text_over_focus": [],
        "cuts": cuts,
        "truncation": {"title": False, "cta": False},
        "unauthorized_media": [],
    }


def library_of(shots):
    entries = []
    seen = set()
    for shot in shots:
        media = shot.get("media_sha256")
        if shot.get("kind") not in ("photo", "clip") or not isinstance(media, str):
            continue
        if media in seen:
            continue
        seen.add(media)
        entries.append({
            "kind": shot["kind"],
            "depicts": shot["depicts"],
            "asin": ASIN if shot["depicts"] == "exact_product" else None,
            "sha256": media,
            "status": "admissible",
        })
    return entries


def build(count):
    roles = ROLES[count]
    slot = round(TOTAL / count, 3)
    shots = []
    start = 0.0
    for index, role in enumerate(roles):
        shot = make_shot(index, role, round(start, 3), slot)
        shots.append(shot)
        start = shot["end"]
    manifest = {
        "publishable": False,
        "product": {"asin": ASIN},
        "montage": {
            "shots": shots,
            "counts": counts_of(shots),
            "qa": qa_of(shots),
        },
    }
    return manifest, library_of(shots)


def pair():
    return build(8)


def fresh(manifest, library):
    return copy.deepcopy(manifest), copy.deepcopy(library)


def exact_entry(status="admissible", asin=ASIN):
    return {
        "kind": "photo",
        "depicts": "exact_product",
        "asin": asin,
        "sha256": digest(1),
        "status": status,
    }


def graphics_manifest():
    manifest, _library = pair()
    for shot in manifest["montage"]["shots"]:
        shot["kind"] = "graphic"
        shot["depicts"] = "graphic"
        shot["media_sha256"] = None
        shot["badge"] = None
        shot["asin"] = None
        shot["source_in"] = None
        shot["source_out"] = None
    shots = manifest["montage"]["shots"]
    manifest["montage"]["counts"] = counts_of(shots)
    manifest["montage"]["qa"] = qa_of(shots)
    return manifest


def judge(manifest, library):
    return commercial_status(manifest, library, ASIN)


def line(report, check_id):
    found = [item for item in report["checks"] if item["id"] == check_id]
    if len(found) != 1:
        raise AssertionError(check_id)
    return found[0]


def gate(manifest, library):
    document = conforming()
    document["montage"] = copy.deepcopy(manifest["montage"])
    return evaluate(
        None,
        document,
        ass=ASS,
        measured=copy.deepcopy(GOOD),
        journal=[],
        library=library,
    )


class MontageCommercialTests(unittest.TestCase):
    def test_contract_thresholds(self):
        self.assertEqual(MIN_EXACT_PRODUCT_SHARE, 0.40)
        self.assertEqual(MIN_EXACT_PRODUCT_SHOTS, 3)
        self.assertEqual(MAX_DRESSING_ONLY_SHARE, 0.15)
        self.assertEqual(MAX_USES_SAME_MEDIA, 2)
        self.assertEqual(MAX_SHARE_SAME_MEDIA, 0.25)
        self.assertEqual(MAX_STATIC_SHOT_S, 1.2)
        self.assertEqual(MAX_FOCUS_OVERLAP, 0.10)
        self.assertEqual(MAX_CUT_OFFSET_S, 0.25)
        self.assertEqual(MIN_SHOTS, 6)
        self.assertEqual(MAX_SHOTS, 14)
        self.assertEqual(MIN_SHOT_DURATION_S, 0.8)

    def test_blocked_without_product_media(self):
        result = judge(graphics_manifest(), [])
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["code"], "COMMERCIAL_MEDIA_BLOCKED")
        self.assertEqual(result["reasons"][0], "COMMERCIAL_MEDIA_BLOCKED")
        self.assertIs(result["publishable"], False)

    def test_blocked_when_admission_refused(self):
        result = judge(graphics_manifest(), [exact_entry(status="refused")])
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["code"], "COMMERCIAL_MEDIA_BLOCKED")

    def test_blocked_when_asin_differs(self):
        result = judge(graphics_manifest(), [exact_entry(asin="B000000000")])
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["code"], "COMMERCIAL_MEDIA_BLOCKED")

    def test_blocked_when_only_ambiance_is_admissible(self):
        library = [{
            "kind": "photo",
            "depicts": "ambiance",
            "asin": None,
            "sha256": digest(9),
            "status": "admissible",
        }]
        result = judge(graphics_manifest(), library)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["code"], "COMMERCIAL_MEDIA_BLOCKED")

    def test_reject_dressing_share(self):
        manifest, library = pair()
        manifest["montage"]["qa"]["dressing_only_share"] = 0.2
        result = judge(manifest, library)
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["reasons"], ["dressing_only_share"])
        self.assertEqual(result["code"], "dressing_only_share")

    def test_reject_cards_only(self):
        result = judge(graphics_manifest(), [exact_entry()])
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["code"], "dressing_only_share")
        self.assertIn("dressing_only_share", result["reasons"])
        self.assertNotEqual(result["status"], "BLOCKED")

    def test_reject_exact_share(self):
        manifest, library = pair()
        manifest["montage"]["qa"]["exact_product_share"] = 0.30
        result = judge(manifest, library)
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["reasons"], ["exact_product_share"])

    def test_reject_exact_shots(self):
        manifest, library = pair()
        manifest["montage"]["qa"]["exact_product_shots"] = 2
        result = judge(manifest, library)
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["reasons"], ["exact_product_shots"])

    def test_reject_authentic_absent(self):
        manifest, library = pair()
        for index, shot in enumerate(manifest["montage"]["shots"]):
            shot["kind"] = "photo"
            shot["depicts"] = "ambiance"
            shot["asin"] = None
            shot["badge"] = "Ambiance" if index % 2 == 0 else "Illustration"
            shot["media_sha256"] = digest(100 + index)
            shot["source_in"] = None
            shot["source_out"] = None
        shots = manifest["montage"]["shots"]
        manifest["montage"]["counts"] = counts_of(shots)
        manifest["montage"]["qa"] = qa_of(shots)
        library = library_of(shots)
        library.append(exact_entry())
        result = judge(manifest, library)
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["code"], "authentic_media_absent")
        self.assertIn("authentic_media_absent", result["reasons"])
        self.assertNotIn("dressing_only_share", result["reasons"])

    def test_reject_repeat_uses(self):
        manifest, library = pair()
        manifest["montage"]["qa"]["repetition"]["max_uses_same_media"] = 3
        result = judge(manifest, library)
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["reasons"], ["max_uses_same_media"])

    def test_reject_repeat_share(self):
        manifest, library = pair()
        manifest["montage"]["qa"]["repetition"]["max_share_same_media"] = 0.40
        result = judge(manifest, library)
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["reasons"], ["max_share_same_media"])

    def test_reject_static_shot(self):
        manifest, library = pair()
        manifest["montage"]["qa"]["motion"][0]["static"] = True
        result = judge(manifest, library)
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["reasons"], ["static_shot"])

    def test_reject_text_over_focus(self):
        manifest, library = pair()
        manifest["montage"]["qa"]["text_over_focus"] = [{
            "shot_id": manifest["montage"]["shots"][0]["shot_id"],
            "overlap_ratio": 0.25,
        }]
        result = judge(manifest, library)
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["reasons"], ["text_over_focus"])

    def test_reject_mid_word(self):
        manifest, library = pair()
        manifest["montage"]["qa"]["cuts"][0]["mid_word"] = True
        manifest["montage"]["qa"]["cuts"][0]["offset_to_word_gap"] = 0.0
        result = judge(manifest, library)
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["reasons"], ["cut_mid_word"])

    def test_reject_cut_offset(self):
        manifest, library = pair()
        manifest["montage"]["qa"]["cuts"][0]["offset_to_word_gap"] = 0.40
        result = judge(manifest, library)
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["reasons"], ["cut_offset"])

    def test_reject_title_truncated(self):
        manifest, library = pair()
        manifest["montage"]["qa"]["truncation"]["title"] = True
        result = judge(manifest, library)
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["reasons"], ["title_truncated"])

    def test_reject_cta_truncated(self):
        manifest, library = pair()
        manifest["montage"]["qa"]["truncation"]["cta"] = True
        result = judge(manifest, library)
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["reasons"], ["cta_truncated"])

    def test_reject_too_few_shots(self):
        manifest, library = build(5)
        result = judge(manifest, library)
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["reasons"], ["shot_count"])

    def test_reject_too_many_shots(self):
        manifest, library = build(15)
        result = judge(manifest, library)
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["reasons"], ["shot_count"])

    def test_reject_shot_too_short(self):
        manifest, library = pair()
        shot = next(item for item in manifest["montage"]["shots"] if item["depicts"] == "ambiance")
        shot["duration"] = 0.5
        shot["end"] = round(shot["start"] + 0.5, 3)
        result = judge(manifest, library)
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["reasons"], ["shot_too_short"])

    def test_pass_complete(self):
        manifest, library = pair()
        manifest["publishable"] = True
        result = judge(manifest, library)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["code"], "ok")
        self.assertEqual(result["reasons"], [])
        self.assertIs(result["publishable"], False)
        self.assertGreaterEqual(result["metrics"]["admissible_exact_product"], 1)
        self.assertGreaterEqual(result["metrics"]["exact_product_share"], 0.40)
        self.assertGreaterEqual(result["metrics"]["exact_product_shots"], 3)

    def test_boundaries_hold(self):
        cases = (
            ("share", lambda qa: qa.__setitem__("exact_product_share", 0.40)),
            ("shots", lambda qa: qa.__setitem__("exact_product_shots", 3)),
            ("dressing", lambda qa: qa.__setitem__("dressing_only_share", 0.15)),
            ("uses", lambda qa: qa["repetition"].__setitem__("max_uses_same_media", 2)),
            ("same_share", lambda qa: qa["repetition"].__setitem__("max_share_same_media", 0.25)),
            ("overlap", self._overlap_limit),
            ("offset", self._offset_limit),
        )
        for name, apply in cases:
            manifest, library = pair()
            apply(manifest["montage"]["qa"])
            result = judge(manifest, library)
            self.assertEqual(result["status"], "PASS", name)
        for count in (6, 14):
            manifest, library = build(count)
            result = judge(manifest, library)
            self.assertEqual(result["status"], "PASS", count)
        manifest, library = pair()
        shot = next(item for item in manifest["montage"]["shots"] if item["depicts"] == "graphic")
        shot["duration"] = 0.8
        shot["end"] = round(shot["start"] + 0.8, 3)
        self.assertEqual(judge(manifest, library)["status"], "PASS")
        manifest, library = pair()
        shot = next(item for item in manifest["montage"]["shots"] if item["depicts"] == "graphic")
        shot["duration"] = 1.2
        shot["end"] = round(shot["start"] + 1.2, 3)
        for item in manifest["montage"]["qa"]["motion"]:
            if item["shot_id"] == shot["shot_id"]:
                item["static"] = True
        self.assertEqual(judge(manifest, library)["status"], "PASS")

    def _overlap_limit(self, qa):
        qa["text_over_focus"] = [{"shot_id": "product-01-0", "overlap_ratio": 0.10}]

    def _offset_limit(self, qa):
        qa["cuts"][0]["offset_to_word_gap"] = 0.25

    def test_unauthorized_before_blocked(self):
        manifest, _library = pair()
        result = judge(manifest, [])
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["code"], "unauthorized_media")
        self.assertEqual(result["reasons"], ["unauthorized_media"])
        self.assertNotIn("COMMERCIAL_MEDIA_BLOCKED", result["reasons"])
        self.assertIs(result["publishable"], False)

    def test_unauthorized_list_rejects_authorized_library(self):
        manifest, library = pair()
        manifest["montage"]["qa"]["unauthorized_media"] = [digest(1)]
        result = judge(manifest, library)
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["code"], "unauthorized_media")
        self.assertEqual(result["reasons"][0], "unauthorized_media")

    def test_ambiance_without_badge(self):
        manifest, library = pair()
        shot = next(item for item in manifest["montage"]["shots"] if item["depicts"] == "ambiance")
        shot["badge"] = None
        result = judge(manifest, library)
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["reasons"], ["ambiance_without_badge"])

    def test_missing_motion_field(self):
        manifest, library = pair()
        del manifest["montage"]["qa"]["motion"]
        result = judge(manifest, library)
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["reasons"], ["missing_motion"])

    def test_missing_montage_field(self):
        manifest, library = pair()
        del manifest["montage"]
        result = judge(manifest, library)
        self.assertEqual(result["status"], "REJECT")
        self.assertIn("missing_montage", result["reasons"])
        self.assertNotEqual(result["status"], "PASS")

    def test_missing_qa_field(self):
        manifest, library = pair()
        del manifest["montage"]["qa"]
        result = judge(manifest, library)
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["reasons"], ["missing_qa"])

    def test_publishable_always_false(self):
        passing, library = pair()
        passing["publishable"] = True
        blocked = graphics_manifest()
        rejected, rejected_library = pair()
        rejected["montage"]["qa"]["truncation"]["cta"] = True
        samples = (
            judge(passing, library),
            judge(blocked, []),
            judge(rejected, rejected_library),
        )
        self.assertEqual([item["status"] for item in samples], ["PASS", "BLOCKED", "REJECT"])
        for item in samples:
            self.assertIs(item["publishable"], False)

    def test_verification_block_counts_as_admission(self):
        manifest, library = pair()
        for entry in library:
            entry["verification"] = {"status": "admissible", "by": "grok", "reason": "fiche"}
            del entry["status"]
        result = judge(manifest, library)
        self.assertEqual(result["status"], "PASS", result["reasons"])

    def test_historical_gate_is_unknown(self):
        report = evaluate(
            None, conforming(), ass=ASS, measured=copy.deepcopy(GOOD), journal=[],
        )
        self.assertEqual([item["id"] for item in report["checks"]], BASE_IDS)
        self.assertEqual([item["status"] for item in report["checks"]], ["PASS"] * 13)
        self.assertEqual(report["exit_code"], 0)
        self.assertGreaterEqual(len(report["montage_checks"]), 9)
        for item in report["montage_checks"]:
            self.assertEqual(item["status"], "UNKNOWN", item["id"])
            self.assertEqual(item["evidence"]["reason"], "montage_absent")
        self.assertIn("commercial_status", [item["id"] for item in report["montage_checks"]])
        for check_id, _label, _codes in MONTAGE_FAMILIES:
            self.assertNotIn(check_id, [item["id"] for item in report["checks"]])

    def test_gate_pass_lines(self):
        manifest, library = pair()
        report = gate(manifest, library)
        self.assertEqual([item["id"] for item in report["checks"][:13]], BASE_IDS)
        for item in report["checks"][:13]:
            self.assertEqual(item["status"], "PASS", item["id"])
        for check_id, _label, _codes in MONTAGE_FAMILIES:
            self.assertEqual(line(report, check_id)["status"], "PASS", check_id)
        commercial = line(report, "commercial_status")
        self.assertEqual(commercial["status"], "PASS")
        self.assertEqual(commercial["evidence"]["result"]["status"], "PASS")
        self.assertIs(commercial["evidence"]["result"]["publishable"], False)
        self.assertEqual(report["exit_code"], 0)

    def test_gate_family_fail_keeps_original_checks(self):
        manifest, library = pair()
        manifest["montage"]["qa"]["text_over_focus"] = [{
            "shot_id": manifest["montage"]["shots"][0]["shot_id"],
            "overlap_ratio": 0.4,
        }]
        report = gate(manifest, library)
        self.assertEqual([item["id"] for item in report["checks"][:13]], BASE_IDS)
        for item in report["checks"][:13]:
            self.assertEqual(item["status"], "PASS", item["id"])
        self.assertEqual(line(report, "text_over_focus")["status"], "FAIL")
        self.assertEqual(line(report, "motion")["status"], "PASS")
        commercial = line(report, "commercial_status")
        self.assertEqual(commercial["status"], "FAIL")
        self.assertEqual(commercial["evidence"]["result"]["code"], "text_over_focus")
        self.assertEqual(report["exit_code"], 1)

    def test_library_file_absent_and_object(self):
        root = Path(tempfile.mkdtemp())
        missing = root / "registre.json"
        self.assertEqual(load_library(missing), [])
        present = root / "present.json"
        present.write_text(
            json.dumps({"entries": [exact_entry()]}),
            encoding="utf-8",
        )
        found = load_library(present)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["depicts"], "exact_product")
        document = conforming()
        document["montage"] = graphics_manifest()["montage"]
        report = evaluate(
            None,
            document,
            ass=ASS,
            measured=copy.deepcopy(GOOD),
            journal=[],
            library=missing,
        )
        result = line(report, "commercial_status")["evidence"]["result"]
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["code"], "COMMERCIAL_MEDIA_BLOCKED")

    def test_indexed_dict_passes_like_a_list(self):
        manifest, library = pair()
        indexed = {entry["sha256"]: entry for entry in library}
        self.assertEqual(judge(manifest, library)["status"], "PASS")
        self.assertEqual(judge(manifest, indexed)["status"], "PASS")
        self.assertNotIn("unauthorized_media", judge(manifest, indexed)["reasons"])

    def test_indexed_refused_media_is_unauthorized(self):
        manifest, library = pair()
        indexed = {entry["sha256"]: dict(entry) for entry in library}
        first = next(iter(indexed))
        indexed[first] = dict(indexed[first], status="refused")
        result = judge(manifest, indexed)
        self.assertEqual(result["status"], "REJECT")
        self.assertEqual(result["code"], "unauthorized_media")

    def test_fingerprint_file_roundtrip(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        path = Path(temporary.name) / "registre.json"
        entry = exact_entry()
        path.write_text(json.dumps({entry["sha256"]: entry}), encoding="utf-8")
        found = load_library(path)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["sha256"], entry["sha256"])
        self.assertEqual(load_library({"count": 1, "note": "loose"}), [])

    def test_native_fingerprint_registry_is_not_unauthorized(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        path = Path(temporary.name) / "registre.json"
        entries = {
            digest(index): dict(
                sha256=digest(index),
                kind="clip" if index % 2 else "photo",
                depicts="ambiance",
                verification={"status": "admissible" if index <= 7 else "refused"},
            )
            for index in range(1, 11)
        }
        path.write_text(json.dumps(entries), encoding="utf-8")
        rows = load_library(path)
        self.assertGreaterEqual(len(rows), 10)
        self.assertTrue(all(
            isinstance(item, dict) and len(item.get("sha256", "")) == 64 for item in rows
        ))
        ambiance = [
            item for item in rows
            if item.get("depicts") == "ambiance"
            and isinstance(item.get("verification"), dict)
            and item["verification"].get("status") == "admissible"
        ]
        self.assertGreaterEqual(len(ambiance), 6)
        manifest, _library = pair()
        shots = manifest["montage"]["shots"]
        for shot, entry in zip(shots, ambiance):
            shot["kind"] = entry["kind"]
            shot["depicts"] = "ambiance"
            shot["asin"] = None
            shot["badge"] = "Ambiance"
            shot["media_sha256"] = entry["sha256"]
            if entry["kind"] == "clip":
                shot["source_in"] = 0.0
                shot["source_out"] = 2.0
            else:
                shot["source_in"] = None
                shot["source_out"] = None
        manifest["montage"]["counts"] = counts_of(shots)
        manifest["montage"]["qa"] = qa_of(shots)
        indexed = {item["sha256"]: item for item in rows}
        native = judge(manifest, indexed)
        listed = judge(manifest, list(indexed.values()))
        self.assertEqual(native["status"], "BLOCKED", native["reasons"])
        self.assertEqual(native["code"], "COMMERCIAL_MEDIA_BLOCKED")
        self.assertNotIn("unauthorized_media", native["reasons"])
        self.assertEqual(listed["code"], native["code"])
        report = gate(manifest, path)
        result = line(report, "commercial_status")["evidence"]["result"]
        self.assertEqual(result["code"], "COMMERCIAL_MEDIA_BLOCKED")
        self.assertNotIn("unauthorized_media", result["reasons"])

    def test_sources_have_no_named_key_argument(self):
        paths = (
            "twpipe/videoforge/commercial.py",
            "tools/vf_pilot_gate.py",
            "tests/test_vf2026_montage_gate.py",
            "schemas/GROK-LOGIQUE-SCENES.md",
        )
        for path in paths:
            source = Path(path).read_text(encoding="utf-8")
            self.assertNotIn("ke" + "y=", source, path)


if __name__ == "__main__":
    unittest.main()
