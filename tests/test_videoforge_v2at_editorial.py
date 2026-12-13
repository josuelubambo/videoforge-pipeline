"""V2a-t regression cases derived from owner request and review 22fac1c1.

Prepared in files mode: tests and real rendering have not been executed.
The eight complete pilot briefs were not supplied; the supplied verbatim
sentences are covered below. Full pilot validation remains UNKNOWN.
Independent review is required before closure.
"""
import unittest
from unittest.mock import patch

from twpipe.videoforge import short


class EditorialV2atTests(unittest.TestCase):
    def brief(self):
        return {
            "post_id": "editorial-v2at",
            "asin": "B012345678",
            "product_name": "Example Vessel",
            "source_text": (
                "Example Vessel keeps water cold. "
                "The sturdy handle makes carrying easy."
            ),
            "disclosure": "Disclosure: This demo contains partner links.",
            "hook": {"text": "Example Vessel keeps water cold.", "clip": "hook.mp4"},
            "beats": [
                {"text": "Example Vessel keeps water cold.", "image": "one.jpg"},
                {"text": "The sturdy handle makes carrying easy.", "image": "two.jpg"},
            ],
            "cta": {"text": "Read the full guide. Link in bio."},
        }

    def validate(self, brief):
        # Isolate editorial policy from visual layout and listening metadata.
        with patch.object(short.compose, "text_assets", return_value={}):
            with patch.object(short.subs, "validate_listening_approvals"):
                return short.validate_brief(brief)

    def test_quantity_negation_attacks(self):
        for text in ("not 5 kg", "-5 kg", "minus 5 kg", "no 40 oz"):
            with self.subTest(text=text):
                with self.assertRaisesRegex(ValueError, "Negation absent from source"):
                    short.validate_editorial(text, "The vessel holds 5 kg and 40 oz.")

    def test_all_negations_require_source_phrase(self):
        forms = (
            "not", "no", "never", "none", "nothing", "nobody", "neither",
            "nor", "without", "minus", "hardly", "barely", "cannot",
            "isn't", "isnt", "doesn’t", "doesnt", "can't", "cant",
            "won’t", "wont", "shouldn't", "shouldnt",
        )
        for form in forms:
            text = form + " sturdy handle carries water"
            with self.subTest(form=form):
                with self.assertRaisesRegex(ValueError, "Negation absent from source"):
                    short.validate_editorial(text, "A sturdy handle carries water.")
                short.validate_editorial(text, text)

    def test_negation_order_and_window(self):
        text = "No sturdy handle carries water."
        for source in (
            "No a b c d e f sturdy handle carries water.",
            "No. A sturdy handle carries water.",
        ):
            with self.subTest(source=source):
                with self.assertRaisesRegex(ValueError, "Negation absent from source"):
                    short.validate_editorial(text, source)
        short.validate_editorial(text, "No very sturdy handle easily carries water.")

    def test_typographic_apostrophe_equivalence(self):
        short.validate_editorial(
            "It isn’t noisy during use.", "It isn't noisy during use.",
        )

    def test_minus_signs(self):
        for sign in ("-", "−", "–"):
            with self.subTest(sign=sign):
                with self.assertRaisesRegex(ValueError, "Negation absent from source"):
                    short.validate_editorial(sign + "5 kg", sign + "5 kg")

    def test_inches_dimensions_and_aliases(self):
        for dimension in ("long", "wide", "tall", "deep", "thick", "high", "diameter"):
            text = "10 in " + dimension
            with self.subTest(dimension=dimension):
                self.assertEqual(short.quantity_pairs(text), {("10", "in")})
                with self.assertRaisesRegex(ValueError, "Quantity absent from source"):
                    short.validate_editorial(text, "It has 10 cups.")
                for source in ("10 inch", "10 inches", '10"'):
                    short.validate_editorial(text, source)

    def test_in_prepositions(self):
        for suffix in ("stock", "the cabinet", "a cabinet", "your cabinet", "under"):
            with self.subTest(suffix=suffix):
                self.assertEqual(short.quantity_pairs("10 in " + suffix), set())
        self.assertEqual(short.quantity_pairs("10 in."), {("10", "in")})

    def test_unaccented_french(self):
        words = (
            "un deux trois quatre cinq sept huit neuf dix vingt mille "
            "jamais gratuit prix etoile etoiles reduction"
        ).split()
        for word in words:
            with self.subTest(word=word):
                with self.assertRaisesRegex(ValueError, "English text required"):
                    short.validate_english(
                        {"product_name": "Example Vessel"}, [{"text": word}],
                    )
        short.validate_english(
            {"product_name": "Example Vessel"}, [{"text": "It holds six cups."}],
        )
        with self.assertRaisesRegex(ValueError, "English text required"):
            short.validate_english(
                {"product_name": "Example Vessel"}, [{"text": "six avec cups"}],
            )

    def test_product_english_exemption_requires_four_letters(self):
        short.validate_english({"product_name": "Etoiles"}, [{"text": "Etoiles"}])
        for word in ("Un", "Les", "Du"):
            with self.subTest(word=word):
                with self.assertRaisesRegex(ValueError, "English text required"):
                    short.validate_english(
                        {"product_name": word + " Bottle"}, [{"text": word}],
                    )

    def test_commercial_claims_even_when_sourced(self):
        claims = (
            "free", "half off", "10 percent", "ten percent", "10%",
            "10% capacity", "9.99", "9.95", "9.49", "9,99", "★",
            "stars", "star rating", "reduction", "on sale", "sale", "save",
            "savings", "cheap", "bargain", "cashback", "rebate", "clearance",
        )
        for text in claims:
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    short.validate_editorial(text, text)

    def test_free_whitelist_requires_exact_sourced_expression(self):
        for phrase in ("bpa free", "hands free", "mess free"):
            with self.subTest(phrase=phrase):
                short.validate_editorial(phrase, phrase)
                with self.assertRaises(ValueError):
                    short.validate_editorial(phrase, "A durable vessel.")
                with self.assertRaises(ValueError):
                    short.validate_editorial(phrase + " and free", phrase + " and free")
        short.validate_editorial("dishwasher safe", "dishwasher safe")
        with self.assertRaises(ValueError):
            short.validate_editorial("sugar free", "sugar free")

    def test_decimal_policy(self):
        for text in ("It measures 12.34 cm.", "It measures 12,34 cm."):
            with self.subTest(text=text):
                short.validate_editorial(text, text)
                with self.assertRaises(ValueError):
                    short.validate_editorial(text, "It measures 12 cm.")

    def test_compound_number_order(self):
        for text, source in (
            ("twenty five cups", "twenty cups and five cups"),
            ("one hundred cups", "one cup and hundred cups"),
            ("twenty five cups", "five twenty cups"),
        ):
            with self.subTest(text=text, source=source):
                with self.assertRaisesRegex(ValueError, "Number sequence absent"):
                    short.validate_editorial(text, source)
        for text in ("twenty five cups", "one hundred cups"):
            short.validate_editorial(text, text)

    def test_product_substitutions_exclude_claim_vocabulary(self):
        excluded = (
            "Five Star Free Sale Half Note None Never Without Minus "
            "Cannot Shouldnt Inches Grams Savings Price Reduction"
        )
        result = short.product_tokens({"product_name": excluded + " KovaDesk ClampPro"})
        self.assertEqual(result, {"kovadesk", "clamppro"})

    def test_hook_and_beats_must_be_grounded(self):
        for field, message in (
            ("hook", "Hook not grounded in source"),
            ("beat", "Beat not grounded in source"),
        ):
            for text in ("Purple dragons orbit distant galaxies.", "And the with."):
                brief = self.brief()
                segment = brief["hook"] if field == "hook" else brief["beats"][0]
                segment["text"] = text
                with self.subTest(field=field, text=text):
                    with self.assertRaisesRegex(ValueError, message):
                        self.validate(brief)

    def test_overlap_thresholds(self):
        for text, accepted in (
            ("Vessel water purple dragon galaxy", True),
            ("Vessel purple dragon galaxy planet", False),
        ):
            brief = self.brief()
            brief["hook"]["text"] = text
            if accepted:
                self.validate(brief)
            else:
                with self.assertRaisesRegex(ValueError, "Hook not grounded"):
                    self.validate(brief)
        for text, accepted in (
            ("Vessel water cold purple dragon", True),
            ("Vessel water purple dragon galaxy", False),
        ):
            brief = self.brief()
            brief["beats"][0]["text"] = text
            if accepted:
                self.validate(brief)
            else:
                with self.assertRaisesRegex(ValueError, "Beat not grounded"):
                    self.validate(brief)

    def test_cta_whitelist(self):
        for text in (
            "Read the full guide. Link in bio.",
            "Full guide in bio.",
            "See the full review. Link in bio.",
        ):
            brief = self.brief()
            brief["cta"]["text"] = text
            self.assertEqual(self.validate(brief), {"warnings": []})
        brief = self.brief()
        # V2a-u: no whitelist; a CTA is filtered like the hook and has no number.
        brief["cta"]["text"] = "Top 5 picks in bio."
        with self.assertRaises(ValueError):
            self.validate(brief)

    def test_commercial_checks_cover_every_spoken_field(self):
        for field in ("hook", "beat", "cta"):
            brief = self.brief()
            segment = (
                brief["beats"][0] if field == "beat" else brief[field]
            )
            segment["text"] = "Example Vessel is free."
            brief["source_text"] += " Example Vessel is free."
            with self.subTest(field=field):
                with self.assertRaises(ValueError):
                    self.validate(brief)

    def test_supplied_pilot_sentences(self):
        sentences = (
            "The 40 oz capacity means you can fill it in the morning and "
            "still have ice water at your desk well into the evening.",
            "It measures about 11 inches long and just under 6 inches wide, "
            "ideal for tight spaces.",
            "The glue board lasts up to 30 days. "
            "The trap uses no fan and is completely silent.",
            "It offers an advertised 60-second heating time and three "
            "different cup sizes, 8, 10, and 12 ounces.",
            "You simply lift out the liner and toss it.",
        )
        for sentence in sentences:
            brief = self.brief()
            brief["source_text"] += " " + sentence
            brief["beats"][0]["text"] = sentence
            with self.subTest(sentence=sentence):
                self.assertEqual(self.validate(brief), {"warnings": []})

    def test_supplied_stanley_render_text(self):
        brief = self.brief()
        brief["product_name"] = "KovaDesk ClampPro H2.0"
        brief["hook"]["text"] = "Is the KovaDesk ClampPro H2.0 worth the hype?"
        brief["beats"][0]["text"] = (
            "The 40 oz capacity means you can fill it in the morning and "
            "still have ice water at your desk well into the evening."
        )
        brief["source_text"] += (
            " " + brief["hook"]["text"] + " " + brief["beats"][0]["text"]
        )
        self.assertEqual(self.validate(brief), {"warnings": []})


if __name__ == "__main__":
    unittest.main()
