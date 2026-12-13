"""Gabarit de brouillon ; aucun avis, résultat de test ou prix inventé."""

from html import escape

from .links import internal_link, require_whitelisted

DISCLOSURE_TEXT = (
    "Disclosure: This demo contains partner links."
)
DISCLOSURE = (
    '<p class="tw-disclosure"><em>'
    + DISCLOSURE_TEXT
    + "</em></p>"
)
SECTIONS = (
    "Why it’s popular right now",
    "What it is and how it works",
    "What to look for",
    "Who it’s for",
    "FAQ",
    "Bottom line",
)


def render_draft(products, whitelist):
    """Rend la structure demandée avec des placeholders éditoriaux explicites."""
    if not products:
        raise ValueError("Au moins un produit est requis")
    parts = [DISCLOSURE]
    for section in SECTIONS:
        parts.append(f"<h2>{escape(section)}</h2>")
        parts.append(
            "<p>PLACEHOLDER: Human or agent must write this section using "
            "verified sources. Do not claim hands-on testing or give an "
            "untested product review. Record evidence and remaining unknowns.</p>"
        )
    for product in products:
        asin = require_whitelisted(product["asin"], whitelist)
        title = product.get("title")
        if not isinstance(title, str) or not title.strip():
            raise ValueError("Titre produit obligatoire")
        parts.append(f"<h3>{escape(title)}</h3>")
        parts.append(
            f'<p><a href="{internal_link(asin)}" '
            'rel="sponsored nofollow noopener" target="_blank" '
            'class="tw-aff-btn">Check price on Amazon</a></p>'
        )
    return "\n".join(parts) + "\n"


def run(context, dry_run=True):
    """Génère du HTML en mémoire depuis products et whitelist ; aucun fichier."""
    return {
        "html": render_draft(context["products"], context["whitelist"]),
        "status": "draft_requires_editorial_work",
        "dry_run": dry_run,
    }
