"""Statut commercial d'un montage multi-plans.

Module pur : pas de réseau, pas de lecture, pas d'écriture. Les seuils sont
ceux du contrat d'interface, section E. publishable reste faux.
"""

from __future__ import annotations

import math
import re


# Le produit exact doit occuper au moins 40 % de la durée, sinon il est trop peu montré.
MIN_EXACT_PRODUCT_SHARE = 0.40
# Au moins trois plans du produit exact : un seul gros plan ne le présente pas.
MIN_EXACT_PRODUCT_SHOTS = 3
# Cartons et formes : au plus 15 % de la durée, le reste doit être un média réel.
MAX_DRESSING_ONLY_SHARE = 0.15
# Une même photo sert au plus deux plans, pour que le montage ne tourne pas en boucle.
MAX_USES_SAME_MEDIA = 2
# Une même photo occupe au plus 25 % de la durée, sinon un seul fichier porte la vidéo.
MAX_SHARE_SAME_MEDIA = 0.25
# Un plan sans mouvement apparent ne dépasse pas 1,2 s, sinon l'image est figée.
MAX_STATIC_SHOT_S = 1.2
# Le texte peut recouvrir au plus 10 % du focus, sinon le sujet est masqué.
MAX_FOCUS_OVERLAP = 0.10
# La coupe reste à 0,25 s ou moins d'un silence entre mots, sinon elle décroche de l'audio.
MAX_CUT_OFFSET_S = 0.25
# De 6 à 14 plans sur le format 20–24 s : assez de rythme, sans découpage clignotant.
MIN_SHOTS = 6
# Au-delà de 14 plans sur 20–24 s, les coupes se succèdent trop vite.
MAX_SHOTS = 14
# Aucun plan sous 0,8 s : en dessous, le montage clignote.
MIN_SHOT_DURATION_S = 0.8
# Une ambiance sans l'un de ces badges est montrée comme si elle était le produit.
AMBIANCE_BADGES = ("Ambiance", "Illustration")

BLOCKED_CODE = "COMMERCIAL_MEDIA_BLOCKED"
UNAUTHORIZED_CODE = "unauthorized_media"
PASS_CODE = "ok"

MONTAGE_FIELDS = ("shots", "counts", "qa")
QA_FIELDS = (
    "motion",
    "repetition",
    "dressing_only_share",
    "exact_product_share",
    "exact_product_shots",
    "exact_product_clips",
    "text_over_focus",
    "cuts",
    "truncation",
    "unauthorized_media",
)
COUNT_FIELDS = ("shots", "clips", "photos", "graphics", "distinct_media")
REPETITION_FIELDS = ("max_uses_same_media", "max_share_same_media")
TRUNCATION_FIELDS = ("title", "cta")
SHOT_FIELDS = (
    "shot_id",
    "scene_id",
    "media_sha256",
    "kind",
    "depicts",
    "asin",
    "start",
    "end",
    "duration",
    "source_in",
    "source_out",
    "motion",
    "transition",
    "focus",
    "audio_segment",
    "cut_snap",
    "rights",
    "badge",
)
FOCUS_FIELDS = ("x", "y", "w", "h")
REAL_KINDS = ("photo", "clip")
_HASH = re.compile(r"^[0-9a-fA-F]{64}$")
_WRAPPERS = ("entries", "items", "medias", "media", "fiches")


def library_rows(library_entries):
    """Accepte une liste de fiches ou un registre indexé par empreinte."""
    return _entry_list(library_entries)


def commercial_status(manifest, library_entries, asin):
    """Juge le montage. Ne publie jamais."""
    entries = _entry_list(library_entries)
    admissible = _admissible_exact(entries, asin)
    reasons, metrics = _judge(manifest, asin)
    metrics["admissible_exact_product"] = len(admissible)
    montage = _montage(manifest)
    visible = _public_metrics(metrics)
    if _unauthorized(montage, entries, asin):
        visible["unauthorized"] = True
        ordered = [UNAUTHORIZED_CODE]
        for reason in reasons:
            if reason != UNAUTHORIZED_CODE and reason not in ordered:
                ordered.append(reason)
        return _result("REJECT", UNAUTHORIZED_CODE, ordered, visible)
    visible["unauthorized"] = False
    visible["admissible_exact_product"] = len(admissible)
    if not admissible:
        ordered = [BLOCKED_CODE]
        for reason in reasons:
            if reason not in ordered:
                ordered.append(reason)
        return _result("BLOCKED", BLOCKED_CODE, ordered, visible)
    if reasons:
        return _result("REJECT", reasons[0], reasons, visible)
    return _result("PASS", PASS_CODE, [], visible)


