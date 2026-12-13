from pathlib import Path
import unittest

from twpipe.research import ManualCsvSource, ProductSource, run

DATA = Path(__file__).parent / "data"


class ResearchTests(unittest.TestCase):
    def test_local_source(self):
        result = run({"csv_path": DATA / "products.csv"})
        self.assertEqual(result["count"], 2)
        self.assertEqual(result["products"][0]["asin"], "B012345678")
        self.assertTrue(result["dry_run"])

    def test_invalid_asin(self):
        with self.assertRaises(ValueError):
            ManualCsvSource(DATA / "invalid_products.csv").read_products()

    def test_abstract_interface(self):
        with self.assertRaises(TypeError):
            ProductSource()

    def test_no_remote_source(self):
        with self.assertRaises(NotImplementedError):
            ManualCsvSource(DATA / "products.csv").fetch_remote()


if __name__ == "__main__":
    unittest.main()
