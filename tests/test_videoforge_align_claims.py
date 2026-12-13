"""Regression cases for unmatched ASR words and unverified brief negations."""
import unittest

from twpipe.videoforge import subs


class AlignmentClaimsTests(unittest.TestCase):
    def observations(self, text):
        return [
            {"word": word, "start": index * .4, "end": index * .4 + .3}
            for index, word in enumerate(subs.tokens(text))
        ]

    def test_opposite_word_on_ten_words_is_refused(self):
        expected = "this useful lamp gives good light across the whole room"
        actual = "this useful lamp gives bad light across the whole room"
        self.assertEqual(len(subs.tokens(actual)), 10)
        with self.assertRaisesRegex(ValueError, "^alignment_extra_words(:|$)"):
            subs.align(expected, self.observations(actual))

    def test_inserted_cannot_is_refused(self):
        expected = "this useful lamp lights the room"
        actual = "this useful lamp cannot lights the room"
        with self.assertRaisesRegex(
            ValueError, "^alignment_extra_words: unmatched negation$",
        ):
            subs.align(expected, self.observations(actual))

    def test_brief_not_absent_from_transcription_is_refused(self):
        expected = "this useful lamp does not light the whole room"
        actual = "this useful lamp does light the whole room"
        with self.assertRaisesRegex(
            ValueError, "^alignment_unverified_claim: negation$",
        ):
            subs.align(expected, self.observations(actual))

    def test_identical_transcription_is_accepted(self):
        text = "this useful lamp gives good light across the whole room"
        aligned, coverage = subs.align(text, self.observations(text))
        self.assertEqual(coverage, 1)
        self.assertEqual(
            [entry["word"] for entry in aligned], text.split(),
        )

    def test_twenty_words_with_one_inserted_two_letter_word_is_refused(self):
        expected = (
            "this useful lamp gives warm light across the whole room "
            "while its sturdy base stays steady beside your chair"
        )
        actual = expected.replace("gives warm", "gives us warm")
        self.assertEqual(len(subs.tokens(actual)), 20)
        with self.assertRaisesRegex(ValueError, "^alignment_extra_words(:|$)"):
            subs.align(expected, self.observations(actual))

    def test_extended_negations_in_both_directions(self):
        negations = (
            "not", "no", "never", "don't", "doesn't", "isn't", "won't",
            "can't", "without", "hardly", "barely", "cannot", "cant",
            "dont", "doesnt", "isnt", "wont", "wasn't", "wasnt",
            "aren't", "arent", "didn't", "didnt", "nothing", "nobody",
            "none", "neither", "nor", "n't", "shouldn't", "shouldnt",
            "couldn't", "couldnt", "wouldn't", "wouldnt", "mustn't",
            "mustnt", "weren't", "werent", "hasn't", "hasnt",
            "haven't", "havent", "hadn't", "hadnt", "ain't", "aint",
            "shan't", "shant",
        )
        for word in negations:
            for variant in (word, word.upper(), word.replace("'", "’")):
                with self.subTest(negation=variant):
                    with self.assertRaisesRegex(
                        ValueError,
                        "^alignment_extra_words: unmatched negation$",
                    ):
                        subs.align(
                            "alpha bravo",
                            self.observations("alpha " + variant + " bravo"),
                            minimum=0,
                        )
                    with self.assertRaisesRegex(
                        ValueError, "^alignment_unverified_claim: negation$",
                    ):
                        subs.align(
                            "alpha " + variant + " bravo",
                            self.observations("alpha bravo"),
                            minimum=0,
                        )
                    text = "alpha " + variant + " bravo"
                    aligned, coverage = subs.align(
                        text, self.observations(text),
                    )
                    self.assertEqual(coverage, 1)
                    self.assertEqual(
                        [entry["word"] for entry in aligned], text.split(),
                    )

    def test_short_transcription_unmatched_long_word_is_refused(self):
        with self.assertRaisesRegex(ValueError, "^alignment_extra_words(:|$)"):
            subs.align(
                "alpha bravo", self.observations("alpha extra bravo"),
            )

    def test_short_transcription_unmatched_three_letter_word_is_refused(self):
        with self.assertRaisesRegex(ValueError, "^alignment_extra_words(:|$)"):
            subs.align("alpha bravo", self.observations("alpha the bravo"))

    def test_short_identical_transcription_is_accepted(self):
        text = "alpha bravo"
        aligned, coverage = subs.align(text, self.observations(text))
        self.assertEqual(coverage, 1)
        self.assertEqual(
            [entry["word"] for entry in aligned], text.split(),
        )

    def test_numeric_compound_segmentation_preserves_brief_and_span(self):
        cases = (
            ("h2", "h 2"),
            ("40oz", "40 oz"),
            ("h2 0", "h 2 0"),
            ("ab1 c2", "a b1c 2"),
            ("ab1 cd2 ef3", "a b1cd2ef 3"),
            ("abc123", "ab c1 23"),
        )
        for left, right in cases:
            for expected, actual in ((left, right), (right, left)):
                with self.subTest(expected=expected, actual=actual):
                    observed = self.observations(actual)
                    aligned, coverage = subs.align(expected, observed)
                    self.assertEqual(coverage, 1)
                    self.assertEqual(
                        [item["word"] for item in aligned], expected.split(),
                    )
                    self.assertEqual(aligned[0]["start"], observed[0]["start"])
                    self.assertEqual(aligned[-1]["end"], observed[-1]["end"])
                    for previous, current in zip(aligned, aligned[1:]):
                        self.assertLessEqual(previous["end"], current["start"])
                    for item in aligned:
                        self.assertLess(item["start"], item["end"])

    def test_decimal_model_name_preserves_display(self):
        observed = self.observations("H 2.0")
        aligned, coverage = subs.align("H2.0", observed)
        self.assertEqual(coverage, 1)
        self.assertEqual([item["word"] for item in aligned], ["H2.0"])
        self.assertAlmostEqual(aligned[0]["start"], observed[0]["start"])
        self.assertAlmostEqual(aligned[0]["end"], observed[-1]["end"])

    def test_compound_digit_changes_are_refused(self):
        for expected, actual in (
            ("h2", "h 3"),
            ("40oz", "41 oz"),
            ("h2 0", "h 2 1"),
            ("ab1 c2", "a b1c 3"),
        ):
            for left, right in ((expected, actual), (actual, expected)):
                with self.subTest(expected=left, actual=right):
                    with self.assertRaisesRegex(
                        ValueError, "^alignment_extra_words(:|$)",
                    ):
                        subs.align(left, self.observations(right))

    def test_compound_negations_preserve_script_and_reject_additions(self):
        for expected, actual in (
            ("cannot", "can not"),
        ):
            for left, right in ((expected, actual), (actual, expected)):
                with self.subTest(expected=left, actual=right):
                    words, coverage = subs.align(left, self.observations(right))
                    self.assertEqual(coverage, 1.0)
                    self.assertEqual(
                        [item["word"] for item in words], left.split(),
                    )
        for expected, actual in (
            ("not2", "not 2"),
            ("not 2", "not2"),
            ("can", "can not"),
            ("body", "no body"),
            ("nobody", "no body"),
            ("nonesuch", "none such"),
            ("nonplus", "non plus"),
            ("we can go", "we can not go"),
        ):
            with self.subTest(expected=expected, actual=actual):
                with self.assertRaises(ValueError):
                    subs.align(expected, self.observations(actual))

    def test_number_equivalence_preserves_exact_compounds(self):
        for expected, actual in (
            ("one hundred", "onehundred"),
            ("five kg", "fivekg"),
            ("one hundred", "100"),
            ("twenty one", "21"),
            ("five", "5"),
        ):
            for left, right in ((expected, actual), (actual, expected)):
                for mode in ("strict", "reread"):
                    with self.subTest(expected=left, actual=right, mode=mode):
                        words, coverage = subs.align(
                            left, self.observations(right), mode=mode,
                        )
                        self.assertEqual(coverage, 1.0)
                        self.assertEqual(
                            [item["word"] for item in words], left.split(),
                        )
        for expected, actual in (
            ("one hundred", "1100"),
            ("five kg", "5kg"),
            ("one two", "12"),
            ("twenty one", "twentyone hundred"),
        ):
            for left, right in ((expected, actual), (actual, expected)):
                with self.subTest(expected=left, actual=right):
                    with self.assertRaises(ValueError):
                        subs.align(left, self.observations(right))


if __name__ == "__main__":
    unittest.main()
