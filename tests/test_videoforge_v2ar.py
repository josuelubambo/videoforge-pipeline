"""V2a-r reread regressions.

Execution evidence: UNKNOWN; no commands were executed in files mode.
Independent review and the unchanged real-render test remain required.
The existing documentation was not supplied, so its paragraph update remains open.
Other MP4 alignment call sites outside the supplied excerpts remain UNKNOWN.
"""
from difflib import SequenceMatcher
import unittest

from twpipe.videoforge import qa, subs


def observations(text):
    return [
        {"word": word, "start": index * .4, "end": (index + 1) * .4}
        for index, word in enumerate(subs.tokens(text))
    ]


class RereadTests(unittest.TestCase):
    text = "Try the handy tool with simple meals at home today"

    def test_missing_article_is_reread_only(self):
        heard = self.text.replace(" the ", " ")
        with self.assertRaisesRegex(ValueError, "^alignment_missing_words"):
            subs.align(self.text, observations(heard), minimum=0)
        words, coverage = subs.align(self.text, observations(heard), mode="reread")
        self.assertEqual(coverage, .9)
        self.assertEqual([word["word"] for word in words], heard.split())
        self.assertEqual(words[1]["start"], .4)

    def test_below_ninety_percent_refused(self):
        heard = "Try tool with simple meals at home today"
        with self.assertRaisesRegex(ValueError, "^alignment_missing_words"):
            subs.align(self.text, observations(heard), mode="reread")

    def test_extra_fraction_boundary(self):
        words, coverage = subs.align(
            self.text, observations(self.text + " please"), mode="reread",
        )
        self.assertEqual(coverage, 1)
        self.assertEqual(len(words), 10)
        with self.assertRaisesRegex(ValueError, "^alignment_extra_words"):
            subs.align(
                self.text, observations(self.text + " please kindly"), mode="reread",
            )

    def test_extra_fraction_uses_transcription_length(self):
        text = "Try this handy tool with simple meals at home"
        _, coverage = subs.align(
            text, observations(text + " please"), mode="reread",
        )
        self.assertEqual(coverage, 1)

    def test_unapproved_replacement_is_unmatched(self):
        heard = self.text.replace("handy", "useful")
        words, coverage = subs.align(self.text, observations(heard), mode="reread")
        self.assertEqual(coverage, .9)
        self.assertNotIn("handy", [word["word"] for word in words])

    def test_protected_differences_refused_in_both_modes(self):
        suffix = " with simple meals at home every single day today"
        pairs = [
            ("Try not cooking" + suffix, "Try cooking" + suffix),
            ("Try cooking" + suffix, "Try not cooking" + suffix),
            ("Use 12 tools" + suffix, "Use tools" + suffix),
            ("Use tools" + suffix, "Use 12 tools" + suffix),
            ("Use five tools" + suffix, "Use tools" + suffix),
            ("Use tools" + suffix, "Use five tools" + suffix),
            ("Use five kg" + suffix, "Use five" + suffix),
            ("Use 12 pack" + suffix, "Use 2 pack" + suffix),
            ("Use tools" + suffix, "Use cheap tools" + suffix),
            ("Use tools" + suffix, "Use free tools" + suffix),
        ]
        for expected, heard in pairs:
            for mode in ("strict", "reread"):
                with self.subTest(expected=expected, heard=heard, mode=mode):
                    with self.assertRaises(ValueError):
                        subs.align(expected, observations(heard), mode=mode)

    def test_exact_compounds_count_as_matched(self):
        for expected, heard in [
            ("Use one hundred tools", "Use onehundred tools"),
            ("Use five kg today", "Use fivekg today"),
            ("Use 12 pack today", "Use 12pack today"),
        ]:
            for mode in ("strict", "reread"):
                with self.subTest(expected=expected, mode=mode):
                    _, coverage = subs.align(expected, observations(heard), mode=mode)
                    self.assertEqual(coverage, 1)

    def test_allowed_substitution_counts_as_matched(self):
        text = "Use Blender with all these simple tools at home today"
        used = []
        _, coverage = subs.align(
            text, observations(text.replace("Blender", "Blendar")),
            mode="reread", allowed_substitutions={"blender"}, approvals_used=used,
        )
        self.assertEqual(coverage, 1)
        self.assertEqual(used, [])

    def test_validate_mapping_default_remains_strict(self):
        expected = subs.tokens(self.text)
        actual = subs.tokens(self.text.replace(" the ", " "))
        mapping = {}
        for block in SequenceMatcher(None, expected, actual, autojunk=False).get_matching_blocks():
            for offset in range(block.size):
                mapping[block.a + offset] = block.b + offset
        with self.assertRaisesRegex(ValueError, "^alignment_missing_words"):
            subs.validate_mapping(expected, actual, set(mapping), set(mapping.values()))
        self.assertEqual(
            subs.validate_mapping(
                expected, actual, set(mapping), set(mapping.values()), mode="reread",
            ),
            [],
        )

    def test_invalid_mode_refused(self):
        with self.assertRaisesRegex(ValueError, "Unknown alignment mode"):
            subs.align(self.text, observations(self.text), mode="other")
        with self.assertRaisesRegex(ValueError, "Unknown alignment mode"):
            subs.validate_mapping(["hello"], ["hello"], {0}, {0}, mode="other")


