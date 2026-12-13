"""Liens internes et liste blanche ; aucune requête HTTP."""

from html.parser import HTMLParser
import re
from urllib.parse import urlsplit

ASIN_RE = re.compile(r"^[A-Z0-9]{10}$")
INTERNAL_LINK_RE = re.compile(r"/go/([A-Z0-9]{10})\?l=en")


def validate_asin(asin):
    """Renvoie l'ASIN inchangé ou lève ValueError ; aucune normalisation."""
    if not isinstance(asin, str) or ASIN_RE.fullmatch(asin) is None:
        raise ValueError(f"ASIN invalide : {asin!r}")
    return asin


def is_whitelisted(asin, whitelist):
    """Contrôle l'appartenance exacte à une liste blanche explicitement fournie."""
    validate_asin(asin)
    return asin in whitelist


def require_whitelisted(asin, whitelist):
    """Lève ValueError si l'ASIN est invalide ou non approuvé."""
    if not is_whitelisted(asin, whitelist):
        raise ValueError(f"ASIN absent de la liste blanche : {asin}")
    return asin


def internal_link(asin):
    """Construit exclusivement /go/<ASIN>?l=en."""
    return f"/go/{validate_asin(asin)}?l=en"


def asin_from_link(href):
    """Accepte uniquement la forme interne canonique, sans hôte ni fragment."""
    if not isinstance(href, str):
        raise ValueError("Lien absent")
    match = INTERNAL_LINK_RE.fullmatch(href)
    if match is None:
        raise ValueError(f"Lien affilié interne invalide : {href!r}")
    return validate_asin(match.group(1))


class AnchorParser(HTMLParser):
    """Collecte les attributs des balises a, après décodage des entités HTML."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.anchors = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "a":
            self.anchors.append(dict(attrs))


def extract_asins(html):
    """Extrait les ASIN des href /go/ canoniques ; ignore les liens mal formés."""
    parser = AnchorParser()
    parser.feed(html)
    result = set()
    for anchor in parser.anchors:
        try:
            result.add(asin_from_link(anchor.get("href")))
        except ValueError:
            pass
    return sorted(result)


def is_amazon_url(href):
    """Détecte les hôtes Amazon, y compris leurs sous-domaines et variantes pays."""
    try:
        parsed = urlsplit(href)
        host = (parsed.hostname or "").rstrip(".").lower()
    except ValueError:
        return False
    labels = host.split(".")
    return "amazon" in labels or host in {"amzn.to", "a.co"}


def run(context, dry_run=True):
    """Valide context['asin'] et sa liste blanche, puis construit le lien."""
    asin = require_whitelisted(context["asin"], context["whitelist"])
    return {"asin": asin, "link": internal_link(asin), "dry_run": dry_run}
