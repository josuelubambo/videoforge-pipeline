"""Chaîne locale persistante. Exécution : python3 -m twpipe.chain."""
from __future__ import annotations

import argparse
import hashlib
import json
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

from . import content, dedup, guard, links, metrics, publish, quality
from .catalog import canonical_json
from .flow import _atomic_text, _output_root, _owned_path
from .jobs import run_job

STEPS = (
    "produit", "recherche", "contenu", "qualite",
    "liens", "brouillon", "mesures",
)
SITE_URL = "https://media-demo.org"
SITE_HOSTS = ("media-demo.org", "www.media-demo.org")
CATEGORY_NAMES = {
    "home": "Home",
    "beauty": "Beauty",
    "gadgets": "Gadgets",
    "buying-guides": "Buying Guides",
}


def _site_hosts(site_url, site_hosts=()):
    """Normalise les hôtes autorisés, sans accepter de credentials ni de port."""
    hosts = set(SITE_HOSTS)
    try:
        parsed = urlsplit(site_url)
        invalid = (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname or not parsed.netloc
            or parsed.username is not None or parsed.password is not None
            or parsed.port is not None or parsed.path
            or parsed.query or parsed.fragment
            or "#" in site_url or "?" in site_url or "\\" in site_url
            or any(character.isspace() or ord(character) < 32
                   or ord(character) == 127 for character in site_url)
        )
    except ValueError as error:
        raise ValueError("URL de site invalide") from error
    if invalid:
        raise ValueError("URL de site invalide")
    hosts.add(parsed.hostname.lower())
    for host in site_hosts:
        parsed = urlsplit("//" + host)
        try:
            invalid = (
                not parsed.hostname or parsed.username is not None
                or parsed.password is not None or parsed.port is not None
                or parsed.path or parsed.query or parsed.fragment
                or "#" in host or "?" in host
                or any(character.isspace() for character in host)
            )
        except ValueError as error:
            raise ValueError("Hôte de site invalide") from error
        if invalid:
            raise ValueError("Hôte de site invalide")
        hosts.add(parsed.hostname.lower())
    return sorted(hosts)


class InputChanged(ValueError):
    pass


class SourceParser(HTMLParser):
    """Associe un lien au H3 ouvert, au H3 précédent ou au texte du lien."""

    def __init__(self, site_url=SITE_URL, site_hosts=()):
        super().__init__(convert_charrefs=True)
        self.site_hosts = set(_site_hosts(site_url, site_hosts))
        self.heading = None
        self.heading_parts = None
        self.heading_links = []
        self.anchor = None
        self.names = {}

    def handle_starttag(self, tag, attrs):
        if tag == "h3":
            self.heading = None
            self.heading_parts = []
            self.heading_links = []
        if tag == "a":
            href = next(
                (value for name, value in attrs if name == "href"), "",
            )
            self.anchor = (href, [])

    def handle_data(self, data):
        if self.heading_parts is not None:
            self.heading_parts.append(data)
        if self.anchor is not None:
            self.anchor[1].append(data)

    def handle_endtag(self, tag):
        if tag == "h3" and self.heading_parts is not None:
            self.heading = " ".join("".join(self.heading_parts).split()) or None
            self.heading_parts = None
            for asin, text in self.heading_links:
                self._remember(asin, self.heading or text)
            self.heading_links = []
        if tag == "a" and self.anchor is not None:
            href, parts = self.anchor
            self.anchor = None
            if (
                not isinstance(href, str) or "#" in href
                or "\\" in href
                or any(character.isspace() or ord(character) < 32
                       or ord(character) == 127 for character in href)
            ):
                return
            try:
                parsed = urlsplit(href)
                if parsed.scheme:
                    if (
                        parsed.scheme not in ("http", "https")
                        or not parsed.netloc
                        or parsed.hostname not in self.site_hosts
                        or parsed.username is not None
                        or parsed.password is not None
                        or parsed.port not in (
                            None, 80 if parsed.scheme == "http" else 443,
                        )
                    ):
                        return
                elif parsed.netloc or not href.startswith("/go/"):
                    return
            except ValueError:
                return
            path = parsed.path
            if path.startswith("/go/"):
                asin = path[4:]
                try:
                    links.validate_asin(asin)
                except ValueError:
                    return
                text = " ".join("".join(parts).split()) or None
                if self.heading_parts is not None:
                    self.heading_links.append((asin, text))
                else:
                    self._remember(asin, self.heading or text)

    def _remember(self, asin, name):
        if self.names.get(asin) is None:
            self.names[asin] = name

    def close(self):
        super().close()
        for asin, text in self.heading_links:
            self._remember(asin, text)
        self.heading_links = []


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _json(value):
    return canonical_json(value) + "\n"


