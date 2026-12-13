"""Commercial storyboard checks for VIDEOFORGE 2026 increment 1.

Structural checks on the three pilots and the lexicon run without the engine.
Commercial accept or refuse calls twpipe.videoforge.storyboard.validate_storyboard.
If Codex has not added that entry point, those tests fail on purpose.
They do not treat a missing validator as a pass.
"""

from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "vf2026"
PILOTS = ROOT / "tests/fixtures/pilots"
LEXICON = ROOT / "tests" / "fixtures" / "lexicon" / "lexique-marques.json"

GUIDE_FILES = {
    "https://media-demo.org/acme-precision-timer-pro/": "acme-timer.txt",
    "https://media-demo.org/nexa-compact-desk-lamp-pro/": "nexa-lamp.txt",
    "https://media-demo.org/the-5-best-workspace-tools-of-2026/": "workspace-tools-2026.txt",
}
PILOT_FILES = (
    "pilote-1-simple.json",
    "pilote-2-multiscenes.json",
    "pilote-3-comparatif.json",
)
FROZEN_CTA = {
    "Read the full guide. Link in bio.",
    "Full guide in bio.",
    "See the full review. Link in bio.",
}
DISCLOSURE = "Disclosure: This demo contains partner links."
AIMED_VOICES = ("af_heart", "af_bella", "af_sarah")
ENTRY = "twpipe.videoforge.storyboard.validate_storyboard"


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def apply_op(root, op):
    cursor = root
    parts = op["path"].split(".")
    for part in parts[:-1]:
        cursor = cursor[int(part)] if part.isdigit() else cursor[part]
    last = parts[-1]
    if last.isdigit():
        index = int(last)
        if op["op"] == "delete":
            cursor.pop(index)
        else:
            cursor[index] = copy.deepcopy(op["value"])
        return
    if op["op"] == "delete":
        del cursor[last]
    else:
        cursor[last] = copy.deepcopy(op["value"])


def resolve_case(path):
    spec = load_json(path)
    if "document" in spec:
        document = spec["document"]
        context = spec["context"]
    else:
        base = load_json(path.parent / spec["base"])
        document = base["document"]
        context = base["context"]
        for op in spec["mutate"]:
            apply_op({"document": document, "context": context}, op)
    context = copy.deepcopy(context)
    guide_file = context.get("guide_text_file")
    if guide_file:
        context["guide_text"] = (FIXTURES / guide_file).read_text(encoding="utf-8")
    return spec, document, context


def require_validator(test):
    try:
        from twpipe.videoforge import storyboard as module
    except ImportError as exc:
        test.fail(
            "Refus de succes: twpipe.videoforge.storyboard est introuvable. "
            f"Codex doit exposer {ENTRY}. "
            "Ce test ne fournit pas de validateur de remplacement. "
            f"ImportError: {exc}"
        )
    validate = getattr(module, "validate_storyboard", None)
    if not callable(validate):
        test.fail(
            "Refus de succes: twpipe.videoforge.storyboard.validate_storyboard "
            "est absent. Le module existe sans le point d'entree du contrat. "
            "Codex doit l'implementer. Ce test ne le simule pas."
        )
    return validate


def assert_result(test, spec, result):
    if not isinstance(result, dict):
        test.fail(
            f"{spec['id']}: validate_storyboard doit retourner un dict "
            "decision, codes, publishable, holds. Recu: "
            f"{type(result).__name__}"
        )
    for key in ("decision", "codes", "publishable", "holds"):
        if key not in result:
            test.fail(f"{spec['id']}: cle manquante dans le resultat: {key}")
    test.assertEqual(result["decision"], spec["decision"], spec["id"])
    test.assertEqual(result["codes"], spec["codes"], spec["id"])
    test.assertIsInstance(result["publishable"], bool)
    test.assertIsInstance(result["holds"], list)
    if spec["decision"] == "accept":
        test.assertEqual(result["publishable"], spec["publishable"], spec["id"])
        test.assertEqual(result["holds"], spec["holds"], spec["id"])
        test.assertEqual(result["codes"], [], spec["id"])


