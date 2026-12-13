import tempfile
import unittest
from pathlib import Path

from twpipe.catalog import Catalog, TitleConflict


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "tests/data/v2"
        self.root.mkdir(parents=True)

    def test_round_trips_and_idempotence(self):
        with Catalog(self.root / "first.sqlite3") as catalog:
            product = {
                "asin": "B000000001", "title": "Lamp, warm",
                "category": "Home", "verified": 1, "notes": "Line 1\nLine 2",
            }
            catalog.upsert_product(product)
            first = catalog.products()
            catalog.upsert_product(product)
            self.assertEqual(first, catalog.products())
            catalog.upsert_article({
                "slug": "warm-lamp", "title": "Warm lamp",
                "asins": ["B000000001"], "status": "draft",
                "html_sha256": "abc",
            })
            expected_articles = catalog.articles()
            catalog.export_json(self.root / "catalog.json")
            catalog.export_csv(self.root / "products.csv")
            catalog.export_csv(self.root / "articles.csv", "articles")
        with Catalog(self.root / "json.sqlite3") as catalog:
            self.assertEqual(catalog.import_json(self.root / "catalog.json"), 2)
            self.assertEqual(catalog.products(), first)
            self.assertEqual(catalog.articles(), expected_articles)
        with Catalog(self.root / "csv.sqlite3") as catalog:
            catalog.import_csv(self.root / "products.csv")
            catalog.import_csv(self.root / "articles.csv", "articles")
            self.assertEqual(catalog.products(), first)
            self.assertEqual(catalog.articles(), expected_articles)

    def test_invalid_asin_and_conflicting_batch_are_rejected(self):
        with Catalog(self.root / "catalog.sqlite3") as catalog:
            for asin in ("bad", "b000000001", "B000000001\n"):
                with self.assertRaises(ValueError):
                    catalog.upsert_product({"asin": asin, "title": "Lamp"})
            path = self.root / "conflict.csv"
            path.write_text(
                "asin,title\nB000000001,Lamp\nB000000001,Other lamp\n",
                encoding="utf-8",
            )
            with self.assertRaises(TitleConflict):
                catalog.import_csv(path)
            self.assertEqual(catalog.products(), [])
            catalog.upsert_product({"asin": "B000000001", "title": "Lamp"})
            with self.assertRaises(TitleConflict):
                catalog.upsert_product({
                    "asin": "B000000001", "title": "Different",
                })
            self.assertEqual(catalog.products()[0]["title"], "Lamp")


if __name__ == "__main__":
    unittest.main()
