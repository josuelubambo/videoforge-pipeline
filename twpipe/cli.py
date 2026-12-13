"""CLI locale ; seules les préparations avec --write écrivent des fichiers."""

import argparse
import json
from pathlib import Path
import sys

from . import config, content, metrics, publish, quality, research
from .links import validate_asin


def read_whitelist(path):
    """Lit un ASIN approuvé par ligne ; ignore lignes vides et commentaires."""
    values = set()
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            values.add(validate_asin(line))
    if not values:
        raise ValueError("Liste blanche vide")
    return values


def build_parser():
    """Décrit les cinq commandes publiques, toutes en dry-run par défaut."""
    parser = argparse.ArgumentParser(prog="python3 -m twpipe")
    sub = parser.add_subparsers(dest="command", required=True)

    command = sub.add_parser("research", help="Lire des candidats CSV locaux")
    command.add_argument("--csv", required=True)

    command = sub.add_parser("draft", help="Émettre un gabarit HTML sur stdout")
    command.add_argument("--csv", required=True)
    command.add_argument("--whitelist", required=True)

    command = sub.add_parser("check", help="Contrôler un brouillon HTML local")
    command.add_argument("--html", required=True)
    command.add_argument("--whitelist", required=True)
    command.add_argument("--min-length", type=int, default=600)

    command = sub.add_parser("prepare", help="Préparer HTML, JSON et WXR en draft")
    command.add_argument("--config", required=True)
    command.add_argument("--html", required=True)
    command.add_argument("--whitelist", required=True)
    command.add_argument("--title", required=True)
    command.add_argument("--slug", required=True)
    command.add_argument("--min-length", type=int, default=600)
    mode = command.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="Écrire le lot local")
    mode.add_argument("--dry-run", action="store_true", help="Simuler, par défaut")

    command = sub.add_parser("metrics", help="Agréger un export de clics local")
    command.add_argument("--config", required=True)
    command.add_argument("--csv", required=True)
    return parser


def main(argv=None):
    """Exécute une commande ; codes 0 succès, 1 qualité insuffisante, 2 erreur."""
    args = build_parser().parse_args(argv)
    try:
        if args.command == "research":
            result = research.run({"csv_path": args.csv})
        elif args.command == "draft":
            products = research.run({"csv_path": args.csv})["products"]
            result = content.run({
                "products": products,
                "whitelist": read_whitelist(args.whitelist),
            })
            sys.stdout.write(result["html"])
            return 0
        elif args.command == "check":
            result = quality.run({
                "html": Path(args.html).read_text(encoding="utf-8"),
                "whitelist": read_whitelist(args.whitelist),
                "min_length": args.min_length,
            })
        elif args.command == "prepare":
            result = publish.run(
                {
                    "config": config.load_config(args.config),
                    "html": Path(args.html).read_text(encoding="utf-8"),
                    "whitelist": read_whitelist(args.whitelist),
                    "title": args.title,
                    "slug": args.slug,
                    "min_length": args.min_length,
                },
                dry_run=not args.write,
            )
        else:
            result = metrics.run({
                "config": config.load_config(args.config),
                "clicks_csv": args.csv,
            })
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        if args.command == "check" and not result["ready"]:
            return 1
        return 0
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        print(f"Erreur : {error}", file=sys.stderr)
        return 2
