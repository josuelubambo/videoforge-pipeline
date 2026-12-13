import json
from pathlib import Path
import unittest

from twpipe.metrics import aggregate, article_key, run

DATA = Path(__file__).parent / "data"


class MetricsTests(unittest.TestCase):
    def test_aggregates_without_raw_personal_fields(self):
        result = run({
            "clicks_csv": DATA / "clicks.csv",
            "config": {"site_url": "https://example.invalid"},
        })
        self.assertEqual(result["total_clicks"], 4)
        self.assertEqual(result["by_asin"]["B012345678"], 2)
        self.assertEqual(result["by_day"]["2026-11-12"], 2)
        self.assertEqual(result["by_article"]["/article-one/"], 2)
        serialized = json.dumps(result)
        for forbidden in (
            "private", "token", "user-agent", "email", '"ua"', '"ip"',
            "external.invalid",
        ):
            self.assertNotIn(forbidden, serialized)

    def test_ip_column_rejected(self):
        with self.assertRaises(ValueError):
            aggregate(DATA / "clicks_with_ip.csv", "https://example.invalid")

    def test_external_ip_referer_not_exposed(self):
        self.assertEqual(
            article_key("https://192.0.2.1/private", "https://example.invalid"),
            "(unknown_or_external)",
        )

    def test_query_credentials_and_fragments(self):
        site = "https://example.invalid"
        self.assertEqual(article_key("/article/?ip=192.0.2.1#x", site), "/article/")
        self.assertEqual(
            article_key("https://user:pass@example.invalid/article/", site),
            "(unknown_or_external)",
        )
        self.assertEqual(article_key("/name@example/", site), "(unknown_or_external)")


if __name__ == "__main__":
    unittest.main()
