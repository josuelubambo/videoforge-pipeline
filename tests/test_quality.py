import unittest

from twpipe.content import DISCLOSURE, run as draft
from twpipe.quality import check_html, run

ASIN = "B012345678"


def completed_fixture():
    # Texte de contrôle synthétique : aucune évaluation réelle de produit.
    return (
        DISCLOSURE
        + "<h2>Editorial verification</h2><p>"
        + "This synthetic fixture checks document structure only. " * 20
        + "</p><h3>Candidate</h3>"
        + f'<p><a href="/go/{ASIN}?l=en" '
        'rel="sponsored nofollow noopener" target="_blank" '
        'class="tw-aff-btn">Check price on Amazon</a></p>'
    )


class QualityTests(unittest.TestCase):
    def test_structurally_ready_fixture(self):
        result = run({"html": completed_fixture(), "whitelist": {ASIN}})
        self.assertTrue(result["ready"])
        self.assertEqual(result["errors"], [])
        self.assertTrue(result["warnings"])

    def test_missing_disclosure(self):
        result = check_html(completed_fixture().replace(DISCLOSURE, ""), {ASIN})
        self.assertIn("disclosure_missing_at_start", result["errors"])

    def test_direct_amazon_link(self):
        html = completed_fixture().replace(
            f"/go/{ASIN}?l=en", f"https://www.amazon.com/dp/{ASIN}"
        )
        result = check_html(html, {ASIN})
        self.assertFalse(result["ready"])
        self.assertIn("direct_amazon_link:1", result["errors"])

    def test_unapproved_and_invalid_asins(self):
        for html, whitelist in (
            (completed_fixture(), set()),
            (completed_fixture().replace(ASIN, "invalid"), {ASIN}),
        ):
            with self.subTest(html=html):
                self.assertIn(
                    "invalid_or_unapproved_affiliate_link:1",
                    check_html(html, whitelist)["errors"],
                )

    def test_sponsored_required(self):
        html = completed_fixture().replace("sponsored ", "")
        self.assertIn(
            "missing_sponsored_rel:1", check_html(html, {ASIN})["errors"]
        )

    def test_generated_draft_is_not_ready(self):
        html = draft({
            "products": [{"asin": ASIN, "title": "Candidate"}],
            "whitelist": {ASIN},
        })["html"]
        result = check_html(html, {ASIN})
        self.assertFalse(result["ready"])
        self.assertIn("placeholder_remaining", result["errors"])

    def test_prices(self):
        for price in ("$19.99", "19,99 €", "USD 20", "20 dollars", "&#36;12"):
            with self.subTest(price=price):
                result = check_html(completed_fixture() + f"<p>{price}</p>", {ASIN})
                self.assertIn("hardcoded_price", result["errors"])

    def test_length_and_button(self):
        result = check_html(DISCLOSURE + "<p>Short.</p>", {ASIN})
        self.assertIn("content_too_short", result["errors"])
        self.assertIn("affiliate_button_missing", result["errors"])

    def test_active_markup_and_duplicate_attributes(self):
        html = completed_fixture() + '<script>alert("x")</script>'
        self.assertIn("unsafe_markup", check_html(html, {ASIN})["errors"])
        html = completed_fixture().replace(
            'href="/go/', 'href="https://www.amazon.com" href="/go/'
        )
        self.assertIn(
            "duplicate_html_attributes", check_html(html, {ASIN})["errors"]
        )


if __name__ == "__main__":
    unittest.main()