class PilotFileTests(unittest.TestCase):
    """File shape only. This class does not call the commercial validator."""

    def test_pilots_match_contract_shape_and_fetched_quotes(self):
        voices = []
        for name in PILOT_FILES:
            with self.subTest(pilot=name):
                document = load_json(PILOTS / name)
                self._assert_pilot(document)
                voices.append(document["voice"]["voice_id"])
        self.assertEqual(tuple(voices), AIMED_VOICES)

    def test_fixture_cases_resolve(self):
        paths = sorted(FIXTURES.glob("valid-*.json")) + sorted(FIXTURES.glob("refuse-*.json"))
        self.assertGreaterEqual(len(list(FIXTURES.glob("refuse-*.json"))), 20)
        seen = set()
        for path in paths:
            with self.subTest(fixture=path.name):
                spec, document, context = resolve_case(path)
                self.assertIn(spec["decision"], ("accept", "refuse"))
                self.assertIsInstance(spec["codes"], list)
                self.assertIn("guide_text", context)
                self.assertIn("version", document)
                self.assertNotIn(spec["id"], seen)
                seen.add(spec["id"])
                if spec["decision"] == "refuse":
                    self.assertEqual(len(spec["codes"]), 1)

    def test_lexicon_entries_require_human_approval(self):
        lexicon = load_json(LEXICON)
        spellings = [entry["spelling"] for entry in lexicon["entries"]]
        for required in (
            "Partner Link",
            "Acme Precision",
            "VeroCore",
            "CoreLine",
            "KOVA",
            "VeloPack",
            "LumenStand",
            "KovaDesk",
            "VeloxLab",
            "Nexa",
            "Qubo",
        ):
            self.assertIn(required, spellings)
        for entry in lexicon["entries"]:
            self.assertIsNone(entry["approved_by"])
            if entry["spelling"] == "Partner Link":
                self.assertEqual(entry["status"], "pending_human")
                self.assertTrue(entry["phonemes"])
                continue
            self.assertEqual(entry["status"], "unqualified", entry["spelling"])
            self.assertEqual(entry["phonemes"], "")
            self.assertTrue(entry["respelling_en"])
            self.assertTrue(entry["ipa_proposed"])
            self.assertTrue(entry["espeak_proposed"])

    def _assert_pilot(self, document):
        self.assertEqual(document["version"], 1)
        product = document["product"]
        guide_url = product["guide_url"]
        self.assertIn(guide_url, GUIDE_FILES)
        self.assertNotIn("/go/", guide_url)
        self.assertNotIn("amazon.", guide_url)
        self.assertNotIn("utm_", guide_url)
        self.assertIsNone(product["product_id"])
        utm = product["utm"]
        self.assertEqual(utm["utm_source"], "shorts")
        self.assertEqual(utm["utm_medium"], "video")
        self.assertEqual(utm["utm_campaign"], "vf2026_pilot")
        self.assertTrue(utm["utm_content"].startswith("pilote-"))
        voice = document["voice"]
        self.assertIn(voice["voice_id"], AIMED_VOICES)
        self.assertIn("Rotation decides", voice["selection_reason"])
        self.assertIn("not publishable", voice["selection_reason"])
        listening = voice["listening_validation"]
        self.assertEqual(listening["status"], "pending_human")
        self.assertIsNone(listening["by"])
        self.assertIsNone(listening["date"])
        self.assertIsNone(listening["render_sha256"])
        self.assertIsNone(listening["evidence_ref"])
        disclosure = document["disclosure"]
        self.assertEqual(disclosure["text"], DISCLOSURE)
        self.assertEqual(disclosure["overlay_start"], 0)
        self.assertEqual(disclosure["spoken_start_max"], 3)
        self.assertIs(disclosure["repeat_on_cta"], True)
        roles = [scene["role"] for scene in document["scenes"]]
        self.assertEqual(roles[0], "hook")
        self.assertEqual(roles[1], "product")
        self.assertEqual(roles[-1], "cta")
        self.assertEqual(roles.count("feature"), 3)
        self.assertEqual(roles.count("tradeoff"), 1)
        self.assertIsNone(document["scenes"][1]["media"])
        self.assertIsNone(document["scenes"][-1]["media"])
        self.assertIn(document["scenes"][-1]["approved_text"], FROZEN_CTA)
        self.assertEqual(document["scenes"][-1]["subtitles"]["style"], "none")
        total = 0
        segment_ids = []
        guide = (FIXTURES / "guides" / GUIDE_FILES[guide_url]).read_text(encoding="utf-8")
        for scene in document["scenes"]:
            duration = scene["duration"]
            self.assertLessEqual(duration["min"], duration["target"])
            self.assertLessEqual(duration["target"], duration["max"])
            total += duration["target"]
            segment_ids.append(scene["narration"]["segment_id"])
            text = scene["approved_text"]
            self.assertNotIn("$", text)
            lowered = text.casefold()
            self.assertNotIn("i tried", lowered)
            self.assertNotIn("i tested", lowered)
            self.assertNotRegex(lowered, r"\bstars?\b")
            if scene["role"] == "cta":
                self.assertEqual(scene["claims"], [])
            elif scene["role"] in ("product", "feature", "tradeoff"):
                self.assertGreaterEqual(len(scene["claims"]), 1)
            if scene["role"] != "cta" and scene["role"] != "product":
                media = scene["media"]
                self.assertEqual(media["depiction"], "ambience")
                self.assertEqual(media["provenance"]["source_type"], "generated_local")
                self.assertIs(media["provenance"]["scope_video"], False)
                self.assertIsNone(media["path"])
            for claim in scene["claims"]:
                self.assertEqual(claim["source_url"], guide_url)
                self.assertIn(claim["source_quote"], guide)
        segment_ids.append(disclosure["narration"]["segment_id"])
        self.assertEqual(len(segment_ids), len(set(segment_ids)))
        self.assertGreaterEqual(total, 20)
        self.assertLessEqual(total, 24)
        hook = document["scenes"][0]["duration"]
        self.assertLessEqual(hook["target"], 3)
        self.assertLessEqual(hook["max"], 3)


