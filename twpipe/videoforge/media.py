"""Local media admission and the staging exclusion registry."""
from contextlib import contextmanager
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import shutil

from .provenance import digest, open_regular

REGISTRY = Path(__file__).resolve().parents[2] / "schemas/REGISTRE-REFUS-IMAGES.json"
DENIED = "IMAGE AFFICHÉE NON LICENCIÉE"
AMAZON = {"FICHE_AMAZON", "amazon_paapi"}


def build_registry(root):
    records = []
    for directory in sorted(Path(root).iterdir()):
        if directory.is_symlink() or not directory.is_dir() or not re.fullmatch(
            r"[A-Z0-9]{10}", directory.name
        ):
            raise ValueError("registry_unexpected_entry")
        for image in sorted(directory.iterdir()):
            if image.is_symlink() or not image.is_file():
                raise ValueError("registry_unexpected_entry")
            records.append(dict(asin=directory.name, path=str(image.relative_to(root)),
                                sha256=digest(image), status=DENIED, source_type="unknown"))
    return records


def load_registry():
    return json.loads(REGISTRY.read_text(encoding="utf-8"))


def safe_path(path):
    return isinstance(path, str) and re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", path) and not (
        {".", "..", ".git"} & set(path.split("/"))
    )


def registered(sha, registry):
    return sha is not None and any(
        item.get("sha256") == sha and item.get("status") == DENIED for item in registry
    )


def admission(media, context, product):
    origin = media.get("provenance") or {}
    sha, path = media.get("sha256"), media.get("path")
    registry = context.get("registry", [])
    if registered(sha, registry):
        return "unlicensed_registry_image", None
    if path is not None and not safe_path(path):
        return "media_path_unsafe", None
    candidates = [item for item in context.get("admitted_media", []) if item.get("path") == path]
    entry = next((item for item in candidates if item.get("sha256") == sha), None)
    source = origin.get("source_type")
    if source in AMAZON and not (entry and entry.get("amazon_video_authorization_verified") is True):
        return "amazon_fiche_unlicensed", None
    depiction = media.get("depiction")
    if depiction == "product" and (
        source in {"generated_local", "pexels"} or (entry and entry.get("depicts") == "ambience")
    ):
        return "ambience_as_product", None
    if path is None and sha is None and depiction == "ambience" and source == "generated_local":
        return None, None
    if candidates and entry is None:
        return "media_hash_mismatch", None
    if entry and any(registered(parent, registry) for parent in entry.get("ancestor_sha256", [])):
        return "unlicensed_registry_image", None
    if not (
        path and sha and entry and source != "unknown" and origin.get("scope_video") is True
        and entry.get("license_verified") is True and entry.get("depicts") == depiction
        and all(origin.get(key) and origin[key] == entry.get(key)
                for key in ("license", "authorized_by", "evidence"))
    ):
        return "media_rights_unverified", None
    if depiction == "product" and (
        not product.get("product_id") or entry.get("asin") != product["asin"]
        or entry.get("product_id") != product["product_id"]
    ):
        return "media_identity_mismatch", None
    return None, entry


def valid_date(value, *, lower="0001-01-01", upper="9999-12-31"):
    try:
        return lower <= date.fromisoformat(value).isoformat() <= upper
    except (ValueError, TypeError):
        return False


def current_rights(entry, root, *, platform, product, depiction):
    """Verify the local rights record, lineage declaration and evidence bytes."""
    scope = entry.get("video_scope", {})
    today = date.today().isoformat()
    if not (
        entry.get("lineage_verified") is True
        and isinstance(entry.get("ancestor_sha256"), list)
        and all(re.fullmatch("[0-9a-f]{64}", value) for value in entry["ancestor_sha256"])
        and scope.get("commercial_video") is True and scope.get("transformations") is True
        and platform in scope.get("platforms", [])
        and scope.get("territory") == "worldwide"
        and valid_date(scope.get("valid_from"), upper=today)
        and (scope.get("valid_until") is None
             or valid_date(scope["valid_until"], lower=today))
        and (depiction != "product" or (entry.get("variant_verified") is True
                                       and entry.get("asin") == product["asin"]))
    ):
        raise ValueError("media_scope_unverified")
    with open_local(root, entry.get("evidence_path")) as proof:
        if hashlib.file_digest(proof, "sha256").hexdigest() != entry.get("evidence_sha256"):
            raise ValueError("media_evidence_hash_mismatch")


@contextmanager
def open_local(root, path):
    if not safe_path(path):
        raise ValueError("media_path_unsafe")
    with open_regular(Path(root).absolute() / path) as stream:
        if os.fstat(stream.fileno()).st_nlink != 1:
            raise ValueError("media_path_unsafe")
        yield stream


def snapshot(root, path, expected, registry, destination):
    """Copy and check the exact bytes to be decoded on this invocation."""
    with open_local(root, path) as stream, destination.open("xb") as copy:
        shutil.copyfileobj(stream, copy)
    actual = digest(destination)
    if registered(actual, registry):
        raise ValueError("unlicensed_registry_image")
    if actual != expected:
        raise ValueError("media_hash_mismatch")
    return actual
