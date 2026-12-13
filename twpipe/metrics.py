"""Agrégation d'un export local de wp_tw_clicks, sans restitution d'IP ni UA."""

from collections import Counter
import csv
from datetime import datetime
from pathlib import Path
import re
from urllib.parse import urlsplit

from .links import validate_asin

FIELDS = ("id", "asin", "referer", "ua", "created_at")
# Noms de chemins d'articles acceptés. Les autres deviennent un groupe opaque.
ARTICLE_PATH = re.compile(r"/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]*/?")


def article_key(referer, site_url):
    """Conserve seulement un chemin du même site, sans requête ni fragment.

    Les référents externes, mal formés ou contenant des caractères non attendus
    sont agrégés dans un groupe constant, sans exposer leur valeur.
    """
    try:
        ref = urlsplit(referer)
        site = urlsplit(site_url)
        if ref.username or ref.password:
            return "(unknown_or_external)"
        if ref.scheme or ref.netloc:
            if (
                ref.scheme not in {"http", "https"}
                or ref.hostname != site.hostname
                or ref.port != site.port
            ):
                return "(unknown_or_external)"
        elif not referer.startswith("/") or referer.startswith("//"):
            return "(unknown_or_external)"
        path = ref.path or "/"
        if ARTICLE_PATH.fullmatch(path) is None:
            return "(unknown_or_external)"
        return path
    except ValueError:
        return "(unknown_or_external)"


def aggregate(path, site_url):
    """Compte les lignes par ASIN, jour tel qu'exporté et chemin d'article.

    Exige exactement les colonnes documentées : une colonne IP supplémentaire
    est refusée. id et ua ne sont ni conservés ni retournés. Les chemins
    d'articles sont supposés publics ; revoir l'export avant ingestion.
    """
    by_asin = Counter()
    by_day = Counter()
    by_article = Counter()
    total = 0
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != list(FIELDS):
            raise ValueError(
                "Export attendu : id,asin,referer,ua,created_at ; aucune colonne IP"
            )
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"Ligne CSV mal formée : {reader.line_num}")
            asin = validate_asin(row["asin"])
            try:
                day = datetime.fromisoformat(row["created_at"]).date().isoformat()
            except ValueError:
                raise ValueError(
                    f"Date invalide à la ligne {reader.line_num}"
                ) from None
            by_asin[asin] += 1
            by_day[day] += 1
            by_article[article_key(row["referer"], site_url)] += 1
            total += 1
    return {
        "total_clicks": total,
        "by_asin": dict(sorted(by_asin.items())),
        "by_day": dict(sorted(by_day.items())),
        "by_article": dict(sorted(by_article.items())),
    }


def run(context, dry_run=True):
    """Lit clicks_csv et config.site_url ; renvoie uniquement des agrégats."""
    return {
        **aggregate(context["clicks_csv"], context["config"]["site_url"]),
        "dry_run": dry_run,
    }
