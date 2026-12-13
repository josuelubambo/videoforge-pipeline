"""Preflight for exact-product media. This check never invokes a renderer."""
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
import math
import re

from . import commercial, medialib

READY = "PRODUCT_MEDIA_READY"
NOT_READY = "PRODUCT_MEDIA_NOT_READY"
MIN_DISTINCT_MEDIA = 3
PLATFORMS = ("shorts", "tiktok", "reels")
REFERENCE_HASHES = medialib.ROOT / "essais/montage-v4/pilote-1/refus-dhash.json"


def authorization_refusal(record, platform, today):
    authorization = record.get("authorization")
    if not isinstance(authorization, dict):
        return "exact_product_unauthorized"
    scope = authorization.get("scope")
    if not isinstance(scope, list) or "commercial_video" not in scope:
        return "authorization_scope_missing"
    platforms = authorization.get("platforms")
    if platform not in PLATFORMS or not isinstance(platforms, list) or platform not in platforms:
        return "platform_not_covered"
    if "expires_on" in authorization:
        try:
            expiration = date.fromisoformat(authorization["expires_on"])
            if expiration.isoformat() != authorization["expires_on"] or expiration < today:
                return "authorization_expired"
        except (TypeError, ValueError):
            return "authorization_expired"
    return None


def refused_hashes(records, banned):
    # Reuse the digest-indexed offline evidence. Decoding references with
    # FFmpeg here would violate the preflight boundary.
    try:
        fingerprints = medialib.read_json(REFERENCE_HASHES)["dhashes"]
    except (OSError, ValueError, KeyError):
        fingerprints = {}
    groups = [record.get("dhash", []) for record in records.values()
              if record.get("admission", {}).get("status") == "refused"]
    for sha, reference in banned.items():
        values = reference.get("dhash") or fingerprints.get(sha) or records.get(sha, {}).get("dhash")
        medialib.require(values, "refused_reference_unverified")
        groups.append(values)
    medialib.require(all(isinstance(values, list) and all(
        isinstance(value, str) and re.fullmatch(r"[0-9a-f]{16}", value) for value in values
    ) for values in groups), "refused_reference_unverified")
    return {int(value, 16) for values in groups for value in values}


def planned_weight_sum(plans):
    if not isinstance(plans, list) or not plans:
        return None
    weights = [shot.get("weight") if isinstance(shot, Mapping) else None for shot in plans]
    if any(type(weight) not in (int, float) or not 0 < weight <= 1.000001
           for weight in weights):
        return None
    total = sum(Decimal(str(weight)) for weight in weights)
    return total if abs(total - 1) <= Decimal("0.000001") else None


def planned_product(document, asin, accepted):
    reasons = set()
    shots = 0
    seconds = Decimal(0)
    total = Decimal(0)
    kinds = set()
    if document.get("product", {}).get("asin") != asin:
        reasons.add("asin_mismatch")
    scenes = document.get("scenes", [])
    weights = [planned_weight_sum(scene["shots"]) if "shots" in scene else Decimal(1)
               for scene in scenes]
    if any(weight is None for weight in weights):
        return reasons | {"planned_weights_invalid"}, 0, Decimal(0), kinds
    for scene, weight_sum in zip(scenes, weights):
        target = scene.get("duration", {}).get("target")
        if type(target) not in (int, float) or not math.isfinite(target) or target <= 0:
            reasons.add("planned_media_not_ready")
            continue
        target = Decimal(str(target))
        total += target
        plans = scene.get("shots")
        if plans is None:
            media = scene.get("media") or {}
            plans = [dict(asin=asin, media_sha256=media.get("sha256"), kind=media.get("kind"),
                          depicts="exact_product", weight=1)] if media.get("depiction") == "product" else []
        for shot in plans:
            if shot.get("depicts") != "exact_product":
                continue
            if shot.get("asin") != asin:
                reasons.add("asin_mismatch")
            sha = shot.get("media_sha256")
            kind = shot.get("kind")
            if (shot.get("asin") != asin or not isinstance(sha, str) or sha not in accepted
                    or accepted[sha] != kind):
                reasons.add("planned_media_not_ready")
                continue
            shots += 1
            kinds.add(kind)
            seconds += target * Decimal(str(shot["weight"])) / weight_sum
    return reasons, shots, min(Decimal(1), seconds / total) if total else Decimal(0), kinds