def _result(status, code, reasons, metrics):
    return {
        "status": status,
        "code": code,
        "reasons": reasons,
        "metrics": metrics,
        "publishable": False,
    }


def _entry_list(library_entries):
    if isinstance(library_entries, (list, tuple)):
        return [item for item in library_entries if isinstance(item, dict)]
    if not isinstance(library_entries, dict):
        return []
    for name in _WRAPPERS:
        candidate = library_entries.get(name)
        if isinstance(candidate, list):
            return [item for item in candidate if isinstance(item, dict)]
    rows = []
    for token, item in library_entries.items():
        if not isinstance(item, dict):
            continue
        fingerprint = item.get("sha256")
        token_is_hash = isinstance(token, str) and _HASH.fullmatch(token) is not None
        value_is_hash = isinstance(fingerprint, str) and _HASH.fullmatch(fingerprint) is not None
        if token_is_hash or value_is_hash:
            rows.append(item)
    return rows


def _admission_status(entry):
    verification = entry.get("verification")
    if isinstance(verification, dict):
        status = verification.get("status")
        if isinstance(status, str):
            return status
    for name in ("admission", "admission_status", "status"):
        status = entry.get(name)
        if isinstance(status, str):
            return status
    return None


def _admissible_exact(entries, asin):
    if not isinstance(asin, str) or asin == "":
        return []
    found = []
    for entry in entries:
        if entry.get("depicts") != "exact_product":
            continue
        if entry.get("asin") != asin:
            continue
        if _admission_status(entry) != "admissible":
            continue
        digest = entry.get("sha256")
        if not isinstance(digest, str) or digest.strip() == "":
            continue
        found.append(entry)
    return found


def _index(entries):
    found = {}
    for entry in entries:
        digest = entry.get("sha256")
        if not isinstance(digest, str) or digest.strip() == "":
            continue
        token = digest.strip().casefold()
        current = found.get(token)
        if current is None or _admission_status(current) != "admissible":
            found[token] = entry
    return found


def _resembles_device(entry):
    checks = entry.get("content_checks")
    return isinstance(checks, dict) and checks.get("device_resembling_product") is True


def _allows(entry, shot, asin):
    depicts = shot.get("depicts")
    if depicts == "exact_product":
        return (
            entry.get("depicts") == "exact_product"
            and entry.get("asin") == asin
            and isinstance(asin, str)
            and asin != ""
        )
    if depicts == "ambiance":
        return entry.get("depicts") == "ambiance" and not _resembles_device(entry)
    return False


def _montage(manifest):
    if not isinstance(manifest, dict):
        return None
    montage = manifest.get("montage")
    if not isinstance(montage, dict):
        return None
    return montage


def _unauthorized(montage, entries, asin):
    if not isinstance(montage, dict):
        return False
    qa = montage.get("qa")
    if isinstance(qa, dict):
        listed = qa.get("unauthorized_media")
        if isinstance(listed, list) and len(listed) > 0:
            return True
    shots = montage.get("shots")
    if not isinstance(shots, list):
        return False
    index = _index(entries)
    for shot in shots:
        if not isinstance(shot, dict):
            continue
        rights = shot.get("rights")
        if isinstance(rights, dict) and rights.get("status") == "refused":
            return True
        if shot.get("kind") not in REAL_KINDS:
            continue
        digest = shot.get("media_sha256")
        if not isinstance(digest, str) or digest.strip() == "":
            return True
        entry = index.get(digest.strip().casefold())
        if entry is None or _admission_status(entry) != "admissible":
            return True
        if not _allows(entry, shot, asin):
            return True
    return False


def _add(reasons, code):
    if code not in reasons:
        reasons.append(code)


def _num(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value):
        return None
    return float(value)


def _whole(value):
    number = _num(value)
    if number is None or number < 0:
        return None
    if abs(number - round(number)) > 1e-9:
        return None
    return int(round(number))


def _below(value, limit):
    return value + 1e-9 < limit


def _above(value, limit):
    return value > limit + 1e-9


def _duration(shot):
    stated = _num(shot.get("duration"))
    if stated is not None:
        return stated
    start = _num(shot.get("start"))
    end = _num(shot.get("end"))
    if start is None or end is None:
        return None
    return end - start


def _require_fields(container, fields, reasons):
    if not isinstance(container, dict):
        return False
    for name in fields:
        if name not in container:
            _add(reasons, "missing_" + name)
    return True


