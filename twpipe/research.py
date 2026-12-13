"""Import manuel de produits candidats ; aucune recherche réseau."""

from abc import ABC, abstractmethod
import csv
from pathlib import Path

from .links import validate_asin

FIELDS = ("asin", "title", "category", "notes")


class ProductSource(ABC):
    """Interface d'une source de candidats, sans promesse de test produit."""

    @abstractmethod
    def read_products(self):
        """Renvoie une liste de dictionnaires asin/title/category/notes."""
        raise NotImplementedError

    def fetch_remote(self):
        """Point d'extension réservé ; aucune source réseau n'est livrée."""
        raise NotImplementedError("Source réseau absente et désactivée")


class ManualCsvSource(ProductSource):
    """Lit exclusivement un fichier CSV local UTF-8."""

    def __init__(self, path):
        self.path = Path(path)

    def read_products(self):
        """Valide les colonnes, ASIN, titres et doublons avant import."""
        products = []
        seen = set()
        with self.path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if reader.fieldnames != list(FIELDS):
                raise ValueError(f"Colonnes attendues : {','.join(FIELDS)}")
            for row in reader:
                if None in row or any(value is None for value in row.values()):
                    raise ValueError(f"Ligne CSV mal formée : {reader.line_num}")
                asin = validate_asin(row["asin"])
                if asin in seen:
                    raise ValueError(f"ASIN dupliqué : {asin}")
                if not row["title"].strip() or not row["category"].strip():
                    raise ValueError("Titre et catégorie obligatoires")
                seen.add(asin)
                products.append({key: row[key].strip() for key in FIELDS})
        return products


def run(context, dry_run=True):
    """Lit context['csv_path'] et rend des candidats, sans écriture ni test."""
    products = ManualCsvSource(context["csv_path"]).read_products()
    return {
        "products": products,
        "count": len(products),
        "dry_run": dry_run,
        "status": "candidates_require_human_review",
    }
