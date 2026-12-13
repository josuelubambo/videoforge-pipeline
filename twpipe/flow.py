"""Offline research -> draft -> check -> export. Run with python3 -m twpipe.flow.

All generated state, including SQLite databases, remains under output_dir.
dry_run defaults to True. Both modes only export local draft artifacts.
Existing exported slugs are never overwritten with different input.

Check identity depends only on inputs. Its article and comparison snapshot are
persisted as an initial checkpoint, so recovery does not reread exported files.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import tempfile
from html import escape
from pathlib import Path
from xml.etree import ElementTree as ET

from .catalog import Catalog, canonical_json, validate_asin
from .dedup import find_duplicates
from .guard import ALLOWED_CATEGORIES, check_html
from .jobs import run_job

SECTIONS = (
    "Why it’s popular right now",
    "What it is and how it works",
    "What to look for",
    "Who it’s for",
    "FAQ",
    "Bottom line",
)
WP = "http://wordpress.org/export/1.2/"
CONTENT = "http://purl.org/rss/1.0/modules/content/"
ET.register_namespace("wp", WP)
ET.register_namespace("content", CONTENT)


class CheckFailed(ValueError):
    pass


def build_draft(title, products):
    parts = [
        '<!doctype html><html lang="en"><head><meta charset="utf-8">',
        f"<title>{escape(title)}</title></head><body>",
        f"<article><h1>{escape(title)}</h1>",
        '<p class="tw-disclosure"><em>Disclosure: This demo contains partner '
        'links.</em></p>',
    ]
    for section in SECTIONS:
        parts.extend([
            f"<h2>{escape(section)}</h2>",
            f"<p>PLACEHOLDER: editorial review required for "
            f"{escape(section)}.</p>",
        ])
    for product in products:
        asin = validate_asin(product["asin"])
        parts.extend([
            f"<h3>{escape(product['title'])}</h3>",
            "<p>PLACEHOLDER: verify product details and suitability.</p>",
            f'<a href="/go/{asin}?l=en" rel="sponsored nofollow noopener" '
            'target="_blank" class="tw-aff-btn">Check price on Amazon</a>',
        ])
    parts.append("</article></body></html>")
    return "\n".join(parts)


def _atomic_text(path, value):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent,
            prefix=".twpipe-", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(value)
        temporary.replace(path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def _wxr(article):
    root = ET.Element("rss", version="2.0")
    channel = ET.SubElement(root, "channel")
    ET.SubElement(channel, "title").text = "VideoForge offline drafts"
    ET.SubElement(channel, f"{{{WP}}}wxr_version").text = "1.2"
    item = ET.SubElement(channel, "item")
    ET.SubElement(item, "title").text = article["title"]
    ET.SubElement(item, f"{{{WP}}}post_name").text = article["slug"]
    ET.SubElement(item, f"{{{WP}}}post_type").text = "post"
    ET.SubElement(item, f"{{{WP}}}status").text = "draft"
    ET.SubElement(item, f"{{{CONTENT}}}encoded").text = article["html"]
    ET.SubElement(
        item, "category", domain="category", nicename=article["category"]
    ).text = article["category"]
    return ET.tostring(root, encoding="unicode", xml_declaration=True)


def _output_root(value):
    supplied = Path(value).absolute()
    if ".." in supplied.parts or ".git" in supplied.parts:
        raise ValueError("Forbidden output path")
    for path in (supplied, *supplied.parents):
        if path.is_symlink():
            raise ValueError("Symlink output paths are unsupported")
    supplied.mkdir(parents=True, exist_ok=True)
    return supplied.resolve()


def _owned_path(root, name):
    path = root / name
    if path.is_symlink():
        raise ValueError(f"Symlink output target: {name}")
    if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
        raise ValueError(f"Output target must be a regular, unlinked file: {name}")
    return path


def run_flow(
    csv_path, output_dir, *, title, slug, category,
    site_url="https://example.test", dry_run=True,
):
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug):
        raise ValueError("slug must contain lowercase words separated by hyphens")
    if category not in ALLOWED_CATEGORIES:
        raise ValueError("Unsupported category")
    if not isinstance(title, str) or not title.strip():
        raise ValueError("title must be nonempty")
    csv_text = Path(csv_path).read_text(encoding="utf-8-sig")
    root = _output_root(output_dir)
    db = _owned_path(root, "jobs.sqlite3")
    catalogue = _owned_path(root, "catalog.sqlite3")
    for base in ("jobs.sqlite3", "catalog.sqlite3"):
        for suffix in ("-journal", "-wal", "-shm"):
            _owned_path(root, base + suffix)
    html_path = _owned_path(root, slug + ".html")
    json_path = _owned_path(root, slug + ".json")
    wxr_path = _owned_path(root, slug + ".xml")
    evidence_path = _owned_path(root, slug + ".checks.json")
    payload = {
        "version": 2, "csv": csv_text, "title": title, "slug": slug,
        "category": category, "site_url": site_url, "dry_run": bool(dry_run),
    }
    fingerprint = hashlib.sha256(
        canonical_json(payload).encode("utf-8")
    ).hexdigest()

    def research(data, context):
        rows = list(csv.DictReader(io.StringIO(data["csv"])))
        if not rows:
            raise ValueError("Research CSV contains no products")
        for row in rows:
            if row.get("category") != data["category"]:
                raise ValueError("All input products must match article category")
        with Catalog(catalogue) as catalog:
            with catalog.connection:
                for row in rows:
                    catalog._product(row)
            selected = {row["asin"] for row in rows}
            products = [
                product for product in catalog.products()
                if product["asin"] in selected
            ]
        context.save_checkpoint({"imported_asins": sorted(selected)})
        return products

    products = run_job("research", payload, research, db, max_attempts=3)

    def draft(data, context):
        html = build_draft(title, data["products"])
        return {
            "slug": slug, "title": title, "category": category,
            "asins": [product["asin"] for product in data["products"]],
            "status": "draft", "html": html,
            "html_sha256": hashlib.sha256(html.encode("utf-8")).hexdigest(),
            "input_sha256": data["input"],
        }

    article = run_job(
        "draft", {"input": fingerprint, "products": products}, draft, db,
        max_attempts=3,
    )

    def check_snapshot():
        previous = []
        for path in sorted(root.glob("*.json")):
            _owned_path(root, path.name)
            if path.name.endswith(".checks.json"):
                continue
            item = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(item, dict) or "slug" not in item:
                continue
            if item.get("slug") == slug and item.get("input_sha256") == fingerprint:
                continue
            previous.append(item)
        with Catalog(catalogue) as catalog:
            exported_slugs = {item["slug"] for item in previous}
            for item in catalog.articles():
                if item["slug"] == slug and json_path.exists():
                    continue
                if item["slug"] not in exported_slugs:
                    previous.append(item)
        return {
            "article": article,
            "previous": previous,
            "site_url": site_url,
        }

    def check(data, context):
        snapshot = context.checkpoint
        candidate = snapshot["article"]
        previous = snapshot["previous"]
        if hashlib.sha256(
            candidate["html"].encode("utf-8")
        ).hexdigest() != data["html_sha256"]:
            raise ValueError("Check snapshot does not match draft input")
        errors = check_html(
            candidate["html"], snapshot["site_url"], data["category"],
        )
        candidate_index = len(previous)
        duplicates = [
            pair for pair in find_duplicates(previous + [candidate])
            if pair["right"] == candidate_index
        ]
        report = {"errors": errors, "duplicates": duplicates}
        _atomic_text(evidence_path, canonical_json(report) + "\n")
        if errors or duplicates:
            raise CheckFailed("Guard or dedup failed; see checks JSON")
        return report

    report = run_job(
        "check", {
            "csv": csv_text, "slug": slug, "title": title,
            "category": category, "html_sha256": article["html_sha256"],
        },
        check, db, max_attempts=3,
        initial_checkpoint=check_snapshot,
    )

    def export(data, context):
        candidate = data["article"]
        artifacts = {
            html_path: candidate["html"] + "\n",
            json_path: canonical_json(candidate) + "\n",
            wxr_path: _wxr(candidate) + "\n",
        }
        # Refuse overwrites; an interrupted export can replay identical files.
        for path, value in artifacts.items():
            _owned_path(root, path.name)
            if path.exists() and path.read_text(encoding="utf-8") != value:
                raise ValueError(f"Existing artifact differs: {path.name}")
        completed = set((context.checkpoint or {}).get("files", []))
        for path, value in artifacts.items():
            if not path.exists():
                _atomic_text(path, value)
            completed.add(path.name)
            context.save_checkpoint({"files": sorted(completed)})
        with Catalog(catalogue) as catalog:
            catalog.upsert_article(candidate)
        return {
            "status": "draft", "dry_run": bool(dry_run),
            "files": [path.name for path in artifacts],
        }

    exported = run_job(
        "export", {"article": article}, export, db, max_attempts=3,
    )
    return {"article": article, "checks": report, "export": exported}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv")
    parser.add_argument("output")
    parser.add_argument("--title", required=True)
    parser.add_argument("--slug", required=True)
    parser.add_argument("--category", required=True, choices=sorted(ALLOWED_CATEGORIES))
    parser.add_argument("--site-url", default="https://example.test")
    args = parser.parse_args(argv)
    result = run_flow(
        args.csv, args.output, title=args.title, slug=args.slug,
        category=args.category, site_url=args.site_url,
    )
    print(canonical_json(result["export"]))


if __name__ == "__main__":
    main()