def _empty_metrics():
    return {
        "exact_product_share": None,
        "exact_product_shots": None,
        "exact_product_clips": None,
        "dressing_only_share": None,
        "max_uses_same_media": None,
        "max_share_same_media": None,
        "static_over_limit": None,
        "max_overlap": None,
        "mid_word_cuts": None,
        "max_cut_offset": None,
        "title_truncated": None,
        "cta_truncated": None,
        "shot_count": None,
        "min_shot_duration": None,
        "admissible_exact_product": 0,
        "unauthorized": False,
    }


def _judge(manifest, asin):
    reasons = []
    metrics = _empty_metrics()
    if not isinstance(manifest, dict) or "montage" not in manifest:
        _add(reasons, "missing_montage")
        return reasons, metrics
    montage = manifest.get("montage")
    if not isinstance(montage, dict):
        _add(reasons, "missing_montage")
        return reasons, metrics
    _require_fields(montage, MONTAGE_FIELDS, reasons)
    shots = montage.get("shots")
    counts = montage.get("counts")
    qa = montage.get("qa")
    if isinstance(counts, dict):
        _require_fields(counts, COUNT_FIELDS, reasons)
    else:
        _add(reasons, "missing_counts")
    if isinstance(qa, dict):
        _require_fields(qa, QA_FIELDS, reasons)
    else:
        _add(reasons, "missing_qa")
        qa = {}
    if not isinstance(shots, list):
        _add(reasons, "missing_shots")
        shots = []
    _judge_shots(shots, asin, reasons, metrics)
    _judge_counts(counts, shots, reasons, metrics)
    _judge_qa(qa, shots, reasons, metrics)
    return reasons, metrics


def _judge_shots(shots, asin, reasons, metrics):
    durations = []
    dressing = 0.0
    exact_duration = 0.0
    exact_shots = 0
    exact_clips = 0
    uses = {}
    used_duration = {}
    for shot in shots:
        if not isinstance(shot, dict):
            _add(reasons, "missing_shots")
            continue
        _require_fields(shot, SHOT_FIELDS, reasons)
        _require_box(shot, reasons)
        duration = _duration(shot)
        if duration is None:
            _add(reasons, "missing_duration")
            continue
        durations.append(duration)
        if _below(duration, MIN_SHOT_DURATION_S):
            _add(reasons, "shot_too_short")
        if _is_dressing(shot):
            dressing += duration
        if _is_exact(shot, asin):
            exact_duration += duration
            exact_shots += 1
            if shot.get("kind") == "clip":
                exact_clips += 1
        if shot.get("depicts") == "ambiance" and shot.get("badge") not in AMBIANCE_BADGES:
            _add(reasons, "ambiance_without_badge")
        digest = shot.get("media_sha256")
        if shot.get("kind") in REAL_KINDS and isinstance(digest, str) and digest.strip() != "":
            token = digest.strip().casefold()
            uses[token] = uses.get(token, 0) + 1
            used_duration[token] = used_duration.get(token, 0.0) + duration
    metrics["shot_count"] = len([shot for shot in shots if isinstance(shot, dict)])
    metrics["min_shot_duration"] = min(durations) if durations else None
    metrics["exact_product_shots"] = exact_shots
    metrics["exact_product_clips"] = exact_clips
    total = sum(durations)
    if total > 0:
        metrics["dressing_only_share"] = dressing / total
        metrics["exact_product_share"] = exact_duration / total
        metrics["max_share_same_media"] = (
            max(used_duration.values()) / total if used_duration else 0.0
        )
    else:
        metrics["dressing_only_share"] = None
        metrics["exact_product_share"] = None
        metrics["max_share_same_media"] = None
    metrics["max_uses_same_media"] = max(uses.values()) if uses else 0
    count = metrics["shot_count"]
    if isinstance(count, int) and (count < MIN_SHOTS or count > MAX_SHOTS):
        _add(reasons, "shot_count")
    metrics["_raw_exact_share"] = metrics.get("exact_product_share")
    metrics["_raw_exact_shots"] = metrics.get("exact_product_shots")


def _require_box(shot, reasons):
    focus = shot.get("focus")
    if "focus" in shot and not _box_ok(focus):
        _add(reasons, "missing_focus")
    snap = shot.get("cut_snap")
    if "cut_snap" in shot and not _snap_ok(snap):
        _add(reasons, "missing_cut_snap")
    rights = shot.get("rights")
    if "rights" in shot and not (isinstance(rights, dict) and "status" in rights):
        _add(reasons, "missing_rights")
    transition = shot.get("transition")
    if "transition" in shot and not (
        isinstance(transition, dict) and "type" in transition and "duration" in transition
    ):
        _add(reasons, "missing_transition")


