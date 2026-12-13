"""V2a-t regression cases derived from review e9991899.

Execution status: UNKNOWN (files-only delivery; no commands executed).
Existing real-render compatibility: UNKNOWN until its test is executed.
Independent review remains required before mission closure.
"""
from pathlib import Path
import unittest
from unittest.mock import patch

from tools.vf_align import resolve_model
from twpipe.videoforge.subs import (
    PRICE_WORDS,
    align,
    compound_observations,
    normalized,
    protected_word,
    tokens,
    validate_listening_approvals,
)


def observations(text):
    return [
        {"word": word, "start": index * 0.2, "end": (index + 1) * 0.2}
        for index, word in enumerate(text.split())
    ]


class AlignmentV2atTests(unittest.TestCase):
    def test_brief_symbols_are_absolute_refusals(self):
        for symbol in "$€£%★":
            for mode in ("strict", "reread"):
                with self.subTest(symbol=symbol, mode=mode):
                    with self.assertRaisesRegex(
                        ValueError, "alignment_unverified_claim: symbol",
                    ):
                        align(
                            f"Here is {symbol}50 today",
                            observations("Here is 50 today"), mode=mode,
                        )

    def test_decimal_transcription_requires_same_decimal_value(self):
        for expected, heard in (
            ("9.99", "9.99"), ("9,99", "9.99"),
            ("9.99", "9,99"), ("1.5", "1.50"), ("1.0", "1,00"),
        ):
            for mode in ("strict", "reread"):
                with self.subTest(expected=expected, heard=heard, mode=mode):
                    words, coverage = align(
                        f"Measured {expected} today",
                        observations(f"Measured {heard} today"), mode=mode,
                    )
                    self.assertEqual(coverage, 1.0)
                    self.assertEqual(words[1]["word"], expected)

    def test_decimal_mismatch_cannot_be_approved(self):
        for expected, heard in (
            ("9.99", "999"), ("9,99", "999"), ("1.5", "15"),
            ("9.99", "9 point 99"), ("9.99", "nine point nine nine"),
            ("9.99", "9 99"), ("1.0", "1"), ("9.99", "9.98"),
        ):
            for mode in ("strict", "reread"):
                with self.subTest(expected=expected, heard=heard, mode=mode):
                    with self.assertRaisesRegex(
                        ValueError, "alignment_unverified_claim: decimal",
                    ):
                        align(
                            f"We measured {expected} during this careful test today",
                            observations(
                                f"We measured {heard} during this careful test today"
                            ),
                            listening_approvals=[
                                {"expected": expected, "heard": heard,
                                 "approved_by": "reviewer", "note": "listened"}
                            ],
                            mode=mode,
                        )

    def test_decimal_is_one_protected_item(self):
        self.assertEqual(tokens("9.99 9,99 1.5"), ["9.99", "9,99", "1.5"])
        self.assertEqual(normalized("9,990"), normalized("9.99"))
        self.assertNotEqual(normalized("9.99"), normalized("999"))
        self.assertNotEqual(normalized("1.0"), normalized("1"))
        self.assertTrue(protected_word("9.99"))
        brief = {
            "hook": {"text": "Measured 9.99 today"},
            "beats": [],
            "cta": {"text": "Read more"},
            "listening_approvals": [
                {"expected": "9.99", "heard": "999",
                 "approved_by": "reviewer", "note": "listened"}
            ],
        }
        with self.assertRaisesRegex(ValueError, "Protected listening approval"):
            validate_listening_approvals(brief)

    def test_compounds_do_not_cross_decimal_boundaries(self):
        for expected, heard in (
            (["9.99"], "999"),
            (["999"], "9.99"),
            (["9", "99"], "9.99"),
            (["9.99"], "9 99"),
        ):
            with self.subTest(expected=expected, heard=heard):
                original = observations(heard)
                self.assertEqual(
                    compound_observations(expected, original), original,
                )

    def test_missing_price_words_are_absolute_reread_refusals(self):
        for word in sorted(PRICE_WORDS):
            with self.subTest(word=word):
                text = f"We discuss {word} with careful details for everyone here today"
                heard = "We discuss with careful details for everyone here today"
                with self.assertRaisesRegex(
                    ValueError, "alignment_missing_words: unmatched price word",
                ):
                    align(text, observations(heard), mode="reread")

    def test_price_derivatives_are_protected_in_both_directions(self):
        required = {
            "prices", "priced", "deals", "sales", "discounts", "discounted",
            "coupons", "saves", "saving", "savings", "franc", "francs",
            "cheap", "cheaper", "cheapest", "bargain", "bargains",
            "refund", "refunds", "cashback", "rebate", "rebates", "clearance",
        }
        self.assertTrue(required <= PRICE_WORDS)
        base = "We discuss careful details for everyone here during this review"
        for word in sorted(required):
            with self.subTest(word=word):
                self.assertTrue(protected_word(word))
                with self.assertRaisesRegex(
                    ValueError, "alignment_extra_words: unmatched price word",
                ):
                    align(base, observations(base + " " + word), mode="reread")

    def test_off_is_price_only_after_number_or_percent(self):
        for prefix in ("20", "twenty", "percent"):
            text = f"We discuss {prefix} off with careful details for everyone today"
            heard = f"We discuss {prefix} with careful details for everyone today"
            with self.subTest(prefix=prefix):
                with self.assertRaisesRegex(
                    ValueError, "alignment_missing_words: unmatched price word",
                ):
                    align(text, observations(heard), mode="reread")
                with self.assertRaisesRegex(
                    ValueError, "alignment_extra_words: unmatched price word",
                ):
                    align(heard, observations(text), mode="reread")
        text = "We turn off the lamp after this careful review ends"
        heard = "We turn the lamp after this careful review ends"
        _, coverage = align(text, observations(heard), mode="reread")
        self.assertEqual(coverage, 0.9)
        align(heard, observations(text), mode="reread")

    def test_added_negations_are_absolute_refusals(self):
        base = "We describe this useful item with careful details here today"
        for word in (
            "non", "nope", "nah", "nowhere", "neither", "nor", "none", "minus",
        ):
            with self.subTest(word=word):
                self.assertTrue(protected_word(word))
                with self.assertRaisesRegex(
                    ValueError, "alignment_unverified_claim: negation",
                ):
                    align(base + " " + word, observations(base), mode="reread")
                with self.assertRaisesRegex(
                    ValueError, "alignment_extra_words: unmatched negation",
                ):
                    align(base, observations(base + " " + word), mode="reread")

    def test_zero_is_already_a_protected_number(self):
        base = "We describe this useful item with careful details here today"
        self.assertTrue(protected_word("zero"))
        with self.assertRaisesRegex(
            ValueError, "alignment_missing_words: unmatched number/unit",
        ):
            align(base + " zero", observations(base), mode="reread")
        with self.assertRaisesRegex(
            ValueError, "alignment_extra_words: unmatched number",
        ):
            align(base, observations(base + " zero"), mode="reread")

    def test_extra_limit_uses_original_count_before_expansion(self):
        text = "sun flower rain bow note book door step day light"
        heard = "sunflower rainbow notebook doorstep daylight extra"
        with self.assertRaisesRegex(ValueError, "alignment_extra_words:"):
            align(text, observations(heard), mode="reread")

    def test_extra_limit_does_not_use_count_after_compound_contraction(self):
        text = "sunflower rainbow notebook doorstep daylight alpha beta gamma delta"
        heard = (
            "sun flower rain bow note book door step day light "
            "alpha beta gamma delta extra"
        )
        _, coverage = align(text, observations(heard), mode="reread")
        self.assertEqual(coverage, 1.0)

    def test_extra_limit_accepts_exactly_ten_percent(self):
        text = "alpha beta gamma delta epsilon zeta eta theta iota"
        _, coverage = align(
            text, observations(text + " extra"), mode="reread",
        )
        self.assertEqual(coverage, 1.0)

    def test_units_within_two_positions_of_number_are_required(self):
        cases = (
            ("40 oz", "40"),
            ("40 large oz", "40 large"),
            ("oz 40", "40"),
            ("oz total 40", "total 40"),
        )
        for phrase, heard_phrase in cases:
            with self.subTest(phrase=phrase):
                suffix = " during this careful review with useful details today"
                with self.assertRaisesRegex(
                    ValueError, "alignment_missing_words: unmatched number/unit",
                ):
                    align(
                        "Measured " + phrase + suffix,
                        observations("Measured " + heard_phrase + suffix),
                        mode="reread",
                    )

    def test_unit_three_positions_away_can_be_omitted_in_reread(self):
        suffix = " during this careful review with useful details today"
        _, coverage = align(
            "Measured 40 very large oz" + suffix,
            observations("Measured 40 very large" + suffix),
            mode="reread",
        )
        self.assertGreaterEqual(coverage, 0.9)

    def test_supplied_render_phrases_keep_original_display(self):
        phrases = (
            "Is the KovaDesk ClampPro H2.0 worth the hype?",
            "The 40 oz capacity means you can fill it in the morning and "
            "still have ice water at your desk well into the evening.",
        )
        for text in phrases:
            with self.subTest(text=text):
                words, coverage = align(text, observations(text))
                self.assertEqual(coverage, 1.0)
                self.assertEqual(" ".join(item["word"] for item in words), text)


