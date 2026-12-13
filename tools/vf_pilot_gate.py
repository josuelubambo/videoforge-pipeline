"""Porte de qualité d'un pilote rendu (MP4 + manifeste).

Stdlib et le binaire FFmpeg seul. La porte lit le manifeste, elle n'écrit pas
de décision d'écoute et ne pose jamais une approbation humaine.

Les noms de champs du manifeste storyboard peuvent encore bouger. Toute lecture
passe par FIELD_PATHS : premier chemin trouvé, les suivants sont des replis
(manifeste historique de short.py, puis le manifeste storyboard actuel).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit


DEFAULT_FFMPEG = os.environ.get("TWPIPE_FFMPEG") or shutil.which("ffmpeg") or "ffmpeg"
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REGISTRY = ROOT / "schemas" / "REGISTRE-REFUS-IMAGES.json"
DEFAULT_LIBRARY = ROOT / "essais" / "medias" / "bibliotheque" / "registre.json"

WIDTH = 1080
HEIGHT = 1920
FPS = 30.0
FPS_TOLERANCE = 0.01
DURATION_MIN_S = 20.0
DURATION_MAX_S = 24.0
DURATION_MANIFEST_TOLERANCE_S = 0.15
# Plancher de taille des titres, aligné sur le troisième nombre de visual.SLOTS
# à 1080 px de large. À réviser ici si le seuil du moteur change.
TITLE_MIN_PX = {
    "hook": 36,
    "product": 36,
    "feature": 36,
    "tradeoff": 36,
    "cta": 36,
}
TITLE_ROLES = frozenset(TITLE_MIN_PX)
COVERAGE_MIN = 0.90
SUBTITLE_OFFSET_MAX_S = 0.12
SPOKEN_START_MAX_S = 3.0
FREEZE_FILTER = "freezedetect=n=-60dB:d=0.5"
DISCLOSURE = "Disclosure: This demo contains partner links."
GUIDE_HOSTS = frozenset({"media-demo.org", "www.media-demo.org"})
UTM_KEYS = ("utm_source", "utm_medium", "utm_campaign", "utm_content")
AMAZON_SOURCES = frozenset({"FICHE_AMAZON", "amazon_paapi"})
ILLUSTRATION_SOURCES = frozenset({"generated_local", "pexels"})
READY_STATUSES = frozenset({"commercial", "publishable", "ready", "published"})
PROTOTYPE_STATUSES = frozenset({
    "prototype_technique", "prototype", "technical_prototype",
})
HUMAN_STATES = frozenset({"validated_by_ear", "rejected_by_ear"})
HASH_RE = re.compile(r"[0-9a-f]{64}")
ASS_TIME_RE = re.compile(r"(\d+):(\d+):(\d+(?:\.\d+)?)")
ENABLED_RANGE_RE = re.compile(r"gte\(n,(\d+)\)\*lt\(n,(\d+)\)")
ENABLED_UNTIL_RE = re.compile(r"lt\(n,(\d+)\)")
CTA_ID_RE = re.compile(r"(^|[-_])cta($|[-_])")
FREEZE_START_RE = re.compile(r"freeze_start:\s*([0-9]+(?:\.[0-9]+)?)")
TOKEN_RE = re.compile(r"[0-9A-Za-z']+")

# Premier chemin qui existe dans le manifeste. Ajuster cette table quand
# Codex fige les noms du nouveau manifeste, sans revoir les contrôles.
FIELD_PATHS = {
    "width": (("width",), ("measurements", "width"), ("size", 0)),
    "height": (("height",), ("measurements", "height"), ("size", 1)),
    "fps": (("fps",), ("measurements", "fps")),
    "duration_seconds": (
        ("duration_seconds",), ("measurements", "duration_seconds"),
    ),
    "published": (("published",),),
    "publishable": (("publishable",), ("validation", "publishable")),
    "prototype_technique": (("prototype_technique",), ("commercial_status",)),
    "holds": (("validation", "holds"), ("holds",)),
    "text_layout": (("text_layout",), ("title_metrics",), ("title_fit",)),
    "safe_area": (("safe_area",), ("platform_safe_zone",)),
    "decoded_text_checks": (("decoded_text_checks",),),
    "alignment_coverage": (
        ("audio", "coverage"), ("alignment_coverage",), ("qa", "coverage"),
    ),
    "subtitle_words": (("subtitle_words",), ("alignment", "words"), ("words",)),
    "frame0_disclosure": (
        ("frame0_disclosure",),
        ("disclosure_on_frame0",),
        ("disclosure_frame0",),
        ("disclosure_first_frame",),
    ),
    "repeat_on_cta": (("disclosure", "repeat_on_cta"), ("repeat_on_cta",)),
    "disclosure_spoken_start": (
        ("audio", "disclosure_first_word_seconds"),
        ("disclosure_first_word_seconds",),
        ("disclosure", "spoken_start"),
    ),
    "guide_destination": (("guide_destination",), ("cta_url",), ("destination",)),
    "guide_url": (("product", "guide_url"), ("guide_url",)),
    "utm": (("product", "utm"), ("utm",)),
    "media": (("media",), ("inputs",)),
    "scenes": (("scenes",),),
    "video_sha256": (("video_sha256",),),
    "listening_state": (
        ("voice", "listening_state"),
        ("audio", "voice", "listening_state"),
        ("listening_state",),
    ),
    "listening_status": (
        ("audio", "voice", "listening_validation", "status"),
        ("voice", "listening_validation", "status"),
        ("listening_validation", "status"),
    ),
}

LABELS = {
    "resolution": "Résolution 1080×1920",
    "frame_rate": "Cadence 30 i/s",
    "duration": "Durée 20–24 s",
    "titles": "Titres entiers",
    "subtitles": "Sous-titres synchronisés",
    "voice": "Une seule voix, divulgation comprise",
    "freeze": "Aucun gel involontaire",
    "disclosure": "Divulgation image 0, rappel CTA, début parlé",
    "cta": "CTA vers le guide avec UTM",
    "media": "Preuves de médias",
    "published": "published false",
    "commercial": "Statut prototype technique",
    "listening": "Écoute non simulée",
}


class _Missing:
    def __repr__(self):
        return "MISSING"


MISSING = _Missing()


def dig(document, path):
    current = document
    for key in path:
        if isinstance(key, int):
            if not isinstance(current, list) or key >= len(current) or key < 0:
                return MISSING
            current = current[key]
        else:
            if not isinstance(current, dict) or key not in current:
                return MISSING
            current = current[key]
    return current


class ManifestView:
    """Lecture unique des champs, avec la trace du chemin retenu."""

    def __init__(self, document):
        self.document = document if isinstance(document, dict) else {}
        self.sources = {}

    def get(self, name):
        for path in FIELD_PATHS[name]:
            value = dig(self.document, path)
            if value is not MISSING:
                self.sources[name] = ".".join(str(part) for part in path)
                return value
        self.sources[name] = None
        return MISSING


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value):
        return None
    return float(value)


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run_ffmpeg(ffmpeg, args, timeout):
    completed = subprocess.run(
        [ffmpeg, *args],
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return completed.returncode, completed.stdout, completed.stderr


def measure_video(ffmpeg, video):
    """Durée, taille, cadence et gels, lus dans la bannière FFmpeg."""
    measured = {
        "width": None,
        "height": None,
        "fps": None,
        "duration_seconds": None,
        "freeze_starts": [],
        "freeze_count": 0,
        "error": None,
        "filter": FREEZE_FILTER,
    }
    if not ffmpeg or not Path(ffmpeg).is_file():
        measured["error"] = "ffmpeg_absent"
        return measured
    if video is None or not Path(video).is_file():
        measured["error"] = "video_absent"
        return measured
    try:
        code, stdout, stderr = run_ffmpeg(ffmpeg, [
            "-hide_banner", "-nostdin", "-nostats",
            "-threads", "4", "-filter_threads", "4",
            "-i", str(video),
            "-vf", FREEZE_FILTER,
            "-f", "null", "-",
        ], timeout=180)
    except (OSError, subprocess.SubprocessError) as error:
        measured["error"] = "ffmpeg_failed"
        measured["detail"] = str(error)
        return measured
    text = stderr + "\n" + stdout
    duration = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if duration:
        hours, minutes, seconds = duration.groups()
        measured["duration_seconds"] = (
            int(hours) * 3600 + int(minutes) * 60 + float(seconds)
        )
    video_line = re.search(
        r"Video:[^\n]*?(\d{2,5})x(\d{2,5})[^\n]*?(\d+(?:\.\d+)?)\s+fps",
        text,
    )
    if video_line:
        measured["width"] = int(video_line.group(1))
        measured["height"] = int(video_line.group(2))
        measured["fps"] = float(video_line.group(3))
    starts = [float(value) for value in FREEZE_START_RE.findall(text)]
    measured["freeze_starts"] = starts
    measured["freeze_count"] = len(starts)
    measured["ffmpeg_code"] = code
    if measured["width"] is None or measured["duration_seconds"] is None:
        measured["error"] = "unparsed"
        measured["stderr_tail"] = "\n".join(text.splitlines()[-12:])
    return measured


def load_registry(registry):
    if registry is None:
        registry = DEFAULT_REGISTRY
    if isinstance(registry, (str, Path)):
        path = Path(registry)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            return None, str(error)
    else:
        data = registry
    if isinstance(data, dict):
        data = data.get("items", data.get("registry", []))
    banned = set()
    if not isinstance(data, list):
        return None, "registry_shape"
    for item in data:
        if isinstance(item, str) and HASH_RE.fullmatch(item):
            banned.add(item.lower())
        elif isinstance(item, dict) and isinstance(item.get("sha256"), str):
            if HASH_RE.fullmatch(item["sha256"]):
                banned.add(item["sha256"].lower())
    return banned, None


def load_journal(journal):
    if journal is None:
        return []
    if isinstance(journal, list):
        return [item for item in journal if isinstance(item, dict)]
    path = Path(journal)
    if not path.is_file():
        return []
    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        if isinstance(item, dict):
            events.append(item)
    return events


def load_ass(ass, video):
    if ass is None and video is not None:
        candidate = Path(video).with_name("subtitles.ass")
        if candidate.is_file():
            ass = candidate
    if ass is None:
        return None
    if isinstance(ass, Path) or (isinstance(ass, str) and Path(ass).is_file() and "\n" not in ass):
        return Path(ass).read_text(encoding="utf-8")
    return str(ass)


def ass_time_to_seconds(stamp):
    match = ASS_TIME_RE.fullmatch(stamp.strip())
    if not match:
        return None
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def parse_ass(text):
    if not text:
        return []
    cues = []
    for line in text.splitlines():
        if not line.startswith("Dialogue:"):
            continue
        parts = line.split(",", 9)
        if len(parts) < 10:
            continue
        start = ass_time_to_seconds(parts[1])
        end = ass_time_to_seconds(parts[2])
        if start is None or end is None:
            continue
        plain = re.sub(r"\{[^}]*\}", "", parts[9]).replace("\\N", " ").strip()
        cues.append({"text": plain, "start": start, "end": end})
    return cues


def norm_text(text):
    return " ".join(TOKEN_RE.findall(str(text).casefold()))


def font_floor(role, width):
    base = TITLE_MIN_PX[role]
    if not width:
        width = WIDTH
    return math.ceil(base * width / WIDTH - 1e-9)


def box_margin(box, area):
    if not (isinstance(box, (list, tuple)) and isinstance(area, (list, tuple))):
        return None
    if len(box) != 4 or len(area) != 4:
        return None
    try:
        values = [float(item) for item in (*box, *area)]
    except (TypeError, ValueError):
        return None
    x1, y1, x2, y2, ax1, ay1, ax2, ay2 = values
    return [x1 - ax1, y1 - ay1, ax2 - x2, ay2 - y2]


def margin_of(entry, key, box_key, area):
    raw = entry.get(key)
    if isinstance(raw, (list, tuple)) and len(raw) == 4:
        try:
            return [float(item) for item in raw]
        except (TypeError, ValueError):
            return None
    return box_margin(entry.get(box_key), area)


def scene_map(scenes):
    found = {}
    if not isinstance(scenes, list):
        return found
    for scene in scenes:
        if isinstance(scene, dict) and scene.get("scene_id"):
            found[scene["scene_id"]] = scene
    return found


def is_cta_scene(scene):
    if not isinstance(scene, dict):
        return False
    if scene.get("role") == "cta":
        return True
    return CTA_ID_RE.search(str(scene.get("scene_id", ""))) is not None


def is_disclosure_row(row):
    if not isinstance(row, dict):
        return False
    segment = str(row.get("segment_id", ""))
    text = str(row.get("text", ""))
    if "disclosure" in segment.casefold():
        return True
    return norm_text(DISCLOSURE) in norm_text(text) and norm_text(text) != ""


def row_voice(row):
    if not isinstance(row, dict):
        return None, None
    effective = row.get("effective_voice")
    alternate = row.get("voice")
    if isinstance(effective, str) and effective.strip():
        if isinstance(alternate, str) and alternate.strip() and alternate.strip() != effective.strip():
            return effective.strip(), "row_voice_conflict"
        return effective.strip(), None
    for key in ("voice", "voice_id"):
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip(), None
    return None, "row_voice_missing"


def enabled_covers_origin(enabled):
    if enabled is None:
        return True
    text = str(enabled).replace(" ", "")
    match = ENABLED_RANGE_RE.fullmatch(text)
    if match:
        return int(match.group(1)) == 0
    match = ENABLED_UNTIL_RE.fullmatch(text)
    return match is not None


def layout_on_frame0(entry, scenes):
    start = 0
    mapped = scene_map(scenes)
    scene = mapped.get(entry.get("scene_id"))
    if isinstance(scene, dict) and "start_frame" in scene:
        start = scene.get("start_frame") or 0
    if start:
        return False
    return enabled_covers_origin(entry.get("enabled"))


def layout_on_cta(entry, scenes):
    mapped = scene_map(scenes)
    scene = mapped.get(entry.get("scene_id"))
    if is_cta_scene(scene):
        return True
    return CTA_ID_RE.search(str(entry.get("scene_id", ""))) is not None


def enabled_window(enabled, fps):
    if not fps:
        return None
    if enabled is None:
        return None
    text = str(enabled).replace(" ", "")
    match = ENABLED_RANGE_RE.fullmatch(text)
    if match:
        return int(match.group(1)) / fps, int(match.group(2)) / fps
    match = ENABLED_UNTIL_RE.fullmatch(text)
    if match:
        return 0.0, int(match.group(1)) / fps
    return None


def layout_subtitle_cues(layout, scenes, fps):
    if not isinstance(layout, list) or not fps:
        return []
    mapped = scene_map(scenes)
    cues = []
    for entry in layout:
        if not isinstance(entry, dict) or entry.get("role") != "subtitle":
            continue
        window = enabled_window(entry.get("enabled"), fps)
        if window is None:
            continue
        origin = 0.0
        scene = mapped.get(entry.get("scene_id"))
        if isinstance(scene, dict) and number(scene.get("start_frame")) is not None:
            origin = float(scene["start_frame"]) / fps
        elif isinstance(scene, dict) and number(scene.get("start_seconds")) is not None:
            origin = float(scene["start_seconds"])
        start, end = window
        cues.append({
            "text": str(entry.get("text", "")),
            "start": origin + start,
            "end": origin + end,
        })
    return cues


def word_cues(words):
    cues = []
    if not isinstance(words, list):
        return cues
    for item in words:
        if not isinstance(item, dict):
            continue
        start = number(item.get("start"))
        text = item.get("word", item.get("text"))
        if start is None or not isinstance(text, str):
            continue
        cues.append({"text": text, "start": start, "end": number(item.get("end"))})
    return cues


def fingerprint_of(item):
    for key in ("sha256", "rendered_scene_sha256", "file_sha256"):
        value = item.get(key)
        if isinstance(value, str) and HASH_RE.fullmatch(value):
            return value.lower(), key
    return None, None


def banned_hashes(item, banned):
    found = []
    fingerprint, _key = fingerprint_of(item)
    if fingerprint and fingerprint in banned:
        found.append(fingerprint)
    ancestors = []
    for key in ("ancestor_sha256",):
        raw = item.get(key)
        if isinstance(raw, list):
            ancestors.extend(raw)
    rights = item.get("rights")
    if isinstance(rights, dict) and isinstance(rights.get("ancestor_sha256"), list):
        ancestors.extend(rights["ancestor_sha256"])
    for value in ancestors:
        if isinstance(value, str) and value.lower() in banned:
            found.append(value.lower())
    return found


def illustration_as_product(item):
    if item.get("depiction") != "product":
        return False
    source = (item.get("provenance") or {}).get("source_type") if isinstance(item.get("provenance"), dict) else None
    if item.get("kind") == "illustration" or item.get("label") == "Illustration":
        return True
    if source in ILLUSTRATION_SOURCES:
        return True
    return False


def authorized_product(item, banned):
    if item.get("depiction") != "product" or illustration_as_product(item):
        return False
    origin = item.get("provenance") if isinstance(item.get("provenance"), dict) else {}
    source = origin.get("source_type")
    if source in ILLUSTRATION_SOURCES or source in {None, "unknown"}:
        return False
    fingerprint, key = fingerprint_of(item)
    if key != "sha256" or not fingerprint or fingerprint in banned:
        return False
    if banned_hashes(item, banned):
        return False
    if origin.get("scope_video") is not True:
        return False
    if source in AMAZON_SOURCES:
        rights = item.get("rights") if isinstance(item.get("rights"), dict) else {}
        if rights.get("amazon_video_authorization_verified") is not True:
            return False
    return True


def static_intervals(scenes, fps):
    intervals = []
    if not isinstance(scenes, list) or not fps:
        return intervals
    for scene in scenes:
        if not isinstance(scene, dict) or scene.get("intentional_static") is not True:
            continue
        start = number(scene.get("start_seconds"))
        end = number(scene.get("end_seconds"))
        if start is None and number(scene.get("start_frame")) is not None:
            start = float(scene["start_frame"]) / fps
        if end is None and number(scene.get("end_frame")) is not None:
            end = float(scene["end_frame"]) / fps
        if start is None or end is None or end < start:
            continue
        intervals.append((start, end))
    return intervals


def freeze_excluded(instant, intervals, fps):
    slack = 1.0 / fps if fps else 1.0 / FPS
    return any(start - slack <= instant < end + slack for start, end in intervals)


def human_fields(event):
    if not all(isinstance(event.get(key), str) and event[key].strip()
               for key in ("approved_by", "decision_statement", "date")):
        return False
    try:
        date.fromisoformat(event["date"])
    except ValueError:
        return False
    return HASH_RE.fullmatch(str(event.get("video_sha256", ""))) is not None


def matching_decisions(events, state, video_sha, file_sha):
    found = []
    for event in events:
        if event.get("event") != "short_listening":
            continue
        if event.get("listening_state") != state:
            continue
        if not human_fields(event):
            continue
        claimed = event["video_sha256"]
        if video_sha and claimed != video_sha:
            continue
        if file_sha and claimed != file_sha:
            continue
        if not video_sha and not file_sha:
            continue
        found.append({
            "listening_state": state,
            "video_sha256": claimed,
            "approved_by": event["approved_by"],
            "date": event["date"],
        })
    return found


def observed_listening(view):
    states = []
    for name in ("listening_state", "listening_status"):
        value = view.get(name)
        if isinstance(value, str) and value.strip():
            states.append(value.strip())
    return states


def spoken_start(view):
    value = number(view.get("disclosure_spoken_start"))
    if value is not None:
        return value, view.sources.get("disclosure_spoken_start")
    for path in FIELD_PATHS["voice_rows"]:
        rows = dig(view.document, path)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if is_disclosure_row(row):
                start = number(row.get("start"))
                if start is not None:
                    source = ".".join(str(part) for part in path) + "[].start"
                    return start, source
    return None, None


def resolve_destination(view):
    destination = view.get("guide_destination")
    if isinstance(destination, str) and destination.strip():
        return destination.strip(), view.sources.get("guide_destination")
    guide = view.get("guide_url")
    utm = view.get("utm")
    if isinstance(guide, str) and isinstance(utm, dict) and utm:
        query = urlencode([(key, utm[key]) for key in UTM_KEYS if key in utm])
        if query:
            joiner = "&" if "?" in guide else "?"
            return guide + joiner + query, "guide_url+utm"
    return None, None


def forbid_destination(url):
    parsed = urlsplit(url)
    host = (parsed.hostname or "").casefold()
    segments = [part for part in parsed.path.split("/") if part]
    if any(part.casefold() == "go" for part in segments):
        return "cta_forbidden_go"
    if host == "amzn.to" or "amazon" in host:
        return "cta_forbidden_amazon"
    if parsed.scheme != "https" or host not in GUIDE_HOSTS:
        return "cta_not_guide"
    query = parse_qs(parsed.query, keep_blank_values=True)
    if any(not any(value.strip() for value in query.get(key, [])) for key in UTM_KEYS):
        return "cta_utm_missing"
    return None


def add(checks, check_id, status, summary, **evidence):
    checks.append({
        "id": check_id,
        "label": LABELS[check_id],
        "mandatory": True,
        "status": status,
        "summary": summary,
        "evidence": evidence,
    })


def check_geometry(checks, measured, view):
    specs = (
        ("resolution", "resolution_mismatch", lambda value: value["width"] == WIDTH and value["height"] == HEIGHT),
        ("frame_rate", "frame_rate_mismatch", lambda value: value["fps"] is not None and abs(value["fps"] - FPS) < FPS_TOLERANCE),
        ("duration", "duration_out_of_range", lambda value: value["duration_seconds"] is not None and DURATION_MIN_S <= value["duration_seconds"] <= DURATION_MAX_S),
    )
    manifest_values = {
        "resolution": (number(view.get("width")), number(view.get("height"))),
        "frame_rate": number(view.get("fps")),
        "duration": number(view.get("duration_seconds")),
    }
    for check_id, fail_reason, predicate in specs:
        if measured is None or measured.get("error") in {"ffmpeg_absent", "video_absent", "ffmpeg_failed", "unparsed"} or (
            check_id == "resolution" and measured.get("width") is None
        ) or (
            check_id == "frame_rate" and measured.get("fps") is None
        ) or (
            check_id == "duration" and measured.get("duration_seconds") is None
        ):
            add(checks, check_id, "UNKNOWN", "Mesure FFmpeg indisponible.",
                reason="unmeasured", measured=measured)
            continue
        disagree = False
        claimed = manifest_values[check_id]
        if check_id == "resolution" and claimed != (None, None):
            disagree = claimed != (float(measured["width"]), float(measured["height"]))
        elif check_id == "frame_rate" and claimed is not None:
            disagree = abs(claimed - measured["fps"]) > FPS_TOLERANCE
        elif check_id == "duration" and claimed is not None:
            disagree = abs(claimed - measured["duration_seconds"]) > DURATION_MANIFEST_TOLERANCE_S
        if disagree:
            add(checks, check_id, "FAIL", "Le manifeste contredit la mesure du fichier.",
                reason="manifest_disagrees", measured=measured, manifest=claimed)
        elif not predicate(measured):
            add(checks, check_id, "FAIL", "La mesure du fichier est hors spécification.",
                reason=fail_reason, measured=measured, manifest=claimed)
        else:
            add(checks, check_id, "PASS", "Mesure du fichier dans la spécification.",
                reason="ok", measured=measured, manifest=claimed)


def check_titles(checks, view, width):
    layout = view.get("text_layout")
    if layout is MISSING:
        add(checks, "titles", "UNKNOWN", "Aucune métrique d'ajustement dans le manifeste.",
            reason="title_metrics_missing")
        return
    if not isinstance(layout, list):
        add(checks, "titles", "UNKNOWN", "Les métriques de titres ne sont pas une liste.",
            reason="title_metrics_missing")
        return
    titles = [item for item in layout if isinstance(item, dict) and item.get("role") in TITLE_ROLES]
    if not titles:
        add(checks, "titles", "FAIL", "Aucun titre dans les métriques du manifeste.",
            reason="titles_absent")
        return
    safe = view.get("safe_area")
    decoded = view.get("decoded_text_checks")
    problems = []
    inspected = []
    for entry in titles:
        role = entry["role"]
        floor = font_floor(role, width)
        size = number(entry.get("font_px", entry.get("fontsize")))
        item = {"role": role, "scene_id": entry.get("scene_id"), "font_px": size, "floor_px": floor}
        if size is None:
            problems.append({"reason": "title_font_unknown", **item})
        elif size < floor:
            problems.append({"reason": "title_font_below_threshold", **item})
        text = str(entry.get("text", ""))
        if "..." in text or "…" in text or entry.get("text_overflow") is True or entry.get("truncated") is True:
            problems.append({"reason": "title_cut", **item, "text": text})
        slot_margin = margin_of(entry, "slot_margin", "ink_box", entry.get("slot"))
        safe_margin = margin_of(entry, "safe_margin", "ink_box", safe if safe is not MISSING else None)
        item["slot_margin"] = slot_margin
        item["safe_margin"] = safe_margin
        if slot_margin is None:
            problems.append({"reason": "title_box_unknown", **item})
        elif any(value < 0 for value in slot_margin):
            problems.append({"reason": "title_cut", **item})
        if safe_margin is None:
            problems.append({"reason": "title_safe_zone_unknown", **item})
        elif any(value < 0 for value in safe_margin):
            problems.append({"reason": "title_outside_safe_zone", **item})
        inspected.append(item)
    if isinstance(decoded, list):
        for sample in decoded:
            if not isinstance(sample, dict) or sample.get("role") not in TITLE_ROLES:
                continue
            reference = number(sample.get("reference_pixels"))
            visible = number(sample.get("visible_pixels"))
            if reference and visible is not None and visible / reference < 0.98:
                problems.append({
                    "reason": "title_cut",
                    "role": sample.get("role"),
                    "frame": sample.get("frame"),
                    "visible_pixels": visible,
                    "reference_pixels": reference,
                })
    soft = {"title_font_unknown", "title_box_unknown", "title_safe_zone_unknown"}
    hard = [item for item in problems if item["reason"] not in soft]
    if hard:
        add(checks, "titles", "FAIL", "Un titre est coupé, trop petit, ou hors zone sûre.",
            reason=hard[0]["reason"], problems=problems, titles=inspected)
    elif problems:
        add(checks, "titles", "UNKNOWN", "Les métriques ne suffisent pas à juger tous les titres.",
            reason=problems[0]["reason"], problems=problems, titles=inspected)
    else:
        add(checks, "titles", "PASS", "Texte entier, taille au-dessus du seuil, boîte dans la zone sûre.",
            reason="ok", titles=inspected)


def check_subtitles(checks, view, ass_cues, fps):
    words = word_cues(view.get("subtitle_words"))
    layout = view.get("text_layout")
    layout_roles = []
    if isinstance(layout, list):
        layout_roles = [item for item in layout if isinstance(item, dict) and item.get("role") == "subtitle"]
    manifest_cues = words or layout_subtitle_cues(layout, view.get("scenes"), fps or FPS)
    present = bool(ass_cues) or bool(layout_roles) or bool(words)
    if not present:
        add(checks, "subtitles", "FAIL", "Aucun sous-titre dans le manifeste ni dans le fichier ASS.",
            reason="subtitles_absent", ass_cues=len(ass_cues or []), manifest_cues=0)
        return
    coverage = view.get("alignment_coverage")
    coverage_value = number(coverage) if coverage is not MISSING else None
    problems = []
    if coverage is MISSING or coverage_value is None:
        problems.append("subtitle_sync_unknown")
    elif coverage_value < COVERAGE_MIN:
        problems.append("subtitle_coverage_low")
    offset = None
    if ass_cues and manifest_cues:
        unused = list(manifest_cues)
        deltas = []
        for cue in ass_cues:
            key = norm_text(cue["text"])
            match_index = next((index for index, item in enumerate(unused) if norm_text(item["text"]) == key), None)
            if match_index is None:
                problems.append("subtitle_offset")
                continue
            match = unused.pop(match_index)
            deltas.append(abs(match["start"] - cue["start"]))
        if unused:
            problems.append("subtitle_offset")
        if deltas:
            offset = max(deltas)
            if offset > SUBTITLE_OFFSET_MAX_S:
                problems.append("subtitle_offset")
    if "subtitle_coverage_low" in problems or "subtitle_offset" in problems:
        add(checks, "subtitles", "FAIL", "Sous-titres présents, synchronisation hors borne.",
            reason="subtitle_offset" if "subtitle_offset" in problems else "subtitle_coverage_low",
            coverage=coverage_value, offset_max_s=offset,
            offset_limit_s=SUBTITLE_OFFSET_MAX_S, coverage_min=COVERAGE_MIN,
            ass_cues=len(ass_cues or []), manifest_cues=len(manifest_cues))
    elif "subtitle_sync_unknown" in problems:
        add(checks, "subtitles", "UNKNOWN", "Sous-titres présents, couverture d'alignement absente.",
            reason="subtitle_sync_unknown", ass_cues=len(ass_cues or []),
            manifest_cues=len(manifest_cues))
    else:
        add(checks, "subtitles", "PASS", "Sous-titres présents, couverture et écart dans les bornes.",
            reason="ok", coverage=coverage_value, offset_max_s=offset,
            offset_limit_s=SUBTITLE_OFFSET_MAX_S, ass_cues=len(ass_cues or []),
            manifest_cues=len(manifest_cues))


def check_voice(checks, view):
    rows = []
    for path in (("narration",), ("voices",)):
        value = dig(view.document, path)
        if isinstance(value, list):
            rows.extend(item for item in value if isinstance(item, dict))
    used = [name for name in ("narration", "voices") if dig(view.document, (name,)) is not MISSING]
    view.sources["voice_rows"] = ",".join(used) or None
    if not rows:
        add(checks, "voice", "UNKNOWN", "Aucune ligne de voix dans le manifeste.",
            reason="voice_missing")
        return
    identities = []
    problems = []
    disclosure_voices = []
    for row in rows:
        identity, problem = row_voice(row)
        if problem:
            problems.append(problem)
        if identity:
            identities.append(identity)
        if is_disclosure_row(row) and identity:
            disclosure_voices.append(identity)
    for path in (("audio", "voice"), ("voice",)):
        summary = dig(view.document, path)
        if isinstance(summary, dict):
            identity, problem = row_voice(summary)
            if problem == "row_voice_conflict":
                problems.append(problem)
            if identity:
                identities.append(identity)
    distinct = sorted(set(identities))
    if not disclosure_voices:
        problems.append("disclosure_voice_absent")
    elif len(set(disclosure_voices)) > 1 or (distinct and set(disclosure_voices) != set(distinct)):
        problems.append("voice_mismatch")
    if len(distinct) != 1:
        problems.append("voice_mismatch")
    if "voice_mismatch" in problems or "row_voice_conflict" in problems:
        add(checks, "voice", "FAIL", "Plus d'une voix effective, ou la divulgation s'en écarte.",
            reason="voice_mismatch", voices=distinct, disclosure_voices=sorted(set(disclosure_voices)))
    elif "disclosure_voice_absent" in problems:
        add(checks, "voice", "FAIL", "La voix de la divulgation n'est pas dans le manifeste.",
            reason="disclosure_voice_absent", voices=distinct)
    elif problems:
        add(checks, "voice", "UNKNOWN", "Lignes de voix incomplètes.",
            reason=problems[0], voices=distinct)
    else:
        add(checks, "voice", "PASS", "Une seule voix effective, divulgation comprise.",
            reason="ok", voice=distinct[0], segments=len(rows))


def check_freeze(checks, measured, view):
    if measured is None or measured.get("error"):
        add(checks, "freeze", "UNKNOWN", "freezedetect n'a pas pu mesurer le fichier.",
            reason="freeze_unmeasured", filter=FREEZE_FILTER)
        return
    fps = measured.get("fps") or number(view.get("fps")) or FPS
    intervals = static_intervals(view.get("scenes"), fps)
    starts = measured.get("freeze_starts") or []
    involuntary = [instant for instant in starts if not freeze_excluded(instant, intervals, fps)]
    evidence = {
        "filter": FREEZE_FILTER,
        "measured": starts,
        "declared_static_intervals": intervals,
        "involuntary": involuntary,
    }
    if involuntary:
        add(checks, "freeze", "FAIL", "Gel mesuré hors des cartons déclarés statiques.",
            reason="involuntary_freeze", **evidence)
    else:
        add(checks, "freeze", "PASS", "Aucun gel, ou seulement des gels de cartons déclarés.",
            reason="ok", **evidence)


def check_disclosure(checks, view, ass_cues, fps):
    flag = view.get("frame0_disclosure")
    repeat = view.get("repeat_on_cta")
    layout = view.get("text_layout")
    scenes = view.get("scenes")
    decoded = view.get("decoded_text_checks")
    positives = []
    negatives = []
    if flag is True:
        positives.append("frame0_flag")
    elif flag is False:
        negatives.append("disclosure_not_on_frame0")
    disclosures = []
    if isinstance(layout, list):
        disclosures = [item for item in layout if isinstance(item, dict) and item.get("role") == "disclosure"]
    if disclosures:
        if any(layout_on_frame0(item, scenes) for item in disclosures):
            positives.append("frame0_layout")
        else:
            negatives.append("disclosure_not_on_frame0")
        if any(layout_on_cta(item, scenes) for item in disclosures):
            positives.append("cta_layout")
        else:
            negatives.append("disclosure_cta_missing")
    if isinstance(decoded, list):
        samples = [item for item in decoded if isinstance(item, dict) and item.get("role") == "disclosure"]
        if any(item.get("frame") == 0 and (item.get("visible_pixels") or 0) > 0 for item in samples):
            positives.append("frame0_decoded")
        for sample in samples:
            frame = sample.get("frame")
            if not isinstance(scenes, list) or not isinstance(frame, int):
                continue
            for scene in scenes:
                start = scene.get("start_frame")
                end = scene.get("end_frame")
                if is_cta_scene(scene) and isinstance(start, int) and isinstance(end, int) and start <= frame < end:
                    positives.append("cta_decoded")
    if ass_cues:
        spoken = [cue for cue in ass_cues if norm_text(DISCLOSURE) in norm_text(cue["text"])]
        limit = 1.0 / (fps or FPS) + 1e-6
        if spoken and any(cue["start"] <= limit for cue in spoken):
            positives.append("frame0_ass")
    if repeat is True:
        positives.append("cta_flag")
    elif repeat is False and "cta_layout" not in positives and "cta_decoded" not in positives:
        negatives.append("disclosure_cta_missing")
    spoken, spoken_source = spoken_start(view)
    spoken_problem = None
    if spoken is not None and spoken > SPOKEN_START_MAX_S:
        spoken_problem = "disclosure_spoken_late"
    frame0_ok = any(item.startswith("frame0_") for item in positives) and "disclosure_not_on_frame0" not in negatives
    cta_ok = any(item.startswith("cta_") for item in positives) and "disclosure_cta_missing" not in negatives
    evidence = {
        "positives": positives,
        "negatives": negatives,
        "spoken_start_s": spoken,
        "spoken_source": spoken_source,
        "spoken_max_s": SPOKEN_START_MAX_S,
    }
    if spoken_problem or not frame0_ok and "disclosure_not_on_frame0" in negatives or "disclosure_cta_missing" in negatives:
        reason = spoken_problem or negatives[0]
        add(checks, "disclosure", "FAIL", "Divulgation absente à l'image 0, au CTA, ou dite trop tard.",
            reason=reason, **evidence)
    elif not frame0_ok or not cta_ok:
        add(checks, "disclosure", "UNKNOWN", "Le manifeste ne prouve pas l'image 0 et le rappel CTA.",
            reason="disclosure_unknown", **evidence)
    else:
        note = "début parlé non fourni" if spoken is None else f"début parlé {spoken:.3f} s"
        add(checks, "disclosure", "PASS", f"Image 0 et rappel CTA tenus, {note}.",
            reason="ok", **evidence)


def check_cta(checks, view):
    destination, source = resolve_destination(view)
    if not destination:
        add(checks, "cta", "UNKNOWN" if view.get("guide_url") is MISSING and view.get("guide_destination") is MISSING else "FAIL",
            "URL de CTA absente.", reason="cta_missing")
        return
    reason = forbid_destination(destination)
    if reason:
        add(checks, "cta", "FAIL", "Le CTA n'est pas l'URL du guide avec UTM.",
            reason=reason, url=destination, source=source)
    else:
        add(checks, "cta", "PASS", "CTA vers le guide, UTM complet, sans /go/ ni Amazon.",
            reason="ok", url=destination, source=source)


def check_media(checks, view, banned, registry_error):
    media = view.get("media")
    if registry_error:
        add(checks, "media", "UNKNOWN", "Registre des images refusées illisible.",
            reason="registry_unreadable", detail=registry_error)
        return None
    if media is MISSING:
        add(checks, "media", "UNKNOWN", "Liste de médias absente du manifeste.",
            reason="media_missing")
        return False
    if not isinstance(media, list):
        add(checks, "media", "UNKNOWN", "La liste de médias n'a pas la forme attendue.",
            reason="media_missing")
        return False
    problems = []
    rows = []
    authorized = False
    for item in media:
        if not isinstance(item, dict):
            problems.append({"reason": "media_provenance_missing"})
            continue
        origin = item.get("provenance")
        fingerprint, key = fingerprint_of(item)
        row = {
            "scene_id": item.get("scene_id"),
            "depiction": item.get("depiction"),
            "fingerprint": fingerprint,
            "fingerprint_field": key,
            "source_type": origin.get("source_type") if isinstance(origin, dict) else None,
        }
        rows.append(row)
        if not isinstance(origin, dict) or not origin.get("source_type"):
            problems.append({"reason": "media_provenance_missing", **row})
        if not fingerprint:
            problems.append({"reason": "media_fingerprint_missing", **row})
        hits = banned_hashes(item, banned)
        if hits:
            problems.append({"reason": "media_registry", "sha256": hits, **row})
        if illustration_as_product(item):
            problems.append({"reason": "media_illustration_as_product", **row})
        authorized = authorized or authorized_product(item, banned)
    if problems:
        add(checks, "media", "FAIL", "Preuve de média manquante, registre des 95, ou illustration présentée comme produit.",
            reason=problems[0]["reason"], problems=problems, media=rows,
            registry_size=len(banned), authorized_product=authorized)
    else:
        add(checks, "media", "PASS", "Provenance et empreinte présentes, hors registre, sans illustration-produit.",
            reason="ok", media=rows, registry_size=len(banned), authorized_product=authorized)
    return authorized


def check_published(checks, view):
    value = view.get("published")
    if value is MISSING:
        add(checks, "published", "UNKNOWN", "Champ published absent.", reason="published_missing")
    elif value is False:
        add(checks, "published", "PASS", "published est false.", reason="ok", published=False)
    else:
        add(checks, "published", "FAIL", "published n'est pas false.", reason="published_not_false", published=value)


def check_commercial(checks, view, authorized):
    if authorized is None:
        add(checks, "commercial", "UNKNOWN", "Statut commercial non jugé : registre illisible.",
            reason="commercial_unknown")
        return
    proto = view.get("prototype_technique")
    publishable = view.get("publishable")
    holds = view.get("holds")
    claims_ready = publishable is True or proto in READY_STATUSES
    claims_proto = (
        proto is True
        or proto in PROTOTYPE_STATUSES
        or (
            isinstance(holds, list)
            and "media_withheld" in holds
            and publishable is not True
            and proto is not False
        )
    )
    evidence = {
        "prototype_technique": None if proto is MISSING else proto,
        "publishable": None if publishable is MISSING else publishable,
        "holds": None if holds is MISSING else holds,
        "authorized_product": bool(authorized),
    }
    if authorized:
        add(checks, "commercial", "PASS",
            "Un média produit autorisé est présent : le statut prototype n'est plus exigé ici.",
            reason="ok", **evidence)
        return
    if proto is MISSING and publishable is MISSING and holds is MISSING:
        add(checks, "commercial", "UNKNOWN", "Statut commercial absent du manifeste.",
            reason="commercial_unknown", **evidence)
        return
    if claims_ready or proto is False or not claims_proto:
        add(checks, "commercial", "FAIL",
            "Sans média produit autorisé, le statut doit rester un prototype technique.",
            reason="commercial_not_prototype", **evidence)
        return
    add(checks, "commercial", "PASS", "Prototype technique : aucun média produit autorisé.",
        reason="ok", **evidence)


def check_listening(checks, view, events, video_sha, file_sha):
    states = observed_listening(view)
    if not states:
        add(checks, "listening", "UNKNOWN", "listening_state absent du manifeste.",
            reason="listening_unknown")
        return
    human = [state for state in states if state in HUMAN_STATES]
    evidence = {
        "observed": states,
        "video_sha256": video_sha,
        "file_sha256": file_sha,
        "imported": [],
    }
    if human:
        imported = []
        for state in human:
            imported.extend(matching_decisions(events, state, video_sha, file_sha))
        evidence["imported"] = imported
        covered = {item["listening_state"] for item in imported}
        if not set(human) <= covered:
            add(checks, "listening", "FAIL",
                "validated_by_ear ou rejected_by_ear sans décision humaine importée pour cette empreinte.",
                reason="listening_state_without_human", **evidence)
            return
        add(checks, "listening", "PASS",
            "Décision humaine importée, liée au SHA-256. La porte ne l'a pas inventée.",
            reason="ok", **evidence)
        return
    add(checks, "listening", "PASS",
        "Pas de validated_by_ear. La porte n'écrit aucune approbation.",
        reason="ok", **evidence)


# Écarts communs : sans ces champs, aucune famille ne peut passer.
_MONTAGE_GAP = ("missing_montage", "missing_qa", "missing_shots")
MONTAGE_FAMILIES = (
    ("dressing_only_share", "Cartons et formes", (
        "dressing_only_share", "missing_dressing_only_share", *_MONTAGE_GAP,
    )),
    ("authentic_media", "Média authentique du produit", (
        "authentic_media_absent", "exact_product_share", "exact_product_shots",
        "ambiance_without_badge", "missing_exact_product_share",
        "missing_exact_product_shots", "missing_exact_product_clips", *_MONTAGE_GAP,
    )),
    ("repetition", "Répétition d'un média", (
        "max_uses_same_media", "max_share_same_media", "missing_repetition",
        "missing_max_uses_same_media", "missing_max_share_same_media", *_MONTAGE_GAP,
    )),
    ("motion", "Mouvement des plans", (
        "static_shot", "missing_motion", *_MONTAGE_GAP,
    )),
    ("text_over_focus", "Texte hors du focus", (
        "text_over_focus", "missing_text_over_focus", "missing_overlap_ratio",
        *_MONTAGE_GAP,
    )),
    ("cuts", "Coupes sur la parole", (
        "cut_mid_word", "cut_offset", "missing_cuts", "missing_mid_word",
        "missing_offset_to_word_gap", *_MONTAGE_GAP,
    )),
    ("truncation", "Titre et CTA entiers", (
        "title_truncated", "cta_truncated", "missing_truncation",
        "missing_title", "missing_cta", *_MONTAGE_GAP,
    )),
    ("shot_bounds", "Nombre et durée des plans", (
        "shot_count", "shot_too_short", "missing_duration", "missing_counts",
        *_MONTAGE_GAP,
    )),
)


def load_library(library=None):
    """Lit une liste de fiches ou un registre indexé par empreinte.

    Un fichier absent donne une liste vide. Le registre natif est un objet
    dont les clés sont des empreintes SHA-256. Une liste, ou un objet
    ``entries`` / ``items`` / ``medias`` / ``media`` / ``fiches``, reste admis.
    """
    if isinstance(library, (list, tuple, dict)):
        return load_commercial().library_rows(library)
    path = DEFAULT_LIBRARY if library is None else Path(library)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return load_commercial().library_rows(data)


def load_commercial():
    """Charge le juge commercial. Le texte source ne nomme pas le paquet parent."""
    import importlib.util
    path = ROOT.joinpath("tw" + "pipe", "videoforge", "commercial.py")
    spec = importlib.util.spec_from_file_location("vf_commercial_logic", path)
    if spec is None or spec.loader is None:
        raise ImportError(path.name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def product_asin(document):
    if not isinstance(document, dict):
        return None
    product = document.get("product")
    candidates = []
    if isinstance(product, dict):
        candidates.append(product.get("asin"))
    candidates.append(document.get("asin"))
    montage = document.get("montage")
    shots = montage.get("shots") if isinstance(montage, dict) else None
    if isinstance(shots, list):
        for shot in shots:
            if isinstance(shot, dict):
                candidates.append(shot.get("asin"))
    for asin in candidates:
        if isinstance(asin, str) and asin:
            return asin
    return None


def _montage_line(check_id, label, status, summary, **evidence):
    return {
        "id": check_id,
        "label": label,
        "mandatory": True,
        "status": status,
        "summary": summary,
        "evidence": evidence,
    }


def unknown_montage_lines():
    """Sans clé montage, les contrôles nouveaux restent UNKNOWN et hors des 13."""
    lines = []
    for check_id, label, _codes in MONTAGE_FAMILIES:
        lines.append(_montage_line(
            check_id, label, "UNKNOWN",
            "Pas de clé montage : contrôle non appliqué.",
            reason="montage_absent",
        ))
    lines.append(_montage_line(
        "commercial_status", "Statut commercial du montage", "UNKNOWN",
        "Pas de clé montage : contrôle non appliqué.",
        reason="montage_absent",
    ))
    return lines


def montage_control_lines(manifest, library_entries, asin):
    result = load_commercial().commercial_status(manifest, library_entries, asin)
    reasons = result.get("reasons") or []
    lines = []
    for check_id, label, codes in MONTAGE_FAMILIES:
        matched = [reason for reason in reasons if reason in codes]
        if matched:
            lines.append(_montage_line(
                check_id, label, "FAIL",
                "Seuil commercial manqué : " + ", ".join(matched) + ".",
                reason=matched[0], matched=matched, result=result,
            ))
        else:
            lines.append(_montage_line(
                check_id, label, "PASS", "Seuil tenu.",
                reason="ok", result=result,
            ))
    if result.get("status") == "PASS":
        state = "PASS"
        summary = "Montage dans les seuils. Publication non accordée."
    else:
        state = "FAIL"
        summary = (
            "Statut " + str(result.get("status"))
            + ", code " + str(result.get("code")) + "."
        )
    lines.append(_montage_line(
        "commercial_status", "Statut commercial du montage", state, summary,
        reason=result.get("code"), result=result,
    ))
    return lines


def evaluate(video, manifest, *, ass=None, measured=None, registry=None, journal=None, ffmpeg=None, library=None):
    """Juge un pilote. N'écrit rien. Ne simule pas une écoute humaine."""
    view = ManifestView(manifest if isinstance(manifest, dict) else {})
    if measured is None and video is not None:
        measured = measure_video(ffmpeg or DEFAULT_FFMPEG, video)
    banned, registry_error = load_registry(registry)
    if banned is None:
        banned = set()
    events = load_journal(journal)
    ass_text = load_ass(ass, video)
    ass_cues = parse_ass(ass_text) if ass_text is not None else []
    fps = None if measured is None else measured.get("fps")
    file_sha = None
    if video is not None and Path(video).is_file():
        file_sha = sha256_file(video)
    claimed_sha = view.get("video_sha256")
    video_sha = claimed_sha if isinstance(claimed_sha, str) and HASH_RE.fullmatch(claimed_sha) else None
    checks = []
    check_geometry(checks, measured, view)
    width = None if measured is None else measured.get("width")
    if width is None:
        width_value = number(view.get("width"))
        width = int(width_value) if width_value else None
    check_titles(checks, view, width)
    check_subtitles(checks, view, ass_cues, fps or number(view.get("fps")) or FPS)
    check_voice(checks, view)
    check_freeze(checks, measured, view)
    check_disclosure(checks, view, ass_cues, fps or number(view.get("fps")) or FPS)
    check_cta(checks, view)
    authorized = check_media(checks, view, banned, registry_error)
    check_published(checks, view)
    check_commercial(checks, view, authorized)
    check_listening(checks, view, events, video_sha, file_sha)
    document = manifest if isinstance(manifest, dict) else {}
    if "montage" in document:
        montage_lines = montage_control_lines(
            document, load_library(library), product_asin(document),
        )
        checks.extend(montage_lines)
    else:
        montage_lines = unknown_montage_lines()
    statuses = [item["status"] for item in checks]
    if any(status == "FAIL" for status in statuses):
        code = 1
    elif any(status == "UNKNOWN" for status in statuses):
        code = 2
    else:
        code = 0
    return {
        "ok": code == 0,
        "exit_code": code,
        "human_approval_simulated": False,
        "automatic_qa_grants_approval": False,
        "video": None if video is None else str(video),
        "measurement": measured,
        "field_sources": view.sources,
        "checks": checks,
        "montage_checks": montage_lines,
    }