def _box_ok(focus):
    if not isinstance(focus, dict):
        return False
    for name in FOCUS_FIELDS:
        number = _num(focus.get(name))
        if number is None or number < 0 or number > 1:
            return False
    return True


def _snap_ok(snap):
    if not isinstance(snap, dict):
        return False
    if "target" not in snap or "word_gap" not in snap or "offset" not in snap:
        return False
    return _num(snap.get("target")) is not None and _num(snap.get("offset")) is not None


def _is_dressing(shot):
    return shot.get("kind") == "graphic" or shot.get("depicts") == "graphic"


def _is_exact(shot, asin):
    digest = shot.get("media_sha256")
    return (
        shot.get("depicts") == "exact_product"
        and shot.get("kind") in REAL_KINDS
        and shot.get("asin") == asin
        and isinstance(digest, str)
        and digest.strip() != ""
    )


def _judge_counts(counts, shots, reasons, metrics):
    if not isinstance(counts, dict) or not isinstance(shots, list):
        return
    declared = _whole(counts.get("shots"))
    actual = len([shot for shot in shots if isinstance(shot, dict)])
    if declared is None:
        return
    if declared != actual:
        _add(reasons, "shot_count")
        metrics["shot_count"] = actual


def _judge_qa(qa, shots, reasons, metrics):
    if not isinstance(qa, dict):
        return
    _judge_shares(qa, metrics, reasons)
    _judge_motion(qa, shots, reasons, metrics)
    _judge_overlap(qa, reasons, metrics)
    _judge_cuts(qa, shots, reasons, metrics)
    _judge_truncation(qa, reasons, metrics)


def _combine_low(declared, computed):
    values = [value for value in (declared, computed) if value is not None]
    if not values:
        return None
    return min(values)


def _combine_high(declared, computed):
    values = [value for value in (declared, computed) if value is not None]
    if not values:
        return None
    return max(values)


def _judge_shares(qa, metrics, reasons):
    declared_share = _num(qa.get("exact_product_share")) if "exact_product_share" in qa else None
    declared_shots = _whole(qa.get("exact_product_shots")) if "exact_product_shots" in qa else None
    declared_dressing = _num(qa.get("dressing_only_share")) if "dressing_only_share" in qa else None
    if "exact_product_clips" in qa and _whole(qa.get("exact_product_clips")) is None:
        _add(reasons, "missing_exact_product_clips")
    share = _combine_low(declared_share, metrics.get("exact_product_share"))
    shots = _combine_low(
        None if declared_shots is None else float(declared_shots),
        None if metrics.get("exact_product_shots") is None else float(metrics["exact_product_shots"]),
    )
    dressing = _combine_high(declared_dressing, metrics.get("dressing_only_share"))
    repetition = qa.get("repetition") if "repetition" in qa else None
    declared_uses = None
    declared_media_share = None
    if isinstance(repetition, dict):
        _require_fields(repetition, REPETITION_FIELDS, reasons)
        if "max_uses_same_media" in repetition:
            declared_uses = _whole(repetition.get("max_uses_same_media"))
            if declared_uses is None:
                _add(reasons, "missing_max_uses_same_media")
        if "max_share_same_media" in repetition:
            declared_media_share = _num(repetition.get("max_share_same_media"))
            if declared_media_share is None:
                _add(reasons, "missing_max_share_same_media")
    elif "repetition" in qa:
        _add(reasons, "missing_repetition")
    uses = _combine_high(
        None if declared_uses is None else float(declared_uses),
        None if metrics.get("max_uses_same_media") is None else float(metrics["max_uses_same_media"]),
    )
    media_share = _combine_high(declared_media_share, metrics.get("max_share_same_media"))
    if share is not None:
        metrics["exact_product_share"] = share
    if shots is not None:
        metrics["exact_product_shots"] = shots
    if dressing is not None:
        metrics["dressing_only_share"] = dressing
    if uses is not None:
        metrics["max_uses_same_media"] = uses
    if media_share is not None:
        metrics["max_share_same_media"] = media_share
    if dressing is not None and _above(dressing, MAX_DRESSING_ONLY_SHARE):
        _add(reasons, "dressing_only_share")
    if _no_authentic(metrics):
        _add(reasons, "authentic_media_absent")
    if share is not None and _below(share, MIN_EXACT_PRODUCT_SHARE):
        _add(reasons, "exact_product_share")
    if shots is not None and shots + 1e-9 < MIN_EXACT_PRODUCT_SHOTS:
        _add(reasons, "exact_product_shots")
    if uses is not None and uses > MAX_USES_SAME_MEDIA + 1e-9:
        _add(reasons, "max_uses_same_media")
    if media_share is not None and _above(media_share, MAX_SHARE_SAME_MEDIA):
        _add(reasons, "max_share_same_media")


