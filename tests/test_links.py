import unittest

from twpipe.links import (
    asin_from_link,
    extract_asins,
    internal_link,
    is_amazon_url,
    require_whitelisted,
    run,
    validate_asin,
)

ASIN = "B012345678"


class LinksTests(unittest.TestCase):
    def test_invalid_asins(self):
        for value in ("", "b012345678", "B01234567", "B0123456789",
                      "../bad", "B012345678\n", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_asin(value)

    def test_internal_link_and_extraction(self):
        self.assertEqual(internal_link(ASIN), "/go/B012345678?l=en")
        self.assertEqual(asin_from_link(internal_link(ASIN)), ASIN)
        html = (
            '<a href="/go/B012345678?l=en">one</a>'
            '<a href="/go/B012345678?l=en">two</a>'
            '<a href="/go/bad?l=en">bad</a>'
        )
        self.assertEqual(extract_asins(html), [ASIN])

    def test_whitelist(self):
        with self.assertRaises(ValueError):
            require_whitelisted(ASIN, set())
        self.assertEqual(run({"asin": ASIN, "whitelist": {ASIN}})["asin"], ASIN)

    def test_reject_noncanonical_links(self):
        for link in (
            "https://www.amazon.com/dp/B012345678",
            "//example.invalid/go/B012345678?l=en",
            "/go/B012345678?l=en&tag=x",
            "/go/B012345678?l=en#fragment",
        ):
            with self.subTest(link=link), self.assertRaises(ValueError):
                asin_from_link(link)

    def test_amazon_hosts(self):
        self.assertTrue(is_amazon_url("https://www.amazon.com/dp/example"))
        self.assertTrue(is_amazon_url("//smile.amazon.co.uk/example"))
        self.assertTrue(is_amazon_url("https://amzn.to/example"))
        self.assertFalse(is_amazon_url("https://example.invalid/amazon.com"))


if __name__ == "__main__":
    unittest.main()