def _store(root, name, value):
    path = _owned_path(root, name)
    encoded = value if isinstance(value, str) else _json(value)
    if path.exists():
        if path.read_bytes() != encoded.encode("utf-8"):
            raise ValueError(f"Artefact existant différent : {name}")
    else:
        _atomic_text(path, encoded)


def _products(articles, whitelist, limit, site_url=SITE_URL, site_hosts=()):
    selected = {}
    rejected = []
    for number, article in enumerate(articles, 1):
        if not isinstance(article, dict):
            rejected.append({"article": number, "reason": "article non objet"})
            continue
        parser = SourceParser(site_url, site_hosts)
        parser.feed(article.get("content") or "")
        parser.close()
        asins = article.get("asins") or []
        if not isinstance(asins, list):
            rejected.append({"article": number, "reason": "asins non liste"})
            continue
        for asin in asins:
            try:
                links.require_whitelisted(asin, whitelist)
            except ValueError as error:
                rejected.append({
                    "article": number, "asin": asin, "reason": str(error),
                })
                continue
            if asin not in selected:
                if limit is not None and len(selected) >= limit:
                    continue
                selected[asin] = {"asin": asin, "citations": []}
            citation = {
                "id": article.get("id"),
                "slug": article.get("slug"),
                "name": parser.names.get(asin),
                "categories": article.get("categories"),
            }
            if citation not in selected[asin]["citations"]:
                selected[asin]["citations"].append(citation)
    products = []
    for item in selected.values():
        for field, source in (
            ("name", "name"), ("categories", "categories"),
            ("source_slug", "slug"),
        ):
            item[field] = next(
                (citation[source] for citation in item["citations"]
                 if citation[source] is not None),
                None,
            )
        item["missing"] = [
            key for key in ("name", "categories", "source_slug")
            if item[key] is None
        ]
        products.append(item)
    return {"products": products, "rejections": rejected}