def _no_authentic(metrics):
    """Vrai si les plans eux-mêmes ne montrent aucun produit exact.

    Un seuil déclaré un peu bas reste le motif de ce seuil, pas une absence.
    """
    raw_share = metrics.get("_raw_exact_share")
    raw_shots = metrics.get("_raw_exact_shots")
    share_zero = raw_share is not None and raw_share <= 1e-9
    shots_zero = raw_shots is not None and raw_shots <= 1e-9
    return share_zero or shots_zero


def _judge_motion(qa, shots, reasons, metrics):
    if "motion" not in qa:
        metrics["static_over_limit"] = None
        return
    motion = qa.get("motion")
    if not isinstance(motion, list):
        _add(reasons, "missing_motion")
        return
    by_id = {}
    for item in motion:
        if not isinstance(item, dict) or "shot_id" not in item or not isinstance(item.get("static"), bool):
            _add(reasons, "missing_motion")
            continue
        by_id[item.get("shot_id")] = item
    over = 0
    seen = set()
    for shot in shots:
        if not isinstance(shot, dict):
            continue
        shot_id = shot.get("shot_id")
        seen.add(shot_id)
        item = by_id.get(shot_id)
        if item is None:
            _add(reasons, "missing_motion")
            continue
        if item.get("static") is not True:
            continue
        duration = _duration(shot)
        if duration is None or _above(duration, MAX_STATIC_SHOT_S):
            over += 1
            _add(reasons, "static_shot")
    metrics["static_over_limit"] = over


def _judge_overlap(qa, reasons, metrics):
    if "text_over_focus" not in qa:
        return
    rows = qa.get("text_over_focus")
    if not isinstance(rows, list):
        _add(reasons, "missing_text_over_focus")
        return
    worst = 0.0
    for item in rows:
        if not isinstance(item, dict) or "overlap_ratio" not in item:
            _add(reasons, "missing_overlap_ratio")
            continue
        ratio = _num(item.get("overlap_ratio"))
        if ratio is None:
            _add(reasons, "missing_overlap_ratio")
            continue
        if ratio > worst:
            worst = ratio
        if _above(ratio, MAX_FOCUS_OVERLAP):
            _add(reasons, "text_over_focus")
    metrics["max_overlap"] = worst


def _judge_cuts(qa, shots, reasons, metrics):
    if "cuts" not in qa:
        return
    cuts = qa.get("cuts")
    if not isinstance(cuts, list):
        _add(reasons, "missing_cuts")
        return
    needed = max(0, len([shot for shot in shots if isinstance(shot, dict)]) - 1)
    if len(cuts) < needed:
        _add(reasons, "missing_cuts")
    mid = 0
    worst = 0.0
    for item in cuts:
        if not isinstance(item, dict):
            _add(reasons, "missing_cuts")
            continue
        if "mid_word" not in item or not isinstance(item.get("mid_word"), bool):
            _add(reasons, "missing_mid_word")
        elif item.get("mid_word") is True:
            mid += 1
            _add(reasons, "cut_mid_word")
        if "offset_to_word_gap" not in item:
            _add(reasons, "missing_offset_to_word_gap")
            continue
        offset = _num(item.get("offset_to_word_gap"))
        if offset is None:
            _add(reasons, "missing_offset_to_word_gap")
            continue
        if abs(offset) > worst:
            worst = abs(offset)
        if _above(abs(offset), MAX_CUT_OFFSET_S):
            _add(reasons, "cut_offset")
    metrics["mid_word_cuts"] = mid
    metrics["max_cut_offset"] = worst


def _judge_truncation(qa, reasons, metrics):
    if "truncation" not in qa:
        return
    truncation = qa.get("truncation")
    if not isinstance(truncation, dict):
        _add(reasons, "missing_truncation")
        return
    _require_fields(truncation, TRUNCATION_FIELDS, reasons)
    title = truncation.get("title") if "title" in truncation else None
    cta = truncation.get("cta") if "cta" in truncation else None
    if "title" in truncation and not isinstance(title, bool):
        _add(reasons, "missing_title")
        title = None
    if "cta" in truncation and not isinstance(cta, bool):
        _add(reasons, "missing_cta")
        cta = None
    metrics["title_truncated"] = title
    metrics["cta_truncated"] = cta
    if title is True:
        _add(reasons, "title_truncated")
    if cta is True:
        _add(reasons, "cta_truncated")


def _public_metrics(metrics):
    return {
        name: value
        for name, value in metrics.items()
        if not str(name).startswith("_")
    }