class TimestampTests(unittest.TestCase):
    def fixture(self):
        brief = {
            "hook": {"text": "Try the handy tool"},
            "beats": [{"text": "with simple meals"}],
            "cta": {"text": "at home today"},
        }
        words = observations(RereadTests.text)
        groups = [
            {"segment": "segment_0", "words": ["try", "the"], "start": 0},
            {"segment": "segment_0", "words": ["handy", "tool"], "start": .8},
            {"segment": "segment_1", "words": ["with", "simple", "meals"], "start": 1.6},
        ]
        return brief, words, groups

    def test_omission_keeps_original_times_and_matched_groups(self):
        brief, words, groups = self.fixture()
        coverage, cta, result = qa.timestamp_checks(
            brief, [word for index, word in enumerate(words) if index != 1], groups,
        )
        self.assertEqual(coverage, .9)
        self.assertAlmostEqual(cta, 1.2)
        self.assertEqual(result["mode"], "reread")
        self.assertEqual(result["tolerated_differences"], ["the->"])
        self.assertEqual(result["matched_groups"], 2)
        self.assertEqual(result["matched_fraction"], 2 / 3)
        self.assertAlmostEqual(result["median_seconds"], 0)

    def test_shifted_matched_groups_still_fail_timing_threshold(self):
        brief, words, groups = self.fixture()
        shifted = [{**group, "start": group["start"] + .5} for group in groups]
        result = qa.timestamp_checks(
            brief, [word for index, word in enumerate(words) if index != 1], shifted,
        )[2]
        self.assertAlmostEqual(result["median_seconds"], .5)

    def test_entire_cta_missing_even_above_coverage_threshold(self):
        brief = {
            "hook": {"text": "Try the handy tool with simple meals at home"},
            "beats": [],
            "cta": {"text": "Discover"},
        }
        coverage, cta, result = qa.timestamp_checks(
            brief, observations(brief["hook"]["text"]), [],
        )
        self.assertEqual(coverage, .9)
        self.assertIsNone(cta)
        self.assertEqual(result["status"], "fail")
        self.assertTrue(result["value"].startswith("alignment_missing_words"))
        self.assertEqual(result["mode"], "reread")

    def test_tolerated_differences_bounded(self):
        expected = []
        for word in ("alpha", "bravo", "charlie", "delta", "echo", "foxtrot"):
            expected.extend([word] * 10 + ["omit"])
        brief = {
            "hook": {"text": " ".join(expected)},
            "beats": [],
            "cta": {"text": "finish"},
        }
        heard = " ".join(word for word in expected if word != "omit") + " finish"
        coverage, _, result = qa.timestamp_checks(brief, observations(heard), [])
        self.assertGreaterEqual(coverage, .9)
        self.assertNotEqual(result.get("status"), "fail")
        self.assertEqual(len(result["tolerated_differences"]), 5)


if __name__ == "__main__":
    unittest.main()
