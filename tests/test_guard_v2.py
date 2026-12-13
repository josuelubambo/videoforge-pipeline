import unittest

from twpipe.guard import check_html


class GuardTests(unittest.TestCase):
    def codes(self, html, category="Home"):
        return {
            error["code"]
            for error in check_html(html, "https://shop.example", category)
        }

    def test_valid_buttons_and_local_resources(self):
        html = """
            <a class="tw-aff-btn" href="/go/B000000001?l=en"
               target="_blank" rel="sponsored nofollow noopener">Price</a>
            <a class="tw-aff-btn"
               href="https://shop.example/go/B000000002">Price</a>
            <img src="/images/lamp.jpg" srcset="/small.jpg 1x, /large.jpg 2x">
            <link href="/local.css">
            <style>.hero { background: url('/local.jpg') }</style>
        """
        self.assertEqual(self.codes(html), set())

    def test_third_party_and_deceptive_buttons(self):
        for href in (
            "https://other.example/go/B000000001",
            "https://shop.example.evil.test/go/B000000001",
            "https://shop.example:444/go/B000000001",
            "/go/b000000001", "/go/B000000001/extra", "go/B000000001",
            "//other.example/go/B000000001",
        ):
            with self.subTest(href=href):
                self.assertIn(
                    "invalid_affiliate_button",
                    self.codes(f'<a class="tw-aff-btn" href="{href}">Price</a>'),
                )

    def test_external_resources(self):
        for html in (
            '<img src="https://third.example/image.jpg">',
            '<link href="//third.example/theme.css">',
            '<source src="https://third.example/movie.mp4">',
            '<source srcset="/local.jpg 1x, https://third.example/a.jpg 2x">',
            '<div style="background:url(https://third.example/a.jpg)"></div>',
            "<style>div {background: url('https://third.example/a.jpg')}</style>",
            '<img src="data:image/png;base64,AAAA">',
            '<style>@import "/other.css";</style>',
        ):
            with self.subTest(html=html):
                self.assertIn("external_resource", self.codes(html))

    def test_additional_resource_elements(self):
        elements = (
            ("script", "src"),
            ("iframe", "src"),
            ("frame", "src"),
            ("embed", "src"),
            ("object", "data"),
            ("object", "codebase"),
            ("object", "classid"),
            ("video", "src"),
            ("video", "poster"),
            ("audio", "src"),
            ("source", "src"),
            ("track", "src"),
            ("svg", "src"),
            ("svg", "href"),
            ("svg", "xlink:href"),
            ("form", "action"),
            ("input", "formaction"),
            ("button", "formaction"),
            ("image", "href"),
            ("use", "xlink:href"),
        )
        for tag, attribute in elements:
            for url in (
                "https://third.example/resource",
                "//third.example/resource",
                "data:text/plain,external",
            ):
                with self.subTest(tag=tag, attribute=attribute, url=url):
                    self.assertIn(
                        "external_resource",
                        self.codes(f'<{tag} {attribute}="{url}"></{tag}>'),
                    )
            with self.subTest(tag=tag, attribute=attribute, local=True):
                self.assertEqual(
                    self.codes(
                        f'<{tag} {attribute}="/local/resource"></{tag}>'
                    ),
                    set(),
                )

    def test_nested_and_multiple_resources(self):
        for html in (
            '<svg><image href="https://third.example/image.svg"/></svg>',
            '<svg><use xlink:href="//third.example/sprite.svg#icon"/></svg>',
            '<object archive="/local.jar https://third.example/remote.jar">'
            '</object>',
            '<iframe srcdoc="&lt;script src=&quot;https://third.example/a.js'
            '&quot;&gt;&lt;/script&gt;"></iframe>',
            '<script src="https://third.example/a.js" src="/local.js"></script>',
        ):
            with self.subTest(html=html):
                self.assertIn("external_resource", self.codes(html))

    def test_event_handlers(self):
        for tag in ("div", "script", "iframe", "img", "svg", "form", "a"):
            for attribute in ("onclick", "onload", "onerror", "oncustom"):
                with self.subTest(tag=tag, attribute=attribute):
                    self.assertIn(
                        "event_handler",
                        self.codes(
                            f'<{tag} {attribute}="alert(1)"></{tag}>'
                        ),
                    )
        self.assertIn(
            "event_handler",
            self.codes('<SVG ONLOAD="alert(1)"></SVG>'),
        )
        self.assertIn("event_handler", self.codes("<div onclick></div>"))

    def test_direct_amazon_links_regardless_of_class(self):
        for hostname in (
            "amazon.com", "www.amazon.com", "amazon.fr", "amazon.de",
            "amazon.co.uk", "smile.amazon.co.jp", "AMAZON.COM.",
            "amzn.to", "a.co", "www.amzn.to", "www.a.co",
        ):
            for prefix in ("https://", "http://", "//"):
                for classes in ("", ' class="tw-aff-btn"'):
                    with self.subTest(
                        hostname=hostname, prefix=prefix, classes=classes,
                    ):
                        self.assertIn(
                            "invalid_affiliate_button",
                            self.codes(
                                f'<a{classes} href="{prefix}{hostname}'
                                '/dp/B000000001">Price</a>'
                            ),
                        )
        self.assertIn(
            "invalid_affiliate_button",
            self.codes(
                '<a href="https://amazon.com/go/B000000001">Price</a>'
            ),
        )
        self.assertEqual(
            self.codes('<a href="/go/B000000001?l=en">Price</a>'),
            set(),
        )
        self.assertEqual(
            self.codes('<a href="https://example.org/article">Article</a>'),
            set(),
        )

    def test_noopener_and_category(self):
        self.assertIn(
            "missing_noopener",
            self.codes('<a target="_blank" href="/local" rel="nofollow">X</a>'),
        )
        self.assertIn("invalid_category", self.codes("", "Finance"))
        self.assertEqual(self.codes("", "Buying Guides"), set())


if __name__ == "__main__":
    unittest.main()
