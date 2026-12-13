import random
import time
import unittest
from unittest.mock import patch

from twpipe.dedup import find_duplicates


class DedupTests(unittest.TestCase):
    def test_each_reason_and_asin_set_order(self):
        articles = [
            {
                "slug": "lamps", "title": "Best home lamps today",
                "asins": ["B000000001", "B000000002"],
                "html": "<p>A warm lamp for your desk.</p>",
            },
            {
                "slug": "lamps", "title": "Best home lamps today!",
                "asins": ["B000000002", "B000000001", "B000000001"],
                "html": "<div> A WARM lamp   for your desk. </div>",
            },
        ]
        matches = find_duplicates(articles)
        self.assertEqual(
            {item["reason"] for item in matches},
            {"same_slug", "same_asins", "similar_title", "similar_content"},
        )
        self.assertTrue(all(item["left"] == 0 for item in matches))
        self.assertTrue(all(item["right"] == 1 for item in matches))

    def test_unrelated_and_empty_articles(self):
        self.assertEqual(find_duplicates([{}, {}]), [])
        self.assertEqual(find_duplicates([
            {"slug": "one", "title": "abcdefghij", "text": "abcdefghij"},
            {"slug": "two", "title": "0987654321", "text": "0987654321"},
        ]), [])

    def test_similarity_thresholds(self):
        matches = find_duplicates([
            {"title": "abcdefghij", "text": "abcdefghijklmnopqrst"},
            {"title": "abcdefghiX", "text": "abcdefghijklmnopqXYZ"},
        ])
        scores = {item["reason"]: item["score"] for item in matches}
        self.assertAlmostEqual(scores["similar_title"], 0.9)
        self.assertAlmostEqual(scores["similar_content"], 0.85)

    def test_long_near_duplicate(self):
        rng = random.Random(42)
        words = [f"word{rng.getrandbits(32):08x}" for _ in range(1000)]
        changed = words.copy()
        changed[870:873] = ["replacement", "different", "updated"]
        original = " ".join(words)
        copy = " ".join(changed)
        self.assertGreater(len(original), 12_000)
        matches = find_duplicates([
            {"slug": "original", "html": f"<p>{original}</p>"},
            {"slug": "copy", "html": f"<div>{copy}</div>"},
        ])
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["reason"], "similar_content")
        self.assertGreaterEqual(matches[0]["score"], 0.85)
        self.assertEqual(matches[0]["left_slug"], "original")
        self.assertEqual(matches[0]["right_slug"], "copy")

    def test_distinct_content_skips_sequence_matcher(self):
        with patch("twpipe.dedup.SequenceMatcher") as matcher:
            self.assertEqual(find_duplicates([
                {"text": "one two three four five six seven"},
                {"text": "eight nine ten eleven twelve thirteen fourteen"},
            ]), [])
        matcher.assert_not_called()

    def test_content_comparison_is_limited(self):
        prefix = "a useful article about household lighting " * 500
        prefix = prefix[:20_000]
        matches = find_duplicates([
            {"text": prefix + " first ending"},
            {"text": prefix + " second ending"},
        ])
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["reason"], "similar_content")
        self.assertGreaterEqual(matches[0]["score"], 0.85)
        self.assertLess(matches[0]["score"], 1.0)

    def test_identical_prefix_does_not_hide_different_tails(self):
        prefix = "a" * 25_000
        first = prefix + "b" * 25_000
        second = prefix + "c" * 25_000
        self.assertEqual(len(first), 50_000)
        self.assertEqual(first[:25_000], second[:25_000])
        self.assertEqual(find_duplicates([
            {"slug": "first", "text": first},
            {"slug": "second", "text": second},
        ]), [])

    def test_tail_is_checked_when_only_one_text_exceeds_limit(self):
        self.assertEqual(find_duplicates([
            {"text": "a" * 20_000},
            {"text": "a" * 25_000 + "b" * 25_000},
        ]), [])

    def test_long_content_uses_minimum_head_and_tail_score(self):
        first = "a" * 20_000 + "m" * 10_000 + "b" * 20_000
        second = "a" * 20_000 + "m" * 10_000 + "c" * 20_000
        with patch(
            "twpipe.dedup._similarity",
            side_effect=[None, 0.97, 0.88],
        ) as similarity:
            matches = find_duplicates([
                {"text": first},
                {"text": second},
            ])
        self.assertEqual(similarity.call_count, 3)
        self.assertEqual(
            similarity.call_args_list[1].args,
            ("a" * 20_000, "a" * 20_000, 0.85),
        )
        self.assertEqual(
            similarity.call_args_list[2].args,
            ("b" * 20_000, "c" * 20_000, 0.85),
        )
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["reason"], "similar_content")
        self.assertEqual(matches[0]["score"], 0.88)

    def test_identical_long_content_remains_duplicate(self):
        content = "a" * 25_000 + "b" * 25_000
        matches = find_duplicates([
            {"text": content},
            {"text": content},
        ])
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["reason"], "similar_content")
        self.assertEqual(matches[0]["score"], 1.0)

    def test_200_distinct_long_articles_under_ten_seconds(self):
        rng = random.Random(12345)
        articles = [
            {
                "slug": f"article-{index}",
                "text": " ".join(
                    f"{index:03x}{rng.getrandbits(32):08x}"
                    for _ in range(1000)
                ).ljust(12_000),
            }
            for index in range(200)
        ]
        self.assertTrue(all(len(item["text"]) == 12_000 for item in articles))
        started = time.perf_counter()
        matches = find_duplicates(articles)
        elapsed = time.perf_counter() - started
        self.assertEqual(matches, [])
        self.assertLess(elapsed, 10.0, f"find_duplicates took {elapsed:.3f}s")


if __name__ == "__main__":
    unittest.main()