class ModelResolutionV2atTests(unittest.TestCase):
    def resolve_fake(self, files, requested, snapshots=()):
        def is_file(path):
            return str(path) in files

        def glob(path, pattern):
            return [
                Path(value) for value in snapshots
                if Path(value).parent == path
            ]

        with patch.object(Path, "is_file", is_file):
            with patch.object(Path, "glob", glob):
                return resolve_model("models", requested)

    def test_bare_whisper_model_is_not_identified_as_base(self):
        for requested in ("small.en", "base.en"):
            with self.subTest(requested=requested):
                with self.assertRaisesRegex(
                    RuntimeError, "whisper/model.bin alone cannot identify",
                ):
                    self.resolve_fake(
                        {"models/whisper/model.bin"}, requested,
                    )

    def test_named_base_directory_can_be_used_as_fallback(self):
        path, name = self.resolve_fake(
            {"models/whisper/base.en/model.bin"}, "small.en",
        )
        self.assertEqual(path, Path("models/whisper/base.en"))
        self.assertEqual(name, "base.en")

    def test_named_base_snapshot_can_be_used_as_fallback(self):
        snapshot = (
            "models/whisper/models--Systran--faster-whisper-base.en/"
            "snapshots/revision"
        )
        path, name = self.resolve_fake(
            {snapshot + "/model.bin"}, "small.en", (snapshot,),
        )
        self.assertEqual(path, Path(snapshot))
        self.assertEqual(name, "base.en")

    def test_small_model_has_priority_over_base(self):
        path, name = self.resolve_fake(
            {
                "models/whisper/small.en/model.bin",
                "models/whisper/base.en/model.bin",
            },
            "small.en",
        )
        self.assertEqual(path, Path("models/whisper/small.en"))
        self.assertEqual(name, "small.en")


if __name__ == "__main__":
    unittest.main()
