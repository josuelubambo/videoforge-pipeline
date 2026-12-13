"""Strict alignment regressions.

Execution status: not executed in file-only delivery mode.
Real Kokoro rendering and independent review remain unverified.
"""
import unittest

from twpipe.videoforge import subs


class StrictAlignmentTests(unittest.TestCase):
    def observations(self, text):
        return [
            {"word": word, "start": index * .4, "end": index * .4 + .3}
            for index, word in enumerate(subs.tokens(text))
        ]

    def test_short_extra_words(self):
        expected = "this useful lamp lights the whole room"
        self.assertEqual(len(subs.tokens(expected)), 7)
        for word in ("ok", "10"):
            with self.subTest(word=word):
                actual = expected.replace("lamp lights", "lamp " + word + " lights")
                with self.assertRaisesRegex(
                    ValueError, "^alignment_extra_words",
                ):
                    subs.align(expected, self.observations(actual), minimum=0)

    def test_long_extra_word(self):
        expected = (
            "this useful lamp gives warm light across the whole room every evening"
        )
        self.assertEqual(len(subs.tokens(expected)), 12)
        actual = expected.replace("warm light", "amazing warm light")
        with self.assertRaisesRegex(ValueError, "^alignment_extra_words"):
            subs.align(expected, self.observations(actual))

    def test_shouldnt_added_or_omitted(self):
        plain = "this useful lamp lightens the whole room"
        negated = plain.replace("lamp lightens", "lamp shouldn't lightens")
        for expected, actual, message in (
            (plain, negated, "^alignment_extra_words"),
            (negated, plain, "^alignment_unverified_claim: negation$"),
        ):
            with self.subTest(expected=expected):
                with self.assertRaisesRegex(ValueError, message):
                    subs.align(expected, self.observations(actual), minimum=0)

    def test_missing_dollars(self):
        expected = "this useful lamp costs forty dollars for your whole room today"
        actual = expected.replace(" dollars", "")
        with self.assertRaisesRegex(ValueError, "^alignment_missing_words(:|$)"):
            subs.align(expected, self.observations(actual))

    def test_close_substitution_uses_brief_and_measured_timestamp(self):
        expected = (
            "this useful quencher keeps your drink cool throughout the whole day today"
        )
        actual = expected.replace("quencher", "quenture")
        self.assertEqual(len(subs.tokens(expected)), 12)
        observed = self.observations(actual)
        aligned, coverage = subs.align(
            expected, observed, allowed_substitutions={"quencher"},
        )
        self.assertEqual(coverage, 1.0)
        self.assertEqual([item["word"] for item in aligned], expected.split())
        self.assertEqual(aligned[2], {
            "word": "quencher",
            "start": observed[2]["start"],
            "end": observed[2]["end"],
        })

    def test_two_substitutions_on_twelve_words_are_refused(self):
        expected = (
            "this useful quencher keeps your drink cool throughout the whole day today"
        )
        actual = expected.replace("quencher", "quenture").replace("cool", "pool")
        with self.assertRaisesRegex(
            ValueError, "^alignment_extra_words: substitution limit$",
        ):
            subs.align(
                expected, self.observations(actual),
                allowed_substitutions={"quencher", "cool"},
            )

    def test_exact_transcription(self):
        text = "This useful quencher keeps your drink cool throughout the whole day today!"
        aligned, coverage = subs.align(text, self.observations(text))
        self.assertEqual(coverage, 1.0)
        self.assertEqual([item["word"] for item in aligned], text.split())

    def test_substitution_budget_rounds_down(self):
        for count in (7, 9, 10):
            words = ["alpha", "quencher", "bravo", "charlie", "delta",
                     "echo", "foxtrot", "golf", "hotel", "india"][:count]
            expected = " ".join(words)
            actual = expected.replace("quencher", "quenture")
            with self.subTest(count=count):
                if count < 10:
                    with self.assertRaisesRegex(ValueError, "^alignment_extra_words"):
                        subs.align(
                            expected, self.observations(actual),
                            allowed_substitutions={"quencher"},
                        )
                else:
                    aligned, coverage = subs.align(
                        expected, self.observations(actual),
                        allowed_substitutions={"quencher"},
                    )
                    self.assertEqual(coverage, 1.0)
                    self.assertEqual(aligned[1]["word"], "quencher")

    def test_protected_and_dissimilar_substitutions(self):
        for expected_word, actual_word in (
            ("good", "bad"),
            ("can", "can't"),
            ("40", "14"),
            ("fourteen", "forty"),
            ("dollars", "dollar"),
        ):
            expected = (
                "this useful lamp gives " + expected_word
                + " light across the whole room every evening"
            )
            actual = expected.replace(expected_word, actual_word)
            with self.subTest(expected=expected_word, actual=actual_word):
                with self.assertRaisesRegex(ValueError, "^alignment_extra_words"):
                    subs.align(expected, self.observations(actual))

    def test_boundary_replacements_are_not_substitutions(self):
        expected = (
            "quencher useful lamp gives warm light across the whole room every evening"
        )
        for text in (expected, " ".join(reversed(expected.split()))):
            actual = text.replace("quencher", "quenture")
            with self.subTest(text=text):
                with self.assertRaisesRegex(ValueError, "^alignment_extra_words"):
                    subs.align(text, self.observations(actual))

    def test_unequal_replacement_blocks_are_refused(self):
        expected = (
            "this useful quencher keeps your drink cool throughout the whole day today"
        )
        actual = expected.replace("quencher", "quenture extra")
        with self.assertRaisesRegex(ValueError, "^alignment_extra_words"):
            subs.align(expected, self.observations(actual))

    def test_direct_mapping_is_strict_and_preserves_input_sets(self):
        expected = ["alpha", "bravo"]
        expected_matches = {0, 1}
        actual_matches = {0, 2}
        with self.assertRaisesRegex(ValueError, "^alignment_extra_words"):
            subs.validate_mapping(
                expected, ["alpha", "ok", "bravo"],
                expected_matches, actual_matches,
            )
        self.assertEqual(expected_matches, {0, 1})
        self.assertEqual(actual_matches, {0, 2})
        with self.assertRaisesRegex(ValueError, "^alignment_missing_words"):
            subs.validate_mapping(expected, ["alpha"], {0}, {0})

    def test_direct_mapping_returns_substitution_positions(self):
        expected = (
            "this useful quencher keeps your drink cool throughout the whole day today"
        ).split()
        actual = list(expected)
        actual[2] = "quenture"
        matched = set(range(len(expected))) - {2}
        substitutions = subs.validate_mapping(
            expected, actual, matched, matched,
            allowed_substitutions={"quencher"},
        )
        self.assertEqual(substitutions, [(2, 2)])
        self.assertNotIn(2, matched)

    def test_rule_based_negations(self):
        auxiliaries = (
            "do", "does", "did", "is", "are", "was", "were", "has", "have",
            "had", "can", "could", "should", "would", "must", "wo", "ai", "sha",
        )
        for auxiliary in auxiliaries:
            for suffix in ("n't", "nt"):
                word = auxiliary + suffix
                for variant in (word, word.upper(), word.replace("'", "’")):
                    with self.subTest(word=variant):
                        self.assertTrue(subs.is_negation(variant))
        for word in ("plant", "different", "quencher", "can"):
            with self.subTest(word=word):
                self.assertFalse(subs.is_negation(word))


if __name__ == "__main__":
    unittest.main()
