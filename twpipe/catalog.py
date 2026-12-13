"""Offline SQLite catalogue. Imports are atomic; conflicting titles are rejected.

Public API: Catalog(db), upsert_product(mapping), upsert_article(mapping),
products(), articles(), import_csv(path, table="products"), export_csv(...),
import_json(path), export_json(path). Import/export paths are supplied by callers.
No existing twpipe modules are required.
"""
from __future__ import annotations

import csv
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

ASIN_RE = re.compile(r"^[A-Z0-9]{10}$")
PRODUCT_FIELDS = (
    "asin", "title", "category", "source", "verified", "notes",
    "created_at", "updated_at",
)
ARTICLE_FIELDS = (
    "slug", "title", "asins", "status", "html_sha256", "created_at",
)


def now():
    return datetime.now(timezone.utc).isoformat()


def validate_asin(value):
    if not isinstance(value, str) or not ASIN_RE.fullmatch(value):
        raise ValueError(f"Invalid ASIN: {value!r}")
    return value


def canonical_json(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        allow_nan=False,
    )


class TitleConflict(ValueError):
    """An existing ASIN has a different title."""


class Catalog:
    def __init__(self, db):
        self.connection = sqlite3.connect(str(db))
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript("""
            CREATE TABLE IF NOT EXISTS products (
                asin TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                source TEXT NOT NULL,
                verified INTEGER NOT NULL CHECK (verified IN (0, 1)),
                notes TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS articles (
                slug TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                asins TEXT NOT NULL,
                status TEXT NOT NULL,
                html_sha256 TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
        """)

    def close(self):
        self.connection.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def _product(self, item):
        asin = validate_asin(item["asin"])
        title = item.get("title", "")
        if not isinstance(title, str) or not title.strip():
            raise ValueError("Product title must be nonempty")
        title = title.strip()
        existing = self.connection.execute(
            "SELECT * FROM products WHERE asin=?", (asin,)
        ).fetchone()
        if existing and existing["title"] != title:
            raise TitleConflict(f"Conflicting titles for ASIN {asin}")
        verified = item.get("verified", 0)
        if verified not in (0, 1, "0", "1"):
            raise ValueError("verified must be 0 or 1")
        stamp = now()
        values = {
            "asin": asin,
            "title": title,
            "category": str(item.get("category", "")),
            "source": str(item.get("source", "")),
            "verified": int(verified),
            "notes": str(item.get("notes", "")),
            "created_at": (
                existing["created_at"] if existing
                else item.get("created_at") or stamp
            ),
            "updated_at": item.get("updated_at") or stamp,
        }
        if existing and all(
            existing[key] == values[key]
            for key in PRODUCT_FIELDS
            if key != "updated_at"
        ):
            return
        self.connection.execute("""
            INSERT INTO products VALUES (
                :asin, :title, :category, :source, :verified,
                :notes, :created_at, :updated_at
            )
            ON CONFLICT(asin) DO UPDATE SET
                category=excluded.category, source=excluded.source,
                verified=excluded.verified, notes=excluded.notes,
                updated_at=excluded.updated_at
        """, values)

    def _article(self, item):
        slug = item.get("slug")
        title = item.get("title")
        if not isinstance(slug, str) or not slug.strip():
            raise ValueError("Article slug must be nonempty")
        if not isinstance(title, str) or not title.strip():
            raise ValueError("Article title must be nonempty")
        asins = item.get("asins", [])
        if isinstance(asins, str):
            asins = json.loads(asins)
        if not isinstance(asins, list):
            raise ValueError("asins must be a JSON array")
        asins = sorted({validate_asin(value) for value in asins})
        existing = self.connection.execute(
            "SELECT created_at FROM articles WHERE slug=?", (slug,)
        ).fetchone()
        self.connection.execute("""
            INSERT INTO articles VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(slug) DO UPDATE SET
                title=excluded.title, asins=excluded.asins,
                status=excluded.status, html_sha256=excluded.html_sha256
        """, (
            slug, title, canonical_json(asins), item.get("status", "draft"),
            item.get("html_sha256", ""),
            existing["created_at"] if existing
            else item.get("created_at") or now(),
        ))

    def upsert_product(self, item):
        with self.connection:
            self._product(item)

    def upsert_article(self, item):
        with self.connection:
            self._article(item)

    def products(self):
        return [
            dict(row) for row in self.connection.execute(
                "SELECT * FROM products ORDER BY asin"
            )
        ]

    def articles(self):
        result = []
        for row in self.connection.execute("SELECT * FROM articles ORDER BY slug"):
            item = dict(row)
            item["asins"] = json.loads(item["asins"])
            result.append(item)
        return result

    @staticmethod
    def _fields(table):
        if table == "products":
            return PRODUCT_FIELDS
        if table == "articles":
            return ARTICLE_FIELDS
        raise ValueError("table must be products or articles")

    def import_csv(self, path, table="products"):
        self._fields(table)
        with Path(path).open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        with self.connection:
            for item in rows:
                (self._product if table == "products" else self._article)(item)
        return len(rows)

    def export_csv(self, path, table="products"):
        fields = self._fields(table)
        rows = self.products() if table == "products" else self.articles()
        with Path(path).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            for row in rows:
                row = dict(row)
                if table == "articles":
                    row["asins"] = canonical_json(row["asins"])
                writer.writerow(row)

    def import_json(self, path):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Expected an object with products and articles arrays")
        for table in ("products", "articles"):
            if not isinstance(data.get(table, []), list):
                raise ValueError(f"{table} must be an array")
        with self.connection:
            for item in data.get("products", []):
                self._product(item)
            for item in data.get("articles", []):
                self._article(item)
        return sum(len(data.get(table, [])) for table in ("products", "articles"))

    def export_json(self, path):
        Path(path).write_text(
            canonical_json({
                "products": self.products(), "articles": self.articles(),
            }) + "\n",
            encoding="utf-8",
        )
