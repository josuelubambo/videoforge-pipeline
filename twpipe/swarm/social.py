"""Outbox locale déterministe. Aucune fonction de publication."""
from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
import re
import tempfile
import stat
from contextlib import contextmanager
from pathlib import Path

from .bus import canonical, identifier
from ..videoforge import commercial, medialib, readiness, render_journal


class Rejection(ValueError):
    pass


def sha(data):
    return hashlib.sha256(data).hexdigest()


def owned(root, relative):
    root = Path(root).absolute()
    if root.is_symlink() or root.resolve() != root:
        raise Rejection("chemin_interdit")
    relative = Path(relative)
    if relative.is_absolute() or ".." in relative.parts:
        raise Rejection("chemin_interdit")
    target = root
    for part in relative.parts:
        target = target / part
        if target.is_symlink():
            raise Rejection("chemin_interdit")
    return target


@contextmanager
def parent_descriptor(path):
    """Descendre depuis / sans suivre aucun lien de répertoire."""
    path = Path(path).absolute()
    descriptor = os.open("/", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in path.parts[1:-1]:
            child = os.open(
                part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                dir_fd=descriptor,
            )
            os.close(descriptor)
            descriptor = child
        yield descriptor, path.name
    except OSError as error:
        if error.errno in (20, 40):
            raise Rejection("chemin_interdit") from None
        raise
    finally:
        os.close(descriptor)


def read_bytes(path):
    with parent_descriptor(path) as (parent, name):
        try:
            descriptor = os.open(
                name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=parent,
            )
        except OSError as error:
            if error.errno in (20, 40):
                raise Rejection("chemin_interdit") from None
            raise
        with os.fdopen(descriptor, "rb") as stream:
            metadata = os.fstat(stream.fileno())
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
                raise Rejection("chemin_interdit")
            return stream.read()


def atomic(path, data):
    path = Path(path)
    if path.is_symlink():
        raise Rejection("chemin_interdit")
    try:
        if read_bytes(path) == data:
            return
    except FileNotFoundError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".swarm-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def json_bytes(value):
    return (canonical(value) + "\n").encode("utf-8")


def validate_text(text):
    number = r"\d+(?:[ \u00a0\u202f]\d{3})*(?:[.,]\d+)?"
    currency = r"(?:usd|eur|gbp|fcfa|dollars?|euros?|bucks?)"
    rules = (
        ("prix_interdit",
         rf"(?:{number}\s*(?:[$€£¥]|{currency}\b)"
         rf"|(?:[$€£¥]|\b{currency})\s*{number}"
         rf"|\b(?:price|prices|prix|deal|deals|discount|discounts)\b"
         rf"|\b{currency}\b"
         rf"|{number}\s*%\s*off\b)"),
        ("note_interdite",
         rf"(?:\b{number}\s*(?:/\s*5|sur\s+5|out\s+of\s+5)\b"
         rf"|\b(?:étoiles?|stars?|ratings?|notes?)\b)"),
        ("avis_interdits", r"\b(?:avis|reviews?)\b"),
        ("promesse_interdite", r"\bgaranti\w*|\bguarantee\w*"),
    )
    for code, pattern in rules:
        if re.search(pattern, text, re.I):
            raise Rejection(code)


# The local outbox always prepares both destinations in one operation.
OUTBOX_PLATFORMS = ("shorts", "tiktok")


def verify_commercial_manifest(manifest):
    if manifest.get("purpose") == "technical_demo":
        raise Rejection("demonstration_technique")
    if manifest.get("publishable") is not False and "publishable" in manifest:
        raise Rejection("publishable_interdit")
    if manifest.get("commercial_status") != "PASS":
        raise Rejection("statut_commercial_interdit")
    gate = manifest.get("product_media_ready")
    if not isinstance(gate, dict) or gate.get("status") != readiness.READY or gate.get("ready") is not True:
        raise Rejection("product_media_ready_absent")
    product = manifest.get("product")
    asin = product.get("asin") if isinstance(product, dict) else None
    platform = manifest.get("platform")
    if (manifest.get("purpose") != "commercial" or manifest.get("publishable") is not False
            or not isinstance(asin, str) or not re.fullmatch(r"[A-Z0-9]{10}", asin)
            or gate.get("asin") != asin or gate.get("reasons") != []
            or platform not in readiness.PLATFORMS):
        raise Rejection("product_media_ready_invalide")
    montage = manifest.get("montage")
    shots = montage.get("shots") if isinstance(montage, dict) else None
    recorded = gate.get("media")
    if (not isinstance(shots, list) or not all(isinstance(shot, dict) for shot in shots)
            or not isinstance(recorded, list) or not all(
                isinstance(digest, str) and medialib.SHA.fullmatch(digest) for digest in recorded
            ) or len(set(recorded)) < readiness.MIN_DISTINCT_MEDIA):
        raise Rejection("product_media_ready_invalide")
    library = medialib.MediaLibrary()
    targets = tuple(dict.fromkeys((platform, *OUTBOX_PLATFORMS)))
    try:
        current = {target: readiness.product_media_ready(library, asin, platform=target)
                   for target in targets}
        if not all(result["ready"] for result in current.values()):
            raise Rejection("product_media_ready_non_revalide")
        if not set(recorded).issubset(current[platform]["media"]):
            raise Rejection("product_media_ready_non_revalide")
        entries = {}
        records = library.records()
        for shot in shots:
            if shot.get("kind") not in commercial.REAL_KINDS:
                continue
            digest = shot.get("media_sha256")
            if shot.get("depicts") == "exact_product" and (
                digest not in recorded or any(digest not in current[target]["media"] for target in targets)
            ):
                raise Rejection("product_media_ready_non_revalide")
            rights = shot.get("rights")
            for target in targets:
                resolved = library.resolve(digest, asin=asin, platform=target, update_refusal=False)
                live, fingerprint = medialib.live_rights(records[digest], digest, library, asin, platform=target)
                if (not isinstance(rights, dict) or rights.get("sha256") != fingerprint
                        or live["kind"] != shot["kind"] or resolved["depicts"] != shot.get("depicts")):
                    raise Rejection("product_media_ready_non_revalide")
            entries[digest] = records[digest]
    except Rejection:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise Rejection("product_media_ready_non_revalide") from error
    nested = montage.get("commercial")
    if (not isinstance(nested, dict) or nested.get("status") != "PASS"
            or nested.get("publishable") is not False
            or commercial.commercial_status(manifest, entries, asin)["status"] != "PASS"):
        raise Rejection("statut_commercial_interdit")


def quality(root, post_id):
    post_id = identifier(post_id)
    manifest_path = owned(root, f"work/{post_id}/out/manifest.json")
    video_path = owned(root, f"work/{post_id}/out/video.mp4")
    failed_path = owned(root, f"work/{post_id}/out/qa-failed.json")
    try:
        read_bytes(failed_path)
    except FileNotFoundError:
        pass
    else:
        raise Rejection("qa_echec")
    try:
        raw = read_bytes(manifest_path)
    except FileNotFoundError:
        nested = owned(root, f"work/{post_id}/out/storyboard/manifest.json")
        try:
            candidate = json.loads(read_bytes(nested))
        except (FileNotFoundError, ValueError):
            raise Rejection("qa_echec") from None
        if isinstance(candidate, dict) and not {"post_id", "video_file"} <= candidate.keys():
            raise Rejection("storyboard_swarm_metadata_missing")
        raise Rejection("qa_echec")
    try:
        manifest = json.loads(raw)
    except (ValueError, UnicodeError):
        raise Rejection("manifeste_invalide") from None
    if not isinstance(manifest, dict):
        raise Rejection("manifeste_invalide")
    if "scenes" in manifest and not {"post_id", "video_file"} <= manifest.keys():
        raise Rejection("storyboard_swarm_metadata_missing")
    qa = manifest.get("qa")
    if not isinstance(qa, dict) or qa.get("ok") is not True:
        raise Rejection("qa_echec")
    try:
        video = read_bytes(video_path)
    except FileNotFoundError:
        raise Rejection("video_absente") from None
    try:
        render_journal.verify(video, raw, manifest, binary=os.environ.get("TWPIPE_FFMPEG") or "ffmpeg")
    except ValueError:
        raise Rejection(render_journal.MISMATCH) from None
    if manifest.get("published") is not False:
        raise Rejection("published_interdit")
    if manifest.get("video_sha256") != sha(video):
        raise Rejection("sha256_incoherent")
    for key in ("duration_seconds", "width", "height"):
        value = manifest.get(key)
        if (
            isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value <= 0
            or (key != "duration_seconds" and not isinstance(value, int))
        ):
            raise Rejection("dimensions_invalides")
    if (
        manifest["width"] != 1080 or manifest["height"] != 1920
        or not 20 <= manifest["duration_seconds"] <= 24
    ):
        raise Rejection("qa_echec")
    if (
        str(manifest.get("post_id")) != post_id
        or manifest.get("video_file") != "video.mp4"
    ):
        raise Rejection("manifeste_invalide")
    verify_commercial_manifest(manifest)
    return manifest, raw, video


def write_outbox(root, post_id, brief, *, manifest_sha256=None):
    post_id = identifier(post_id)
    manifest, raw, video = quality(root, post_id)
    if manifest_sha256 is not None and sha(raw) != manifest_sha256:
        raise Rejection("manifeste_modifie")
    if (
        not isinstance(brief, dict) or "music" in brief
        or not isinstance(brief.get("hook"), dict)
        or not isinstance(brief.get("cta"), dict)
        or not isinstance(brief.get("beats"), list) or not brief["beats"]
        or any(not isinstance(beat, dict) for beat in brief["beats"])
    ):
        raise Rejection("brief_invalide")
    hook = brief["hook"].get("text")
    cta = brief["cta"].get("text")
    disclosure = brief.get("disclosure")
    beats = [beat.get("text") for beat in brief["beats"]]
    if any(not isinstance(value, str) or not value.strip()
           for value in (hook, cta, disclosure, *beats)):
        raise Rejection("brief_invalide")
    asin = brief["asin"]
    if not isinstance(asin, str) or not re.fullmatch(r"[A-Z0-9]{10}", asin):
        raise Rejection("asin_invalide")
    if manifest.get("product", {}).get("asin") != asin:
        raise Rejection("asin_manifeste_incoherent")
    hashtags = brief.get("hashtags", [])
    if not isinstance(hashtags, list) or any(
        not isinstance(tag, str) or not re.fullmatch(r"#\w+", tag)
        for tag in hashtags
    ):
        raise Rejection("hashtags_invalides")
    caption = " ".join([hook, *beats, cta, disclosure, *hashtags, "Link in bio."])
    title = hook if "#Shorts" in hook else hook + " #Shorts"
    description = "\n".join([disclosure, hook, *beats, cta, "/go/" + asin])
    if len(caption) > 2200:
        raise Rejection("caption_trop_longue")
    if len(title) > 100:
        raise Rejection("titre_trop_long")
    for text in (caption, title, description):
        validate_text(text)
        if re.search(r"amazon\.|amzn\.to", text, re.I):
            raise Rejection("url_interdite")
    if any(re.search(
        r"https?://|www\.|[a-z0-9-]+\.[a-z]{2,}(?:[/\s]|$)",
        text, re.I,
    ) for text in (caption, title, description)):
        raise Rejection("url_interdite")
    common = {
        "post_id": post_id, "video_file": f"outbox/{post_id}.mp4",
        "video_sha256": sha(video),
        **{key: manifest[key] for key in ("duration_seconds", "width", "height")},
        "hook": hook, "caption": caption, "hashtags": hashtags,
        "disclosures": {
            "commercial_content": True, "brand_organic": False,
            "affiliate": True, "text": disclosure,
        },
        "status": "pending_manual_approval", "published": False,
        "created_from_manifest_sha256": sha(raw),
    }
    tiktok = dict(common, platform="tiktok")
    youtube = dict(
        common, platform="youtube", title=title, description=description,
        made_for_kids=False, privacy_status="private",
    )
    expected = {
        f"outbox/{post_id}_tiktok.json": json_bytes(tiktok),
        f"outbox/{post_id}_youtube.json": json_bytes(youtube),
        f"outbox/{post_id}.mp4": video,
    }
    stage_outbox(root, expected)
    return {
        "files": list(expected),
        "created_from_manifest_sha256": sha(raw), "published": False,
    }


def stage_outbox(root, expected):
    directory = owned(root, "outbox")
    directory.mkdir(exist_ok=True)
    with parent_descriptor(directory) as (parent, name):
        fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            install_outbox(root, directory, fd, expected)
        finally:
            os.close(fd)


def install_outbox(root, directory, fd, expected):
    absent = {}
    for relative, data in expected.items():
        try:
            existing = read_bytes(owned(root, relative))
        except FileNotFoundError:
            absent[Path(relative).name] = data
        else:
            if existing != data:
                raise Rejection("outbox_conflit")
    if not absent:
        return
    with tempfile.TemporaryDirectory(prefix=".stage-", dir=directory) as staging:
        staging = Path(staging)
        for name, data in absent.items():
            atomic(staging / name, data)
        installed = []
        try:
            for name in absent:
                os.replace(staging / name, name, dst_dir_fd=fd)
                installed.append(name)
        except BaseException as failure:
            cleanup_errors = []
            for name in reversed(installed):
                try:
                    os.unlink(name, dir_fd=fd)
                except FileNotFoundError:
                    pass
                except OSError as error:
                    cleanup_errors.append(error)
            if cleanup_errors:
                raise RuntimeError("outbox_nettoyage_incomplet") from failure
            raise
