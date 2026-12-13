"""Contrôles locaux déterministes ; ils ne prouvent pas un test produit réel."""

from html.parser import HTMLParser
import re

from .content import DISCLOSURE
from .links import asin_from_link, is_amazon_url, require_whitelisted

PLACEHOLDER_RE = re.compile(
    r"\b(?:PLACEHOLDER|TODO|TBD|FIXME)\b|\{\{.*?\}\}|\[INSERT\b",
    re.IGNORECASE | re.DOTALL,
)
PRICE_RE = re.compile(
    r"(?:[$€£¥]\s*\d[\d.,]*"
    r"|\b(?:USD|EUR|GBP|CAD|AUD|JPY)\s*\d[\d.,]*"
    r"|\b\d[\d.,]*\s*(?:USD|EUR|GBP|CAD|AUD|JPY|dollars?|euros?)\b"
    r"|\b\d[\d.,]*\s*[$€£¥])",
    re.IGNORECASE,
)


class DocumentParser(HTMLParser):
    """Collecte liens, texte visible et attributs susceptibles de contenir un prix."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.anchors = []
        self.text = []
        self.attributes = []
        self.hidden_depth = 0
        self.unsafe_markup = False
        self.duplicate_attributes = False

    def handle_starttag(self, tag, attrs):
        if len(dict(attrs)) != len(attrs):
            self.duplicate_attributes = True
        self.attributes.extend(value for _, value in attrs if value)
        if tag in {"script", "style"}:
            self.hidden_depth += 1
        if tag in {"script", "iframe", "object", "embed", "form", "base"}:
            self.unsafe_markup = True
        for key, value in attrs:
            if key.startswith("on") or (
                key in {"href", "src"}
                and value
                and value.strip().lower().startswith(("javascript:", "data:"))
            ):
                self.unsafe_markup = True
        if tag == "a":
            self.anchors.append(dict(attrs))

    def handle_endtag(self, tag):
        if tag in {"script", "style"} and self.hidden_depth:
            self.hidden_depth -= 1

    def handle_data(self, data):
        if not self.hidden_depth:
            self.text.append(data)


def check_html(html, whitelist, min_length=600):
    """Renvoie erreurs et avertissements ; ready exige zéro erreur.

    La longueur compte le texte visible hors divulgation. Les contrôles de prix
    et de placeholders sont heuristiques : une revue humaine reste obligatoire.
    """
    if not isinstance(min_length, int) or min_length < 1:
        raise ValueError("min_length doit être un entier positif")
    whitelist = set(whitelist)
    for asin in whitelist:
        require_whitelisted(asin, whitelist)

    errors = []
    warnings = [
        "Une revue humaine des sources, des allégations et des droits reste requise.",
        "Les détections de prix et de placeholders sont heuristiques.",
        "Aucune preuve de test produit réel n'est établie par ce contrôle.",
    ]
    if not html.lstrip().startswith(DISCLOSURE):
        errors.append("disclosure_missing_at_start")

    parser = DocumentParser()
    parser.feed(html)
    parser.close()
    if parser.unsafe_markup:
        errors.append("unsafe_markup")
    if parser.duplicate_attributes:
        errors.append("duplicate_html_attributes")

    button_count = 0
    for index, anchor in enumerate(parser.anchors, 1):
        href = anchor.get("href") or ""
        rel = set((anchor.get("rel") or "").lower().split())
        classes = set((anchor.get("class") or "").split())
        button = "tw-aff-btn" in classes
        if button:
            button_count += 1
        direct_amazon = is_amazon_url(href)
        affiliate = (
            button
            or "sponsored" in rel
            or href.startswith("/go")
            or direct_amazon
        )
        if direct_amazon:
            errors.append(f"direct_amazon_link:{index}")
        if affiliate:
            try:
                asin = asin_from_link(href)
                require_whitelisted(asin, whitelist)
            except ValueError:
                errors.append(f"invalid_or_unapproved_affiliate_link:{index}")
            if "sponsored" not in rel:
                errors.append(f"missing_sponsored_rel:{index}")
        if button:
            if not {"nofollow", "noopener"}.issubset(rel):
                errors.append(f"incomplete_button_rel:{index}")
            if anchor.get("target") != "_blank":
                errors.append(f"missing_button_target:{index}")

    if not button_count:
        errors.append("affiliate_button_missing")
    visible = " ".join(" ".join(parser.text).split())
    scanned = visible + " " + " ".join(parser.attributes)
    if PLACEHOLDER_RE.search(html) or PLACEHOLDER_RE.search(scanned):
        errors.append("placeholder_remaining")
    if PRICE_RE.search(scanned):
        errors.append("hardcoded_price")
    from .content import DISCLOSURE_TEXT

    editorial_text = visible.removeprefix(DISCLOSURE_TEXT).strip()
    if len(editorial_text) < min_length:
        errors.append("content_too_short")
    return {
        "ready": not errors,
        "errors": errors,
        "warnings": warnings,
        "visible_length": len(editorial_text),
        "button_count": button_count,
    }


def run(context, dry_run=True):
    """Contrôle html avec whitelist et min_length facultatif, sans écriture."""
    return {
        **check_html(
            context["html"],
            context["whitelist"],
            context.get("min_length", 600),
        ),
        "dry_run": dry_run,
    }
