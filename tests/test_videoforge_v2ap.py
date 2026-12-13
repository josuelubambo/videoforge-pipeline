"""V2a-p lexical and local-resolution checks; no ASR engine required."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from twpipe.videoforge import short, subs


def observations(text):
    return [
        {"word": word, "start": index * .4, "end": (index + 1) * .4}
        for index, word in enumerate(text.split())
    ]


def approval(expected="scents", heard="sense"):
    return {
        "expected": expected, "heard": heard,
        "approved_by": "Pilot listener", "note": "Listened to the rendered voice.",
    }


def brief_for_validation():
    return {
        "post_id": "pilot",
        "asin": "B012345678",
        "product_name": "Kitchen Helper",
        "source_text": "Kitchen Helper keeps scents away and makes food preparation easy.",
        "disclosure": "Disclosure: This demo contains partner links.",
        "hook": {"text": "Keep scents away", "clip": "hook.mp4"},
        "beats": [
            {"text": "Kitchen Helper makes food preparation easy", "image": "one.jpg"},
            {"text": "Keep scents away with Kitchen Helper", "image": "two.jpg"},
        ],
        "cta": {"text": "Discover Kitchen Helper"},
    }


class CompoundTests(unittest.TestCase):
    def test_both_directions(self):
        for expected, heard in [
            ("use pre cut food", "use precut food"),
            ("use precut food", "use pre cut food"),
            ("use counter top friendly tools", "use countertopfriendly tools"),
            ("use countertopfriendly tools", "use counter top friendly tools"),
        ]:
            with self.subTest(expected=expected):
                words, coverage = subs.align(expected, observations(heard))
                self.assertEqual(coverage, 1)
                self.assertEqual([item["word"] for item in words], expected.split())

    def test_proportional_timing(self):
        words, _ = subs.align("pre cut", [
            {"word": "precut", "start": 1, "end": 3},
        ])
        self.assertEqual(words[0]["start"], 1)
        self.assertEqual(words[0]["end"], 2)
        self.assertEqual(words[1]["start"], 2)
        self.assertEqual(words[1]["end"], 3)
        words, _ = subs.align("a bc", [
            {"word": "abc", "start": 0, "end": 3},
        ])
        self.assertEqual(words[0]["end"], 1)
        self.assertEqual(words[1]["start"], 1)

    def test_protected_compounds(self):
        for expected, heard in [
            ("one hundred", "onehundred"),
            ("five kg", "fivekg"),
            ("12 pack", "12pack"),
        ]:
            for left, right in ((expected, heard), (heard, expected)):
                with self.subTest(expected=left, heard=right):
                    words, coverage = subs.align(left, observations(right))
                    self.assertEqual(coverage, 1)
                    self.assertEqual([item["word"] for item in words], left.split())
        for expected, heard in [
            ("no thing", "nothing"),
            ("one hundred", "one thousand"),
            ("12 pack", "2 pack"),
        ]:
            for left, right in ((expected, heard), (heard, expected)):
                with self.subTest(expected=left, heard=right):
                    with self.assertRaises(ValueError):
                        subs.align(left, observations(right))

    def test_four_parts_refused(self):
        with self.assertRaises(ValueError):
            subs.align("alpha beta gamma delta", observations("alphabetagammadelta"))

    def test_punctuation_preserved(self):
        words, _ = subs.align("Try pre-cut food!", observations("Try precut food"))
        self.assertEqual([item["word"] for item in words], ["Try", "pre-cut", "food!"])

    def test_unrelated_mismatch_remains_visible(self):
        with self.assertRaisesRegex(ValueError, "scents->sense"):
            subs.align("pre cut scents", observations("precut sense"))


class DiagnosticTests(unittest.TestCase):
    def test_replacements(self):
        with self.assertRaises(ValueError) as raised:
            subs.align("scents why flies", observations("sense wifly"))
        self.assertIn("scents why flies->sense wifly", str(raised.exception))

    def test_missing(self):
        with self.assertRaisesRegex(ValueError, "alignment_missing_words: beta->"):
            subs.align("alpha beta gamma", observations("alpha gamma"))

    def test_bounded(self):
        detail = subs.alignment_diagnostic(
            ["alpha"] * 100, ["beta"] * 100, set(), set(),
        )
        self.assertLessEqual(len(detail), 120)
        expected = []
        actual = []
        for index in range(10):
            expected.extend([f"a{index}", f"same{index}"])
            actual.extend([f"b{index}", f"same{index}"])
        detail = subs.alignment_diagnostic(expected, actual, set(), set())
        self.assertLessEqual(len(detail.split("; ")), 5)


class ListeningTests(unittest.TestCase):
    def test_exact_approval_used(self):
        text = "Keep scents away with these simple tools for your kitchen today"
        heard = text.replace("scents", "sense")
        used = []
        words, coverage = subs.align(
            text, observations(heard),
            listening_approvals=[approval()], approvals_used=used,
        )
        self.assertEqual(coverage, 1)
        self.assertEqual(words[1]["word"], "scents")
        self.assertEqual(used, [approval()])

    def test_no_automatic_approval(self):
        text = "Keep scents away with these simple tools for your kitchen today"
        for approvals in ([], [approval("scents", "cents")]):
            with self.assertRaises(ValueError):
                subs.align(
                    text, observations(text.replace("scents", "sense")),
                    listening_approvals=approvals,
                )

    def test_boundary_approval(self):
        text = "scents stay away with these simple tools for your kitchen today"
        words, _ = subs.align(
            text, observations(text.replace("scents", "sense")),
            listening_approvals=[approval()],
        )
        self.assertEqual(words[0]["word"], "scents")

    def test_shared_budget(self):
        text = "Use scents with Blender for all your daily kitchen tasks"
        heard = "Use sense with Blendar for all your daily kitchen tasks"
        with self.assertRaisesRegex(ValueError, "substitution limit"):
            subs.align(
                text, observations(heard),
                allowed_substitutions={"blender"},
                listening_approvals=[approval()],
            )

    def test_short_text_budget(self):
        with self.assertRaisesRegex(ValueError, "substitution limit"):
            subs.align(
                "Keep scents away", observations("Keep sense away"),
                listening_approvals=[approval()],
            )

    def test_unused_approval_not_recorded(self):
        used = []
        subs.align(
            "Keep scents away", observations("Keep scents away"),
            listening_approvals=[approval()], approvals_used=used,
        )
        self.assertEqual(used, [])

    def test_validation(self):
        brief = brief_for_validation()
        brief["listening_approvals"] = [approval()]
        self.assertEqual(subs.validate_listening_approvals(brief), [approval()])
        with patch.object(short.compose, "text_assets", return_value={}):
            short.validate_brief(brief)

    def test_invalid_approvals(self):
        invalid = [
            None, {}, [approval()] * 3,
            [{**approval(), "approved_by": " "}],
            [{**approval(), "note": 5}],
            [{**approval(), "note": "x" * 1001}],
            [approval("absent", "other")],
            [approval("scents away", "sense")],
            [approval("scents", "scents")],
            [approval(), approval()],
        ]
        for value in invalid:
            with self.subTest(value=value):
                brief = brief_for_validation()
                brief["listening_approvals"] = value
                with self.assertRaises(ValueError):
                    subs.validate_listening_approvals(brief)

    def test_protected_approvals_rejected_by_validate_brief(self):
        for word in ("not", "one", "12", "kg", "price", "off", "dollars"):
            for expected, heard in ((word, "sense"), ("scents", word)):
                with self.subTest(expected=expected, heard=heard):
                    brief = brief_for_validation()
                    brief["hook"]["text"] += " " + word
                    brief["listening_approvals"] = [approval(expected, heard)]
                    with patch.object(short.compose, "text_assets", return_value={}):
                        with self.assertRaisesRegex(ValueError, "Protected"):
                            short.validate_brief(brief)


class ModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[1] / "tools" / "vf_align.py"
        spec = spec_from_file_location("vf_align_v2ap_test", path)
        cls.helper = module_from_spec(spec)
        spec.loader.exec_module(cls.helper)

    def install(self, root, relative):
        directory = Path(root) / "whisper" / relative
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "model.bin").touch()
        return directory

    def test_small_snapshot_preferred(self):
        with TemporaryDirectory() as root:
            self.install(root, "")
            expected = self.install(
                root, "models--Systran--faster-whisper-small.en/snapshots/revision",
            )
            self.assertEqual(
                self.helper.resolve_model(root, "small.en"), (expected, "small.en"),
            )

    def test_small_legacy_and_base_fallback(self):
        with TemporaryDirectory() as root:
            expected = self.install(root, "base.en")
            self.assertEqual(
                self.helper.resolve_model(root, "small.en"), (expected, "base.en"),
            )
            small = self.install(root, "small.en")
            self.assertEqual(
                self.helper.resolve_model(root, "small.en"), (small, "small.en"),
            )

    def test_root_only_for_base(self):
        with TemporaryDirectory() as root:
            self.install(root, "")
            for model in ("small.en", "base.en", "medium.en"):
                with self.subTest(model=model):
                    with self.assertRaisesRegex(
                        RuntimeError, "downloads are disabled",
                    ):
                        self.helper.resolve_model(root, model)
            expected = self.install(root, "base.en")
            for model in ("small.en", "base.en"):
                with self.subTest(model=model):
                    self.assertEqual(
                        self.helper.resolve_model(root, model),
                        (expected, "base.en"),
                    )
            with self.assertRaises(RuntimeError):
                self.helper.resolve_model(root, "medium.en")

    def test_unrelated_snapshot_not_selected(self):
        with TemporaryDirectory() as root:
            self.install(root, "models--Other--model/snapshots/revision")
            with self.assertRaises(RuntimeError):
                self.helper.resolve_model(root, "small.en")

    def test_missing_model(self):
        with TemporaryDirectory() as root:
            with self.assertRaisesRegex(RuntimeError, "downloads are disabled"):
                self.helper.resolve_model(root, "small.en")

    def test_transcription_metadata_and_explicit_model(self):
        completed = SimpleNamespace(
            stdout='[{"word":"hello","start":0,"end":1}]',
            stderr="diagnostic\nasr_model=base.en\n",
        )
        with patch.object(subs, "run", return_value=completed) as invoked:
            result = subs.transcribe(
                "voice.wav", python="python", models="models", model="small.en",
            )
        self.assertIsInstance(result, list)
        self.assertEqual(result.asr_model, "base.en")
        self.assertEqual(invoked.call_args.args[0][-2:], ["--model", "small.en"])


if __name__ == "__main__":
    unittest.main()