def run_chain(
    input_path, output_dir, *, whitelist, clicks_path=None,
    limit=None, dry_run=True, site_url=SITE_URL, after_step=None,
    site_hosts=(),
):
    """Exécute les jobs locaux ; after_step sert à simuler une interruption.

    Un contrôle négatif est un résultat de job réussi : il est conservé et
    bloque uniquement les étapes suivantes du produit concerné.
    """
    if limit is not None and (
        isinstance(limit, bool) or not isinstance(limit, int) or limit < 0
    ):
        raise ValueError("limit doit être un entier positif ou nul")
    site_hosts = _site_hosts(site_url, site_hosts)
    whitelist = sorted(set(whitelist))
    for asin in whitelist:
        links.validate_asin(asin)
    raw = Path(input_path).read_bytes()
    click_path = Path(clicks_path) if clicks_path is not None else None
    click_bytes = (
        click_path.read_bytes()
        if click_path is not None and click_path.exists() else None
    )
    identity = {
        "version": 3,
        "articles_sha256": _sha(raw),
        "clicks_sha256": _sha(click_bytes) if click_bytes is not None else None,
        "clicks_source": str(click_path) if click_path is not None else None,
        "whitelist": whitelist,
        "limit": limit,
        "dry_run": bool(dry_run),
        "site_url": site_url,
        "site_hosts": site_hosts,
    }
    fingerprint = _sha(canonical_json(identity).encode("utf-8"))
    root = _output_root(output_dir)
    manifest = _owned_path(root, "entrees.json")
    expected = {"sha256": fingerprint, "inputs": identity}
    if manifest.exists() and manifest.read_bytes() != _json(expected).encode():
        raise InputChanged("Entrées différentes pour ce dossier de sortie")
    # Refuse tout fichier inattendu avant de créer le manifeste.
    allowed = {
        "entrees.json", "chain-jobs.sqlite", "chain-jobs.sqlite-journal",
        "chain-jobs.sqlite-wal", "chain-jobs.sqlite-shm", "rapport.json",
        "06-brouillon.wxr",
    } | {f"{i:02d}-{step}.json" for i, step in enumerate(STEPS, 1)}
    for path in root.iterdir():
        if path.name not in allowed:
            raise ValueError(f"Dossier non réservé à la chaîne : {path.name}")
        _owned_path(root, path.name)
    if not manifest.exists() and any(
        _owned_path(root, f"{index:02d}-{step}.json").exists()
        for index, step in enumerate(STEPS, 1)
    ):
        raise InputChanged("JSON d'étape présents sans entrees.json")
    _store(root, "entrees.json", expected)
    db = _owned_path(root, "chain-jobs.sqlite")
    for suffix in ("-journal", "-wal", "-shm"):
        _owned_path(root, "chain-jobs.sqlite" + suffix)

    articles = [
        json.loads(line)
        for line in raw.decode("utf-8-sig").splitlines() if line.strip()
    ]

    def stage(index, payload, handler):
        name = STEPS[index - 1]
        result = run_job(
            "chain:" + name,
            {"input": fingerprint, "data": payload},
            lambda data, context: handler(data["data"]),
            db,
        )
        _store(root, f"{index:02d}-{name}.json", result)
        if after_step is not None:
            after_step(name)
        return result

    product_result = stage(
        1, articles,
        lambda data: _products(data, whitelist, limit, site_url, site_hosts),
    )
    products = product_result["products"]

    def research(data):
        # La comparaison concerne les articles source, sans suppression.
        candidates = [
            {
                "slug": article.get("slug") or "",
                "title": article.get("title") or "",
                "html": article.get("content") or "",
                "asins": [
                    asin for asin in (article.get("asins") or [])
                    if isinstance(asin, str) and links.ASIN_RE.fullmatch(asin)
                ],
            }
            for article in articles if isinstance(article, dict)
        ]
        return {
            "products": [
                {**item, "multiple_articles": len(item["citations"]) > 1}
                for item in data
            ],
            "near_duplicates": dedup.find_duplicates(candidates),
        }

    research_result = stage(2, products, research)

    def draft(data):
        result = []
        for item in data["products"]:
            if item["name"] is None:
                result.append({
                    "asin": item["asin"], "html": None,
                    "reason": "nom source absent",
                })
            else:
                result.append({
                    "asin": item["asin"],
                    "html": content.render_draft(
                        [{"asin": item["asin"], "title": item["name"]}],
                        whitelist,
                    ),
                })
        return result

    drafts = stage(3, research_result, draft)

    def checks(data):
        result = []
        by_asin = {item["asin"]: item for item in products}
        for item in data:
            errors = []
            quality_report = None
            guard_errors = []
            if item["html"] is None:
                errors.append(item["reason"])
            else:
                quality_report = quality.check_html(item["html"], whitelist)
                errors.extend(
                    error for error in quality_report["errors"]
                    if error != "placeholder_remaining"
                )
                categories = by_asin[item["asin"]]["categories"]
                category = (
                    categories[0]
                    if isinstance(categories, list) and categories else categories
                )
                if not isinstance(category, str):
                    guard_errors = ["catégorie source absente ou non textuelle"]
                else:
                    guard_errors = guard.check_html(
                        item["html"], site_url,
                        CATEGORY_NAMES.get(category, category),
                    )
                errors.extend(guard_errors)
            placeholders = [
                match.group(0)
                for match in quality.PLACEHOLDER_RE.finditer(item["html"] or "")
            ]
            result.append({
                "asin": item["asin"], "ready": not errors,
                "errors": errors, "quality": quality_report,
                "guard_errors": guard_errors,
                "structure": {"ready": not errors, "errors": errors},
                "publication": {
                    "ready_for_publication": False,
                    "placeholders": placeholders,
                    "reason": (
                        errors if errors else (
                            "placeholder_remaining" if placeholders
                            else "revue humaine requise ; publication désactivée"
                        )
                    ),
                },
            })
        return result

    checked = stage(4, drafts, checks)
    ready = {item["asin"] for item in checked if item["ready"]}

    def approved_links(data):
        return [
            {
                "asin": item["asin"],
                "link": links.internal_link(
                    links.require_whitelisted(item["asin"], whitelist)
                ),
            }
            for item in data if item["asin"] in ready
        ]

    linked = stage(5, products, approved_links)

    def export(data):
        permitted = {item["asin"] for item in data}
        exports = []
        for item in drafts:
            if item["asin"] not in permitted:
                continue
            product = next(p for p in products if p["asin"] == item["asin"])
            wxr = publish.render_wxr(
                product["name"], "produit-" + item["asin"].lower(),
                item["html"], site_url, "1970-01-01 00:00:00",
            )
            exports.append({
                "asin": item["asin"], "status": "draft",
                "ready_for_publication": False,
                "wxr": wxr.decode("utf-8"),
            })
        return exports

    exported = stage(6, linked, export)
    # Un WXR contient un seul document XML. Zéro produit validé : aucun WXR.
    # Les WXR individuels restent dans le fichier JSON de l'étape.
    if len(exported) == 1:
        _store(root, "06-brouillon.wxr", exported[0]["wxr"] + "\n")

    def measure(data):
        result = {
            "source": identity["clicks_source"],
            "line_count": 0,
            "notice": "Les clics de test ne sont pas des ventes.",
            "aggregates": None,
        }
        if click_bytes is None:
            result["reason"] = "export local absent"
        else:
            # Vérifie que la source est toujours celle de l'empreinte.
            if _sha(click_path.read_bytes()) != identity["clicks_sha256"]:
                raise InputChanged("Export de clics modifié pendant le run")
            aggregate = metrics.aggregate(click_path, site_url)
            result["aggregates"] = aggregate
            result["line_count"] = aggregate["total_clicks"]
        return result

    measured = stage(7, {}, measure)
    rejections = list(product_result["rejections"])
    rejections.extend(
        {"asin": item["asin"], "stage": "qualite", "reason": item["errors"]}
        for item in checked if not item["ready"]
    )
    report = {
        "input_sha256": fingerprint,
        "output_site_url": site_url,
        "inputs": identity,
        "dry_run": bool(dry_run),
        "published": False,
        "ready_for_publication": False,
        "quality": checked,
        "counts": {
            "produit": len(products),
            "recherche": len(research_result["products"]),
            "contenu": sum(item["html"] is not None for item in drafts),
            "qualite": len(ready),
            "liens": len(linked),
            "brouillon": len(exported),
            "mesures": measured["line_count"],
        },
        "rejections": rejections,
        "missing": [
            {"asin": item["asin"], "fields": item["missing"]}
            for item in products if item["missing"]
        ],
        "metrics": measured,
    }
    _store(root, "rapport.json", report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--whitelist", required=True)
    parser.add_argument("--clicks")
    parser.add_argument("--site-url", default=SITE_URL)
    parser.add_argument("--site-host", action="append", default=[])
    parser.add_argument("--limit", type=int)
    parser.add_argument(
        "--dry-run", action=argparse.BooleanOptionalAction, default=True,
    )
    args = parser.parse_args(argv)
    whitelist = [
        line.strip()
        for line in Path(args.whitelist).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    print(canonical_json(run_chain(
        args.input, args.output, whitelist=whitelist, clicks_path=args.clicks,
        limit=args.limit, dry_run=args.dry_run, site_hosts=args.site_host,
        site_url=args.site_url,
    )))


if __name__ == "__main__":
    main()
