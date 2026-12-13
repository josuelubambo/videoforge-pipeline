"""Préparation locale de brouillons HTML, JSON et WXR ; publication interdite."""

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

from . import config as safety
from .links import extract_asins
from .quality import check_html

WP = "http://wordpress.org/export/1.2/"
CONTENT = "http://purl.org/rss/1.0/modules/content/"
EXCERPT = "http://wordpress.org/export/1.2/excerpt/"
DC = "http://purl.org/dc/elements/1.1/"

ET.register_namespace("wp", WP)
ET.register_namespace("content", CONTENT)
ET.register_namespace("excerpt", EXCERPT)
ET.register_namespace("dc", DC)


def publish(*args, **kwargs):
    """Refuse toute publication ; aucun mécanisme de publication n'est livré."""
    if safety.PUBLISH_ENABLED is False:
        raise RuntimeError("Publication désactivée : PUBLISH_ENABLED=False")
    raise RuntimeError("Aucun mécanisme de publication n'est implémenté")


def validate_slug(slug):
    """Accepte un nom local simple, sans chemin, extension ou traversée."""
    if not isinstance(slug, str) or not re.fullmatch(
        r"[a-z0-9]+(?:-[a-z0-9]+)*", slug
    ):
        raise ValueError("slug attendu : lettres minuscules, chiffres et tirets")
    return slug


def render_wxr(title, slug, html, site_url, created_at):
    """Crée un export WordPress WXR 1.2 contenant un unique post en draft."""
    root = ET.Element("rss", version="2.0")
    channel = ET.SubElement(root, "channel")
    for tag, value in (
        ("title", "VideoForge local drafts"),
        ("link", site_url),
        ("description", "Local draft export; human review required"),
        ("language", "en-US"),
        (f"{{{WP}}}wxr_version", "1.2"),
        (f"{{{WP}}}base_site_url", site_url),
        (f"{{{WP}}}base_blog_url", site_url),
    ):
        ET.SubElement(channel, tag).text = value

    author = ET.SubElement(channel, f"{{{WP}}}author")
    ET.SubElement(author, f"{{{WP}}}author_id").text = "1"
    ET.SubElement(author, f"{{{WP}}}author_login").text = "videoforge"
    ET.SubElement(author, f"{{{WP}}}author_display_name").text = "VideoForge"

    item = ET.SubElement(channel, "item")
    ET.SubElement(item, "title").text = title
    ET.SubElement(item, f"{{{DC}}}creator").text = "videoforge"
    ET.SubElement(item, "guid", isPermaLink="false").text = f"urn:twpipe:{slug}"
    ET.SubElement(item, "description").text = ""
    ET.SubElement(item, f"{{{CONTENT}}}encoded").text = html
    ET.SubElement(item, f"{{{EXCERPT}}}encoded").text = ""
    for tag, value in (
        ("post_id", "1"),
        ("post_date", created_at),
        ("post_date_gmt", created_at),
        ("post_modified", created_at),
        ("post_modified_gmt", created_at),
        ("comment_status", "closed"),
        ("ping_status", "closed"),
        ("post_name", slug),
        ("status", "draft"),
        ("post_parent", "0"),
        ("menu_order", "0"),
        ("post_type", "post"),
        ("post_password", ""),
        ("is_sticky", "0"),
    ):
        ET.SubElement(item, f"{{{WP}}}{tag}").text = value
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def run(context, dry_run=True):
    """Prépare trois fichiers locaux ; dry-run ne crée aucun répertoire.

    Chaque exécution réelle crée un nouveau sous-répertoire exclusif. Aucun
    fichier existant n'est modifié ou écrasé. Un brouillon non prêt peut être
    préparé ; son état reste draft dans tous les artefacts.
    """
    slug = validate_slug(context["slug"])
    title = context["title"]
    if not isinstance(title, str) or not title.strip():
        raise ValueError("Titre obligatoire")
    html = context["html"]
    report = check_html(
        html, context["whitelist"], context.get("min_length", 600)
    )
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%S%fZ")
    directory = Path(context["config"]["drafts_dir"]) / f"{slug}-{stamp}"
    files = {
        "html": str(directory / f"{slug}.html"),
        "metadata": str(directory / f"{slug}.json"),
        "wxr": str(directory / f"{slug}.xml"),
    }
    metadata = {
        "title": title,
        "slug": slug,
        "status": "draft",
        "created_at": now.isoformat(),
        "asins": extract_asins(html),
        "quality": report,
        "publish_enabled": False,
        "network_enabled": False,
        "provenance": "Local preparation; product testing remains unverified",
    }
    wxr = render_wxr(
        title,
        slug,
        html,
        context["config"]["site_url"],
        now.strftime("%Y-%m-%d %H:%M:%S"),
    )
    # Vérifie la sérialisation avant toute écriture.
    ET.fromstring(wxr)
    payloads = (
        (Path(files["html"]), html.encode("utf-8")),
        (
            Path(files["metadata"]),
            (json.dumps(metadata, ensure_ascii=False, indent=2) + "\n").encode(
                "utf-8"
            ),
        ),
        (Path(files["wxr"]), wxr),
    )
    if not dry_run:
        directory.parent.mkdir(parents=True, exist_ok=True)
        directory.mkdir(exist_ok=False)
        # Écritures exclusives ; une erreur peut laisser un lot partiel.
        # Aucun nettoyage ne supprime les fichiers déjà écrits.
        for path, payload in payloads:
            with path.open("xb") as stream:
                stream.write(payload)
    return {
        "files": files,
        "metadata": metadata,
        "dry_run": dry_run,
        "written": not dry_run,
        "published": False,
    }