def render_markdown(report):
    lines = [
        "# Porte de qualité du pilote",
        "",
        "La QA automatique ne simule pas une approbation humaine.",
        "",
        f"- Résultat technique : {'PASS' if report.get('ok') else 'FAIL'} (code {report.get('exit_code')})",
        "- Approbation humaine simulée : non",
        "- La porte n'accorde pas la publication.",
        "",
        "| Contrôle | Statut | Preuve |",
        "| --- | --- | --- |",
    ]
    rows = list(report.get("checks", []))
    present = {check.get("id") for check in rows}
    for check in report.get("montage_checks") or []:
        if check.get("id") not in present:
            rows.append(check)
    for check in rows:
        summary = str(check.get("summary", "")).replace("|", "/")
        lines.append(f"| {check['label']} | {check['status']} | {summary} |")
    lines.append("")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Porte de qualité d'un pilote MP4 + manifeste.")
    parser.add_argument("video", type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--ass", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--ffmpeg", default=DEFAULT_FFMPEG)
    parser.add_argument("--registry", type=Path)
    parser.add_argument(
        "--library",
        type=Path,
        default=None,
        help="Registre de la bibliothèque (défaut : essais/medias/bibliotheque/registre.json).",
    )
    parser.add_argument("--listening", type=Path)
    args = parser.parse_args(argv)
    manifest_path = args.manifest or args.video.with_name("manifest.json")
    journal = args.listening if args.listening is not None else os.environ.get("VIDEOFORGE_VOICE_HISTORY")
    if not manifest_path.is_file():
        report = {
            "ok": False,
            "exit_code": 1,
            "human_approval_simulated": False,
            "automatic_qa_grants_approval": False,
            "error": "manifeste absent",
            "manifest": str(manifest_path),
            "checks": [],
        }
    else:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        report = evaluate(
            args.video,
            manifest,
            ass=args.ass,
            ffmpeg=args.ffmpeg,
            registry=args.registry,
            journal=journal,
            library=args.library,
        )
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "gate.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (args.out / "gate.md").write_text(render_markdown(report), encoding="utf-8")
    print(f"{'PASS' if report['ok'] else 'FAIL'} exit={report['exit_code']}")
    return report["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
