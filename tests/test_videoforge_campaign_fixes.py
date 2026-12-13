"""Campaign regression cases.

Execution status: UNKNOWN; tests and existing real-render checks must be run
by the orchestrator. Independent review remains required before closure.
"""
import ast
from pathlib import Path
import unittest

from twpipe.videoforge import qa, subs


def observations(text):
    return [
        {"word": word, "start": index * 0.3, "end": index * 0.3 + 0.2}
        for index, word in enumerate(text.split())
    ]


class CampaignAlignmentTests(unittest.TestCase):
    def assert_alignment(self, expected, heard, mode="strict"):
        words, coverage = subs.align(
            expected, observations(heard), mode=mode,
        )
        self.assertEqual(coverage, 1.0)
        self.assertEqual([item["word"] for item in words], expected.split())
        self.assertTrue(all(item["end"] > item["start"] for item in words))
        self.assertTrue(all(
            left["end"] <= right["start"]
            for left, right in zip(words, words[1:])
        ))

    def test_simple_number_names_in_both_directions(self):
        names = (
            "zero one two three four five six seven eight nine ten eleven "
            "twelve thirteen fourteen fifteen sixteen seventeen eighteen "
            "nineteen twenty"
        ).split()
        pairs = list(zip(names, map(str, range(21))))
        pairs.extend([
            ("thirty", "30"), ("forty", "40"), ("fifty", "50"),
            ("sixty", "60"), ("seventy", "70"), ("eighty", "80"),
            ("ninety", "90"), ("hundred", "100"),
        ])
        for name, digits in pairs:
            for expected, heard in ((name, digits), (digits, name)):
                for mode in ("strict", "reread"):
                    with self.subTest(expected=expected, heard=heard, mode=mode):
                        self.assert_alignment(
                            "use " + expected + " items",
                            "use " + heard + " items",
                            mode,
                        )

    def test_different_numbers_are_rejected(self):
        for expected, heard in (
            ("ten", "11"), ("11", "ten"), ("twelve", "10"),
            ("thirty", "40"), ("hundred", "10"),
        ):
            for mode in ("strict", "reread"):
                with self.subTest(expected=expected, heard=heard, mode=mode):
                    with self.assertRaises(ValueError):
                        subs.align(
                            "use " + expected + " items",
                            observations("use " + heard + " items"),
                            mode=mode,
                        )

    def test_number_equivalence_does_not_approve_verb_change(self):
        with self.assertRaises(ValueError):
            subs.align(
                "this makes ten or twelve items",
                observations("this make 10 or 12 items"),
            )

    def test_exact_split_compounds(self):
        for compound, split in (
            ("nonstick", "non stick"), ("nonstick", "non-stick"),
            ("nontoxic", "non toxic"), ("nontoxic", "non-toxic"),
        ):
            for mode in ("strict", "reread"):
                with self.subTest(compound=compound, split=split, mode=mode):
                    self.assert_alignment(
                        "use the " + compound + " pan",
                        "use the " + split + " pan",
                        mode,
                    )

    def test_isolated_added_negations_are_rejected(self):
        for expected, heard in (
            ("use the stick pan", "use the non stick pan"),
            ("use the pan", "use not the pan"),
            ("use the pan", "use the non pan"),
            ("use the nonstick pan", "use the not stick pan"),
        ):
            for mode in ("strict", "reread"):
                with self.subTest(expected=expected, heard=heard, mode=mode):
                    with self.assertRaisesRegex(ValueError, "negation"):
                        subs.align(expected, observations(heard), mode=mode)

    def test_compound_timing_covers_transcribed_fragments(self):
        words, coverage = subs.align("nonstick", observations("non stick"))
        self.assertEqual(coverage, 1.0)
        self.assertEqual(words, [
            {"word": "nonstick", "start": 0.0, "end": 0.5},
        ])


class CampaignSubtitleGapTests(unittest.TestCase):
    def gap_check(self, gaps):
        # Exercise the production predicate without assuming the enclosing
        # QA function's signature or requiring a rendered media fixture.
        tree = ast.parse(Path(qa.__file__).read_text(encoding="utf-8"))
        predicates = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Dict):
                for label, value in zip(node.keys, node.values):
                    if (
                        isinstance(label, ast.Constant)
                        and label.value == "subtitle_gaps"
                        and isinstance(value, ast.Tuple)
                    ):
                        predicates.append(value.elts[0])
        self.assertEqual(len(predicates), 1)
        expression = ast.Expression(predicates[0])
        return eval(
            compile(expression, str(qa.__file__), "eval"),
            {"all": all, "gaps": gaps},
        )

    def test_campaign_gaps_and_threshold_are_accepted(self):
        self.assertTrue(self.gap_check([0.191, 0.275, 0.35]))

    def test_ass_precision_tolerance_is_retained(self):
        self.assertTrue(self.gap_check([0.360]))
        self.assertFalse(self.gap_check([0.362]))

    def test_larger_gap_is_rejected(self):
        self.assertFalse(self.gap_check([0.191, 0.275, 0.4]))


if __name__ == "__main__":
    unittest.main()