def product_media_ready(entries, asin, storyboard=None, *, platform=None, today=None):
    """Evaluate a MediaLibrary or select entries from the default library."""
    library = entries if isinstance(entries, medialib.MediaLibrary) else medialib.MediaLibrary()
    try:
        records = library.records()
    except (OSError, ValueError):
        records = {}
    if not isinstance(records, dict):
        records = {}
    if entries is library:
        selected = records
    elif isinstance(entries, Mapping):
        selected = entries
    else:
        selected = {row.get("media_sha256", row.get("sha256")): row for row in entries}
    today = today or date.today()
    reasons, rejected, accepted = set(), set(), {}
    if platform not in PLATFORMS:
        reasons.add("platform_not_covered")
    exact = {sha: row for sha, row in selected.items() if isinstance(row, Mapping) and row.get("depicts") == "exact_product"}
    candidates = [sha for sha, row in exact.items() if row.get("asin") == asin]
    if candidates:
        try:
            forbidden = library.banned()
            references = refused_hashes(records, forbidden)
        except (TypeError, ValueError, AttributeError):
            candidates = []
    elif exact:
        reasons.add("asin_mismatch")
    for sha in candidates:
        record = records.get(sha, {})
        try:
            refusal = authorization_refusal(record, platform, today)
            medialib.require(refusal is None, refusal)
            resolved = library.resolve(sha, asin=asin, platform=platform, update_refusal=False)
            live, _ = medialib.live_rights(record, sha, library, asin, platform=platform)
            refusal = authorization_refusal(live, platform, today)
            medialib.require(refusal is None, refusal)
            hashes = [int(value, 16) for value in record["dhash"]]
            medialib.require(hashes and not any((value ^ ref).bit_count() <= 6
                                               for value in hashes for ref in references),
                             "refused_reference")
            accepted[sha] = resolved["rights"]["kind"]
        except medialib.MediaRefusal as error:
            if error.code == "platform_unproven":
                rejected.add("platform_not_covered")
            elif error.code in {"authorization_scope_missing", "authorization_expired", "platform_not_covered",
                                "exact_product_unauthorized"}:
                rejected.add(error.code)
        except (OSError, KeyError, TypeError, ValueError, AttributeError):
            continue
    photos = list(accepted.values()).count("photo")
    clips = list(accepted.values()).count("clip")
    if not accepted:
        reasons.add("no_exact_product_media")
    if len(accepted) < MIN_DISTINCT_MEDIA:
        reasons.add("insufficient_exact_product_media")
    if not photos:
        reasons.add("exact_product_photo_missing")
    if not clips:
        reasons.add("exact_product_clip_missing")
    counts = dict(exact_product_media=len(accepted), photos=photos, clips=clips)
    if storyboard is not None:
        planning, shots, share, kinds = planned_product(storyboard, asin, accepted)
        reasons.update(planning)
        if shots < commercial.MIN_EXACT_PRODUCT_SHOTS:
            reasons.add("planned_product_shots_low")
        if share < Decimal(str(commercial.MIN_EXACT_PRODUCT_SHARE)):
            reasons.add("planned_product_share_low")
        if "photo" not in kinds:
            reasons.add("exact_product_photo_missing")
        if "clip" not in kinds:
            reasons.add("exact_product_clip_missing")
        counts.update(planned_product_shots=shots, planned_product_share=float(share))
    if reasons:
        reasons.update(rejected)
    return dict(status=NOT_READY if reasons else READY, ready=not reasons,
                reasons=sorted(reasons), counts=counts, media=sorted(accepted), asin=asin)
