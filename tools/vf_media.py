#!/usr/bin/env python3
"""Manage the local VIDEOFORGE media library."""
import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from twpipe.videoforge import medialib, readiness
from twpipe.videoforge.medialib import MediaLibrary, MediaRefusal



def readiness_catalogue(library, catalogue):
    asins = sorted({row["asin"] for row in medialib.read_json(catalogue)})
    products = {asin: {platform: readiness.product_media_ready(library, asin, platform=platform)
                       for platform in readiness.PLATFORMS} for asin in asins}
    ready_by_platform = {platform: sum(matrix[platform]["ready"] for matrix in products.values())
                         for platform in readiness.PLATFORMS}
    result = dict(total=len(products),
                  ready=sum(any(row["ready"] for row in matrix.values())
                            for matrix in products.values()),
                  ready_by_platform=ready_by_platform, products=products)
    directory = medialib.ROOT / "essais/readiness"
    directory.mkdir(parents=True, exist_ok=True)
    medialib.atomic_json(directory / "catalogue.json", result)
    lines = ["# État des médias produit", "",
             f'{result["ready"]}/{result["total"]} ASIN prêts sur au moins une plateforme.', "",
             "| ASIN | Shorts | TikTok | Reels |", "|---|---|---|---|"]
    for asin, matrix in products.items():
        cells = [row["status"] + (" · " + ", ".join(row["reasons"]) if row["reasons"] else "")
                 for row in matrix.values()]
        lines.append("| " + " | ".join([asin, *cells]) + " |")
    (directory / "catalogue.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    importer = commands.add_parser("import")
    importer.add_argument("file", type=Path)
    importer.add_argument("--rights", type=Path)
    commands.add_parser("list")
    search = commands.add_parser("search")
    search.add_argument("--asin")
    search.add_argument("--depicts", choices=("exact_product", "ambiance"))
    search.add_argument("--kind", choices=("photo", "clip"))
    search.add_argument("--tag", dest="tags", action="append", default=[])
    search.add_argument("--min-size", type=int, nargs=2, metavar=("WIDTH", "HEIGHT"))
    search.add_argument("--min-duration", type=float)
    search.add_argument("--admitted-only", action="store_true")
    verify = commands.add_parser("verify")
    verify.add_argument("sha256", nargs="?")
    preview = commands.add_parser("preview")
    preview.add_argument("sha256")
    commands.add_parser("duplicates")
    sheet = commands.add_parser("sheet")
    sheet.add_argument("output", type=Path)
    ready = commands.add_parser("ready")
    target = ready.add_mutually_exclusive_group(required=True)
    target.add_argument("--asin")
    target.add_argument("--catalogue", type=Path)
    ready.add_argument("--storyboard", type=Path)
    ready.add_argument("--platform", choices=readiness.PLATFORMS)
    args = parser.parse_args()
    if args.command == "ready" and args.catalogue and (args.storyboard or args.platform):
        ready.error("--storyboard and --platform require --asin")
    library = MediaLibrary(args.library)
    refused = False
    if args.command in {"preview", "sheet"} and not os.environ.get("VIDEOFORGE_LIMITED_RUN"):
        sys.exit("Run preview and sheet via tools/vf_limits.py")
    try:
        if args.command == "ready":
            if args.catalogue:
                result = readiness_catalogue(library, args.catalogue)
                refused = any(count != result["total"] for count in result["ready_by_platform"].values())
            else:
                document = medialib.read_json(args.storyboard) if args.storyboard else None
                result = readiness.product_media_ready(
                    library, args.asin, document, platform=args.platform,
                )
                refused = not result["ready"]
        elif args.command == "import":
            result = library.import_media(args.file, args.rights)
            refused = result["admission"]["status"] == "refused"
        elif args.command == "search":
            filters = {k: v for k, v in vars(args).items() if k not in {"command", "library"}}
            result = library.search(**filters)
        elif args.command == "verify":
            result = library.verify(args.sha256)
            refused = any(row["status"] == "refused" for row in result.values())
        elif args.command == "preview":
            result = library.preview(args.sha256)
        elif args.command == "sheet":
            result = library.sheet(args.output)
        elif args.command == "duplicates":
            result = library.duplicates()
        else:
            result = library.search()
    except MediaRefusal as exc:
        result, refused = {"code": exc.code}, True
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 2 if refused else 0


if __name__ == "__main__":
    raise SystemExit(main())