class CommercialValidationTests(unittest.TestCase):
    """Calls the Codex entry point. Missing entry point is a failed test."""

    def test_fixtures_accept_or_refuse_with_contract_codes(self):
        validate = require_validator(self)
        paths = sorted(FIXTURES.glob("valid-*.json")) + sorted(FIXTURES.glob("refuse-*.json"))
        self.assertGreaterEqual(len(paths), 20)
        for path in paths:
            with self.subTest(fixture=path.name):
                spec, document, context = resolve_case(path)
                result = validate(document, context)
                assert_result(self, spec, result)

    def test_pilots_are_drafts_not_publishable(self):
        validate = require_validator(self)
        for name in PILOT_FILES:
            with self.subTest(pilot=name):
                document = load_json(PILOTS / name)
                guide_url = document["product"]["guide_url"]
                context = {
                    "guide_text": (FIXTURES / "guides" / GUIDE_FILES[guide_url]).read_text(encoding="utf-8"),
                    "registry": [],
                    "admitted_media": [],
                    "catalog": [],
                    "segment_voices": None,
                    "frame0_disclosure": None,
                }
                result = validate(document, context)
                self.assertEqual(
                    result["decision"],
                    "accept",
                    name,
                )
                self.assertEqual(result["codes"], [], name)
                self.assertIs(result["publishable"], False)
                self.assertEqual(
                    result["holds"],
                    ["identity_unresolved", "listening_pending", "media_withheld"],
                    name,
                )


if __name__ == "__main__":
    unittest.main()
