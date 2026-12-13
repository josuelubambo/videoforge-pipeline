"""Product-name alignment regressions.

Tests have not been executed in file-only delivery mode.
Independent review and caller integration remain unverified.
"""
import unittest

from twpipe.videoforge import subs


class ProductNameAlignmentTests(unittest.TestCase):
    def observations(self, text):
        return [
            {"word": word, "start": index * .4, "end": index * .4 + .3}
            for index, word in enumerate(subs.tokens(text))
        ]

    def sentence(self, word):
        return (
            "this useful " + word
            + " keeps your drink cool throughout the whole day today"
        )

    def test_review_examples_are_refused_by_default(self):
        for brief, spoken in (
            ("might", "mightn't"),
            ("free", "tree"),
            ("save", "safe"),
            ("off", "of"),
            ("buy", "boy"),
            ("quencher", "quenture"),
        ):
            for expected_word, actual_word in ((brief, spoken), (spoken, brief)):
                with self.subTest(expected=expected_word, actual=actual_word):
                    with self.assertRaisesRegex(
                        ValueError,
                        "^alignment_(extra_words|missing_words|unverified_claim)",
                    ):
                        subs.align(
                            self.sentence(expected_word),
                            self.observations(self.sentence(actual_word)),
                        )

    def test_free_tree_is_refused_even_when_allowed(self):
        for brief, spoken in (("free", "tree"), ("tree", "free")):
            with self.subTest(expected=brief):
                with self.assertRaisesRegex(ValueError, "^alignment_extra_words"):
                    subs.align(
                        self.sentence(brief),
                        self.observations(self.sentence(spoken)),
                        allowed_substitutions={brief},
                    )

    def test_product_requires_brief_word_in_allowlist(self):
        expected = self.sentence("quencher")
        observed = self.observations(self.sentence("quenture"))
        for allowed in (set(), {"quenture"}, {"another"}):
            with self.subTest(allowed=allowed):
                with self.assertRaisesRegex(ValueError, "^alignment_extra_words"):
                    subs.align(
                        expected, observed, allowed_substitutions=allowed,
                    )
        aligned, coverage = subs.align(
            expected, observed, allowed_substitutions={"quencher"},
        )
        self.assertEqual(coverage, 1.0)
        self.assertEqual([item["word"] for item in aligned], expected.split())
        self.assertEqual(aligned[2]["start"], observed[2]["start"])
        self.assertEqual(aligned[2]["end"], observed[2]["end"])

    def test_direct_mapping_requires_explicit_permission(self):
        expected = self.sentence("quencher").split()
        actual = self.sentence("quenture").split()
        matched = set(range(len(expected))) - {2}
        with self.assertRaisesRegex(ValueError, "^alignment_extra_words"):
            subs.validate_mapping(expected, actual, matched, matched)
        self.assertEqual(matched, set(range(len(expected))) - {2})

    def test_short_allowed_words_remain_refused(self):
        for brief, spoken in (("off", "of"), ("buy", "boy"), ("can", "car")):
            with self.subTest(expected=brief):
                with self.assertRaisesRegex(ValueError, "^alignment_extra_words"):
                    subs.align(
                        self.sentence(brief),
                        self.observations(self.sentence(spoken)),
                        allowed_substitutions={brief},
                    )

    def test_allowed_names_still_require_similarity_and_safe_words(self):
        for brief, spoken in (
            ("quencher", "lamp"),
            ("forty", "fourteen"),
            ("dollars", "dollar"),
            ("might", "mightn't"),
            ("mightnt", "might"),
        ):
            with self.subTest(expected=brief):
                with self.assertRaisesRegex(
                    ValueError, "^alignment_(extra_words|unverified_claim)",
                ):
                    subs.align(
                        self.sentence(brief),
                        self.observations(self.sentence(spoken)),
                        allowed_substitutions={brief},
                    )

    def test_allowed_name_requires_matches_on_both_sides(self):
        words = self.sentence("quencher").split()
        for position in (0, len(words) - 1):
            expected = list(words)
            expected[2], expected[position] = expected[position], expected[2]
            actual = list(expected)
            actual[position] = "quenture"
            with self.subTest(position=position):
                with self.assertRaisesRegex(ValueError, "^alignment_extra_words"):
                    subs.align(
                        " ".join(expected),
                        self.observations(" ".join(actual)),
                        allowed_substitutions={"quencher"},
                    )

    def test_extended_negations_are_detected_and_verified(self):
        negations = ["nt", "'nt", "shouldn't've", "couldn't've", "customn't"]
        for auxiliary in ("might", "need", "ought", "am", "dare", "may"):
            negations.extend((auxiliary + "n't", auxiliary + "nt"))
        for word in negations:
            for variant in (word, word.upper(), word.replace("'", "’")):
                with self.subTest(negation=variant):
                    self.assertTrue(subs.is_negation(variant))
                    plain = "alpha bravo"
                    negated = "alpha " + variant + " bravo"
                    with self.assertRaisesRegex(
                        ValueError, "^alignment_extra_words: unmatched negation$",
                    ):
                        subs.align(plain, self.observations(negated))
                    with self.assertRaisesRegex(
                        ValueError, "^alignment_unverified_claim: negation$",
                    ):
                        subs.align(negated, self.observations(plain))
                    aligned, coverage = subs.align(
                        negated, self.observations(negated),
                    )
                    self.assertEqual(coverage, 1.0)
                    self.assertEqual(
                        [item["word"] for item in aligned], negated.split(),
                    )

    def test_exact_transcription_needs_no_allowlist(self):
        text = self.sentence("quencher") + "!"
        aligned, coverage = subs.align(text, self.observations(text))
        self.assertEqual(coverage, 1.0)
        self.assertEqual([item["word"] for item in aligned], text.split())


if __name__ == "__main__":
    unittest.main()
