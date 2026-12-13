"""V2a-n regressions without media executables; execution remains unverified."""
import ast
import copy
import inspect
import json
from pathlib import Path
import tempfile
import textwrap
import unittest
from unittest.mock import patch

from twpipe.videoforge import qa, short, subs


def brief_fixture():
    return {
        "post_id": "v2an",
        "asin": "B012345678",
        "product_name": "Acme Bottle",
        "source_text": "Acme Bottle holds 40 oz. Carry water every day.",
        "disclosure": "Disclosure: This demo contains partner links.",
        "hook": {"text": "Acme Bottle", "clip": "hook.mp4"},
        "beats": [
            {"text": "Holds 40 oz.", "image": "first.jpg"},
            {"text": "Carry water.", "image": "second.jpg"},
        ],
        "cta": {"text": "See Acme Bottle"},
    }


class EditorialTests(unittest.TestCase):
    def test_english_fixture(self):
        short.validate_brief(brief_fixture())

    def test_french_words_and_accents_in_each_text(self):
        for field in ("hook", "beat", "cta"):
            for value in ("le", "la", "les", "une", "des", "est", "avec",
                          "café", "déjà", "garçon", "coût"):
                brief = brief_fixture()
                if field == "beat":
                    brief["beats"][0]["text"] = value
                elif field in ("hook", "cta"):
                    brief[field]["text"] = value
                else:
                    brief[field] += " " + value
                with self.subTest(field=field, value=value):
                    with self.assertRaisesRegex(ValueError, "^English text required$"):
                        short.validate_brief(brief)

    def test_product_name_exemption(self):
        brief = brief_fixture()
        brief["product_name"] = "Le Café Bottle"
        brief["source_text"] = "Le Café Bottle holds 40 oz. Carry water."
        brief["hook"]["text"] = "Le Café Bottle"
        brief["cta"]["text"] = "See Le Café Bottle"
        short.validate_brief(brief)

    def test_isolated_words_only(self):
        brief = brief_fixture()
        brief["source_text"] += " Durable leather lasts."
        short.validate_brief(brief)

    def test_number_vocabulary(self):
        french = {
            "zéro", "un", "une", "deux", "trois", "quatre", "cinq",
            "sept", "huit", "neuf", "dix", "onze", "douze", "treize",
            "quatorze", "quinze", "seize", "vingt", "trente", "quarante",
            "cinquante", "soixante", "septante", "huitante", "octante",
            "nonante", "cent", "cents", "mille", "milliard", "gramme", "kilo",
        }
        self.assertFalse(french & short.NUMBER_WORDS)
        self.assertTrue({
            "million", "millions", "billion", "billions", "thousand",
            "hundred", "dozen", "half", "double", "triple", "twice",
        } <= short.NUMBER_WORDS)
        # "six" is also an English cardinal.
        self.assertIn("six", short.NUMBER_WORDS)

    def test_inches_and_stock(self):
        for text in ("20 in stock", "20 in storage", "20 in\nstock"):
            self.assertEqual(short.quantity_pairs(text), set())
        for text in ("20 in", "20 in,", "20 in.", "20 in. wide",
                     "20 inch wide", "20 inches wide", '20"'):
            with self.subTest(text=text):
                self.assertEqual(short.quantity_pairs(text), {("20", "in")})
        self.assertEqual(short.quantity_pairs("40 oz"), {("40", "oz")})

    def test_reverse_glued_prices(self):
        for text in ("dollars20", "bucks20", "euros20",
                     "DOLLARS20", "bucks20.50", "euros20,50"):
            with self.subTest(text=text):
                with self.assertRaisesRegex(ValueError, "Price"):
                    short.validate_editorial(text, text)


class AlignmentTests(unittest.TestCase):
    def test_product_words_only(self):
        brief = brief_fixture()
        brief["product_name"] = "ACME H2O Go Bottle’s"
        self.assertEqual(short.product_tokens(brief), {"acme", "bottle's"})

    def test_timestamp_mapping_receives_product_words(self):
        brief = brief_fixture()
        text = " ".join(segment["text"] for segment in [
            brief["hook"], *brief["beats"], brief["cta"],
        ])
        observations = [
            {"word": word, "start": index * .2, "end": index * .2 + .15}
            for index, word in enumerate(subs.tokens(text))
        ]
        with patch.object(subs, "validate_mapping", wraps=subs.validate_mapping) as checked:
            coverage, _, _ = qa.timestamp_checks(brief, observations, [])
        self.assertEqual(coverage, 1)
        self.assertEqual(
            checked.call_args.kwargs["allowed_substitutions"],
            {"acme", "bottle"},
        )

    def test_wav_alignment_wiring(self):
        tree = ast.parse(textwrap.dedent(inspect.getsource(short.render_short)))
        calls = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "subs"
            and node.func.attr == "align"
        ]
        self.assertEqual(len(calls), 1)
        arguments = {
            argument.arg: argument.value for argument in calls[0].keywords
        }
        expression = arguments["allowed_substitutions"]
        self.assertIsInstance(expression, ast.Call)
        self.assertEqual(expression.func.id, "product_tokens")
        self.assertEqual(expression.args[0].id, "brief")


class OutputIntegrityTests(unittest.TestCase):
    def test_non_object_qa_returns_cli_code_two(self):
        for value in (None, [], "ok", 1, True):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                brief_path = root / "brief.json"
                brief_path.write_text(json.dumps(brief_fixture()))
                output = root / "output"
                output.mkdir()
                (output / "manifest.json").write_text(json.dumps({
                    "input_sha256": "current", "qa": value,
                }))
                with patch.object(short.compose, "resolve_font", return_value=root / "font"), \
                     patch.object(short.provenance, "collect", return_value=[]), \
                     patch.object(short.provenance, "fingerprint", return_value="current"), \
                     patch("sys.stderr") as errors:
                    code = short.main([str(brief_path), str(output)])
                self.assertEqual(code, 2)
                self.assertIn(
                    "Existing output integrity failure",
                    "".join(str(call.args[0]) for call in errors.write.call_args_list),
                )

    def test_input_identity_reread_under_lock_before_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            brief_path = root / "brief.json"
            brief_path.write_text(json.dumps(brief_fixture()))
            output = root / "output"
            output.mkdir()
            state = output / "input.json"
            state.write_text(json.dumps({"input_sha256": "current"}))

            def acquire(*args):
                state.write_text(json.dumps({"input_sha256": "concurrent"}))

            with patch.object(short.compose, "resolve_font", return_value=root / "font"), \
                 patch.object(short.provenance, "collect", return_value=[]), \
                 patch.object(short.provenance, "fingerprint", return_value="current"), \
                 patch.object(short, "executable", return_value="/unused"), \
                 patch("fcntl.flock", side_effect=acquire), \
                 patch.object(short, "atomic_json") as write, \
                 patch.object(short.voice, "synthesize") as synthesize:
                with self.assertRaisesRegex(ValueError, "^brief_different$"):
                    short.render_short(
                        brief_path, output, execute=True, technical_demo=True, models=root,
                    )
            write.assert_not_called()
            synthesize.assert_not_called()
            self.assertEqual(
                json.loads(state.read_text())["input_sha256"], "concurrent",
            )


if __name__ == "__main__":
    unittest.main()
