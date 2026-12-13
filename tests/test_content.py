import unittest

from twpipe.content import DISCLOSURE, SECTIONS, run

ASIN = "B012345678"


class ContentTests(unittest.TestCase):
    def test_structure_escaping_and_placeholders(self):
        html = run({
            "products": [{"asin": ASIN, "title": '<script>alert("x")</script>'}],
            "whitelist": {ASIN},
        })["html"]
        self.assertTrue(html.startswith(DISCLOSURE))
        for section in SECTIONS:
            self.assertIn(f"<h2>{section}</h2>", html)
        self.assertIn("PLACEHOLDER:", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("<script>", html)
        self.assertIn('href="/go/B012345678?l=en"', html)
        self.assertIn('rel="sponsored nofollow noopener"', html)
        self.assertIn('target="_blank" class="tw-aff-btn"', html)
        self.assertNotIn("amazon.com", html)

    def test_requires_approval(self):
        with self.assertRaises(ValueError):
            run({
                "products": [{"asin": ASIN, "title": "Candidate"}],
                "whitelist": set(),
            })


if __name__ == "__main__":
    unittest.main()
