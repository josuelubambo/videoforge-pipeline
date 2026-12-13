"""Chargement et validation de la configuration locale."""

from pathlib import Path
import tomllib

# Leur modification exige une revue indépendante et l'accord du propriétaire.
PUBLISH_ENABLED = False
NETWORK_ENABLED = False


def load_config(path):
    """Charge un TOML ; résout les répertoires relativement à ce fichier."""
    path = Path(path)
    with path.open("rb") as stream:
        config = tomllib.load(stream)

    for key in ("site_url", "amazon_tag", "marketplace", "drafts_dir", "data_dir"):
        if not isinstance(config.get(key), str) or not config[key].strip():
            raise ValueError(f"Configuration invalide : {key}")
    categories = config.get("categories")
    if not isinstance(categories, list) or not all(
        isinstance(value, str) and value.strip() for value in categories
    ):
        raise ValueError("categories doit être une liste de chaînes non vides")

    from urllib.parse import urlsplit

    site = urlsplit(config["site_url"])
    if (
        site.scheme not in {"http", "https"}
        or not site.hostname
        or site.username
        or site.password
        or site.query
        or site.fragment
    ):
        raise ValueError("site_url doit être une URL HTTP(S) sans identifiants")
    if config["marketplace"] != "www.amazon.com":
        raise ValueError("Ce squelette prend uniquement www.amazon.com en charge")
    if "PUBLISH_ENABLED" in config or "NETWORK_ENABLED" in config:
        raise ValueError("Les constantes de sûreté ne sont pas configurables")

    for key in ("drafts_dir", "data_dir"):
        config[key] = (path.parent / config[key]).resolve()
    return config


def run(context, dry_run=True):
    """Lit context['config_path'] ; ne crée aucun fichier, même hors dry-run."""
    return {
        "config": load_config(context["config_path"]),
        "dry_run": dry_run,
        "publish_enabled": PUBLISH_ENABLED,
        "network_enabled": NETWORK_ENABLED,
    }
