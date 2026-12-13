import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

from twpipe import chain, publish


class Interrupted(BaseException):
    pass


class ChainTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / "articles.jsonl"
        self.output = self.root / "output"
        self.asin = "B000000001"
        self.articles = [
            {
                "id": 1, "slug": "first", "title": "First",
                "categories": ["tech"],
                "asins": [self.asin, "invalid"],
                "content": (
                    '<h3>Source product</h3><a href="/go/B000000001">Go</a>'
                ),
            },
            {
                "id": 2, "slug": "second", "title": "Second",
                "categories": ["tech"], "asins": [self.asin],
                "content": '<a href="/go/B000000001?l=en">Other name</a>',
            },
            {
                "id": 3, "slug": "third", "title": "Third",
                "categories": ["tech"], "asins": ["B000000002"],
                "content": '<h3>Excluded</h3>',
            },
        ]
        self.write_source()

    def write_source(self):
        self.source.write_text(
            "".join(json.dumps(item) + "\n" for item in self.articles),
            encoding="utf-8",
        )

    def run_chain(self, **kwargs):
        return chain.run_chain(
            self.source, kwargs.pop("output", self.output),
            whitelist=[self.asin], **kwargs,
        )

    def artifacts(self, directory):
        return {
            path.name: path.read_bytes()
            for path in directory.iterdir()
            if path.suffix != ".sqlite"
        }

    def test_counts_and_provenance(self):
        report = self.run_chain()
        self.assertEqual(report["counts"], {
            "produit": 1, "recherche": 1, "contenu": 1, "qualite": 0,
            "liens": 0, "brouillon": 0, "mesures": 0,
        })
        self.assertEqual(len(report["rejections"]), 3)
        self.assertTrue(all(item["reason"] for item in report["rejections"]))
        product = json.loads(
            (self.output / "01-produit.json").read_text()
        )["products"][0]
        self.assertEqual(product["name"], "Source product")
        self.assertEqual(product["source_slug"], "first")
        self.assertEqual(len(product["citations"]), 2)
        research = json.loads(
            (self.output / "02-recherche.json").read_text()
        )
        self.assertTrue(research["products"][0]["multiple_articles"])
        def inspect(value):
            if isinstance(value, dict):
                self.assertFalse(
                    {"price", "prix", "reviews", "avis", "stock", "sales"}
                    & value.keys()
                )
                for child in value.values():
                    inspect(child)
            elif isinstance(value, list):
                for child in value:
                    inspect(child)
        inspect(product)
        drafts = (self.output / "03-contenu.json").read_text()
        self.assertIn("PLACEHOLDER", drafts)
        self.assertNotIn("amazon.", drafts)
        self.assertFalse(report["published"])

    def test_idempotence(self):
        self.run_chain()
        before = {
            path.name: path.read_bytes() for path in self.output.iterdir()
        }
        with patch.object(
            chain.content, "render_draft",
            side_effect=AssertionError("étape rejouée"),
        ):
            self.run_chain()
        self.assertEqual(before, {
            path.name: path.read_bytes() for path in self.output.iterdir()
        })
        with sqlite3.connect(self.output / "chain-jobs.sqlite") as db:
            rows = db.execute("SELECT attempts,status FROM jobs").fetchall()
        self.assertEqual(rows, [(1, "done")] * 7)

    def test_resume(self):
        def interrupt(step):
            if step == "qualite":
                raise Interrupted()
        with self.assertRaises(Interrupted):
            self.run_chain(after_step=interrupt)
        with patch.object(
            chain.quality, "check_html",
            side_effect=AssertionError("qualité rejouée"),
        ):
            self.run_chain()
        other = self.root / "other"
        self.run_chain(output=other)
        self.assertEqual(self.artifacts(self.output), self.artifacts(other))

    def test_input_change_refused_without_modification(self):
        self.run_chain()
        before = {
            path.name: path.read_bytes() for path in self.output.iterdir()
        }
        self.articles[0]["title"] = "Changed"
        self.write_source()
        with self.assertRaises(chain.InputChanged):
            self.run_chain()
        self.assertEqual(before, {
            path.name: path.read_bytes() for path in self.output.iterdir()
        })

    def test_wxr_contract(self):
        self.articles[0]["categories"] = ["home"]
        self.write_source()
        report = self.run_chain()
        checks = json.loads((self.output / "04-qualite.json").read_text())
        check = checks[0]
        self.assertIn("placeholder_remaining", check["quality"]["errors"])
        self.assertEqual(check["structure"], {"ready": True, "errors": []})
        self.assertTrue(check["publication"]["placeholders"])
        self.assertFalse(check["publication"]["ready_for_publication"])
        self.assertFalse(report["ready_for_publication"])
        self.assertEqual(report["quality"], checks)
        self.assertEqual(report["counts"]["brouillon"], 1)
        exported = json.loads(
            (self.output / "06-brouillon.json").read_text()
        )[0]
        self.assertEqual(exported["status"], "draft")
        self.assertFalse(exported["ready_for_publication"])
        wxr = (self.output / "06-brouillon.wxr").read_bytes()
        root = ET.fromstring(wxr)
        self.assertEqual(
            root.findtext(".//{http://wordpress.org/export/1.2/}status"),
            "draft",
        )
        self.assertIn(b"PLACEHOLDER", wxr)
        self.assertNotIn(b"amazon.", wxr)

    def test_category_mapping(self):
        expected = {
            "home": "Home",
            "beauty": "Beauty",
            "gadgets": "Gadgets",
            "buying-guides": "Buying Guides",
        }
        self.assertEqual(chain.CATEGORY_NAMES, expected)
        original_check = chain.guard.check_html
        for slug, category in expected.items():
            with self.subTest(slug=slug):
                self.articles[0]["categories"] = [slug]
                self.write_source()
                with patch.object(
                    chain.guard, "check_html", wraps=original_check,
                ) as checked:
                    report = self.run_chain(output=self.root / slug)
                self.assertEqual(checked.call_args.args[2], category)
                self.assertEqual(report["counts"]["brouillon"], 1)

    def test_unknown_category_is_rejected(self):
        self.articles[0]["categories"] = ["unknown-category"]
        self.write_source()
        report = self.run_chain()
        check = report["quality"][0]
        self.assertFalse(check["structure"]["ready"])
        self.assertIn(
            "invalid_category",
            [error["code"] for error in check["guard_errors"]],
        )
        self.assertEqual(report["counts"]["liens"], 0)
        self.assertEqual(report["counts"]["brouillon"], 0)

    def test_structural_errors_still_block_drafts(self):
        original_render = chain.content.render_draft
        cases = (
            ('<a href="https://amazon.com/dp/B000000001">Amazon</a>',
             "invalid_affiliate_button"),
            ('<img src="https://external.example/image.png">',
             "external_resource"),
        )
        self.articles[0]["categories"] = ["home"]
        self.write_source()
        for index, (extra, code) in enumerate(cases):
            with self.subTest(code=code):
                def render(*args, **kwargs):
                    return original_render(*args, **kwargs) + extra

                with patch.object(
                    chain.content, "render_draft", side_effect=render,
                ):
                    report = self.run_chain(
                        output=self.root / f"structural-{index}",
                    )
                check = report["quality"][0]
                self.assertFalse(check["structure"]["ready"])
                self.assertIn(
                    code, [error["code"] for error in check["guard_errors"]],
                )
                self.assertTrue(check["publication"]["placeholders"])
                self.assertFalse(check["publication"]["ready_for_publication"])
                self.assertEqual(report["counts"]["liens"], 0)
                self.assertEqual(report["counts"]["brouillon"], 0)

    def test_source_site_links(self):
        asin = "B00DEMO003"
        title = "Luxe Color Changing Foundation for Mature Skin"
        parser = chain.SourceParser()
        parser.feed(
            f'<h3>{title}</h3>'
            '<p><a href="https://media-demo.org/go/B00DEMO003?l=en" '
            'rel="sponsored nofollow noopener" class="tw-aff-btn">'
            'Check price on Amazon</a></p>'
        )
        parser.close()
        self.assertEqual(parser.names, {asin: title})

        accepted = (
            "/go/B00DEMO003",
            "/go/B00DEMO003?l=en",
            "http://media-demo.org/go/B00DEMO003",
            "https://www.media-demo.org/go/B00DEMO003",
            "https://MEDIA-DEMO.ORG/go/B00DEMO003",
            "https://media-demo.org:443/go/B00DEMO003",
            "http://media-demo.org:80/go/B00DEMO003",
        )
        rejected = (
            "https://evil.example/go/B00DEMO003",
            "https://example.test/go/B00DEMO003",
            "/go/B00DEMO003%2F",
            "/go/../B00DEMO003",
            "https://user@media-demo.org/go/B00DEMO003",
            "https://user:password@media-demo.org/go/B00DEMO003",
            "https://media-demo.org:8080/go/B00DEMO003",
            "https://media-demo.org:80/go/B00DEMO003",
            "https://media-demo.org:bad/go/B00DEMO003",
            "ftp://media-demo.org/go/B00DEMO003",
            "//media-demo.org/go/B00DEMO003",
            "/go/B00DEMO003#",
            "https://media-demo.org/go/B00DEMO003#section",
            "/go/B00DEMO003/extra",
            "https://media-demo.org.evil.example/go/B00DEMO003",
        )
        for href in accepted + rejected:
            with self.subTest(href=href):
                parser = chain.SourceParser()
                parser.feed(f'<a href="{href}">Source name</a>')
                parser.close()
                self.assertEqual(
                    parser.names,
                    {asin: "Source name"} if href in accepted else {},
                )

    def test_open_h3_uses_its_own_text(self):
        parser = chain.SourceParser()
        parser.feed(
            '<h3>Previous</h3>'
            '<h3><a href="/go/B000000001">Current</a> product</h3>'
            '<h3>Following</h3>'
        )
        parser.close()
        self.assertEqual(parser.names, {self.asin: "Current product"})
        parser = chain.SourceParser()
        parser.feed(
            '<h3>Previous</h3><h3><a href="/go/B000000001">Current</a>'
        )
        parser.close()
        self.assertEqual(parser.names, {self.asin: "Current"})

    def test_first_non_null_fields_are_selected_independently(self):
        articles = [
            {"asins": [self.asin], "content": "", "categories": None,
             "slug": "first"},
            {"asins": [self.asin],
             "content": '<a href="/go/B000000001">First name</a>',
             "categories": ["home"], "slug": None},
            {"asins": [self.asin],
             "content": '<a href="/go/B000000001">Later name</a>',
             "categories": ["beauty"], "slug": "later"},
        ]
        product = chain._products(
            articles, [self.asin], None,
        )["products"][0]
        self.assertEqual(product["name"], "First name")
        self.assertEqual(product["categories"], ["home"])
        self.assertEqual(product["source_slug"], "first")
        self.assertEqual(product["missing"], [])
        for article in articles:
            article["content"] = ""
            article["categories"] = None
            article["slug"] = None
        product = chain._products(
            articles, [self.asin], None,
        )["products"][0]
        self.assertIsNone(product["name"])
        self.assertIsNone(product["categories"])
        self.assertIsNone(product["source_slug"])

    def test_site_url_validation_and_output_provenance(self):
        for url in (
            "https://user@media-demo.org",
            "https://media-demo.org:443",
            "https://media-demo.org/path",
            "https://media-demo.org/",
            "https://media-demo.org#fragment",
            "https://media-demo.org#",
            "https://media-demo.org?query",
        ):
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    self.run_chain(site_url=url)
                self.assertFalse(self.output.exists())
        self.articles[0]["categories"] = ["home"]
        self.write_source()
        url = "https://custom.example"
        with patch.object(
            chain.guard, "check_html", wraps=chain.guard.check_html,
        ) as checked, patch.object(
            chain.publish, "render_wxr", wraps=chain.publish.render_wxr,
        ) as rendered:
            report = self.run_chain(site_url=url)
        self.assertEqual(checked.call_args.args[1], url)
        self.assertEqual(rendered.call_args.args[3], url)
        self.assertEqual(report["output_site_url"], url)
        self.assertEqual(report["inputs"]["site_url"], url)
        self.assertNotIn("example.test", chain._site_hosts(chain.SITE_URL))

    def test_publication_preserves_structural_errors(self):
        report = self.run_chain()
        check = report["quality"][0]
        self.assertTrue(check["errors"])
        self.assertTrue(check["publication"]["placeholders"])
        self.assertEqual(check["publication"]["reason"], check["errors"])

    def test_orphan_stage_json_refused_without_writes(self):
        for index, step in enumerate(chain.STEPS, 1):
            with self.subTest(step=step):
                output = self.root / f"orphan-{index}"
                output.mkdir()
                (output / f"{index:02d}-{step}.json").write_text("{}\n")
                before = self.artifacts(output)
                with self.assertRaises(chain.InputChanged):
                    self.run_chain(output=output)
                self.assertEqual(self.artifacts(output), before)
                self.assertFalse((output / "entrees.json").exists())
                self.assertFalse((output / "chain-jobs.sqlite").exists())

    def test_first_href_and_path_validation(self):
        cases = (
            ('href="/go/B000000001" href="https://evil.example/go/B000000002"',
             {self.asin: "Name"}),
            ('href="https://evil.example/go/B000000002" href="/go/B000000001"',
             {}),
            ('href href="/go/B000000001"', {}),
            ('href="/go/B000000001%2F"', {}),
            ('href="/go/../B000000001"', {}),
            ('href="https://MEDIA-DEMO.ORG/go/B000000001"',
             {self.asin: "Name"}),
        )
        for attrs, expected in cases:
            with self.subTest(attrs=attrs):
                parser = chain.SourceParser()
                parser.feed(f"<a {attrs}>Name</a>")
                parser.close()
                self.assertEqual(parser.names, expected)

    def test_configured_site_hosts(self):
        for kwargs in (
            {"site_url": "https://custom.example"},
            {"site_hosts": ["custom.example"]},
        ):
            with self.subTest(kwargs=kwargs):
                parser = chain.SourceParser(**kwargs)
                parser.feed(
                    '<a href="https://custom.example/go/B000000001">'
                    'Custom product</a>'
                )
                self.assertEqual(parser.names, {self.asin: "Custom product"})

    def test_absolute_link_reaches_product_stage(self):
        self.articles[0]["content"] = (
            '<h3>Absolute source product</h3>'
            '<a href="https://custom.example/go/B000000001?l=en">Go</a>'
        )
        self.write_source()
        self.run_chain(site_hosts=["custom.example"])
        product = json.loads(
            (self.output / "01-produit.json").read_text()
        )["products"][0]
        self.assertEqual(product["name"], "Absolute source product")
        with self.assertRaises(chain.InputChanged):
            self.run_chain(site_hosts=["other.example"])

    def test_missing_name_remains_null(self):
        self.articles[0]["content"] = ""
        self.articles[1]["content"] = ""
        self.write_source()
        report = self.run_chain()
        product = json.loads(
            (self.output / "01-produit.json").read_text()
        )["products"][0]
        self.assertIsNone(product["name"])
        self.assertIn("name", report["missing"][0]["fields"])

    def test_metrics(self):
        clicks = self.root / "clicks.csv"
        clicks.write_text(
            "id,asin,referer,ua,created_at\n"
            "1,B000000001,/first,test,2026-01-01T00:00:00\n",
            encoding="utf-8",
        )
        report = self.run_chain(clicks_path=clicks)
        self.assertEqual(report["metrics"]["line_count"], 1)
        self.assertEqual(report["counts"]["mesures"], 1)
        self.assertIn("ne sont pas des ventes", report["metrics"]["notice"])
        clicks.write_text(clicks.read_text() + "\n", encoding="utf-8")
        with self.assertRaises(chain.InputChanged):
            self.run_chain(clicks_path=clicks)

    def test_real_data(self):
        source = Path(os.environ.get(
            "TWPIPE_LOCAL_DATA",
            "data/articles.jsonl",
        ))
        try:
            if not source.is_file():
                self.skipTest("articles.jsonl local absent")
            source_text = source.read_text(encoding="utf-8-sig")
        except PermissionError:
            self.skipTest("articles.jsonl local inaccessible : permission refusée")
        whitelist = set()
        for line in source_text.splitlines():
            if not line.strip():
                continue
            article = json.loads(line)
            for asin in article.get("asins") or []:
                try:
                    whitelist.add(chain.links.validate_asin(asin))
                except ValueError:
                    pass
        report = chain.run_chain(
            source, self.output, whitelist=sorted(whitelist),
            limit=10, dry_run=True,
        )
        self.assertGreater(
            report["counts"]["brouillon"], 0,
            "Aucun brouillon exporté : consulter les rejets de qualité ; "
            "les PLACEHOLDER seuls ne doivent pas bloquer un brouillon.",
        )
