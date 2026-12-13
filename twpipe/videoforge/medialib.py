"""Local, content-addressed media with explicit admission evidence."""
from contextlib import contextmanager
from datetime import date
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.parse import urlsplit

from . import visual, voice
from .media import REGISTRY as REFUSALS
from .provenance import digest, open_regular

ROOT = Path(__file__).resolve().parents[2]
FFMPEG = os.environ.get("TWPIPE_FFMPEG") or shutil.which("ffmpeg") or "ffmpeg"
STAGING_UPLOADS = Path(os.environ.get("TWPIPE_STAGING_UPLOADS", "/var/lib/videoforge/uploads"))
FORMATS = {"jpg": "mjpeg", "jpeg": "mjpeg", "png": "png", "webp": "webp",
           "mp4": "h264", "mov": "h264", "webm": "vp9", "mkv": "h264"}
PHOTOS = {"jpg", "jpeg", "png", "webp"}
PROVIDERS = set("pexels pixabay mixkit coverr wikimedia openverse manufacturer owner".split())
SHA = re.compile(r"[0-9a-f]{64}")


class MediaRefusal(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def require(condition, code):
    if not condition:
        raise MediaRefusal(code)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def check_url(url, *, source):
    parts = urlsplit(url)
    require(parts.scheme == "https" and parts.hostname, "https_required")
    host = parts.hostname.rstrip(".").lower()
    if source:
        require(not re.search(r"(?:^|\.)(?:amazon\.[a-z.]+|media-demo\.org)$|images-amazon|media-amazon",
                              host), "forbidden_source")


def check_rights(rights, path, sha, forbidden, *, media_hashes=()):
    try:
        require(rights["file"] == path.name, "file_mismatch")
        require(rights["verification"]["status"] == "admissible", "verification_not_admissible")
        require(rights["sha256"] == sha, "sha256_mismatch")
        require(sha not in forbidden, "registered_refusal")
        license = rights["license"]
        require(license["quote"].strip(), "license_quote_missing")
        source = rights["source"]
        check_url(source["page_url"], source=True)
        check_url(source["file_url"], source=True)
        check_url(license["url"], source=False)
        require(license["commercial_use"] is True, "commercial_use_unproven")
        require(license["modification"] is True, "modification_unproven")
        scope = rights["scope"]
        require(scope["commercial_video"] is True, "commercial_video_unproven")
        checks = rights["content_checks"]
        for field in ("identifiable_faces", "visible_brands", "ai_generated"):
            require(checks[field] is False, field)
        require(rights["depicts"] in {"exact_product", "ambiance"}, "invalid_depiction")
        require(rights["kind"] in {"photo", "clip"}, "invalid_kind")
        require(source["provider"] in PROVIDERS, "invalid_provider")
        require(type(checks["device_resembling_product"]) is bool, "rights_invalid")
        require(not checks["device_resembling_product"], "device_resembling_product")
        if rights["depicts"] == "exact_product":
            check_authorization(rights, path, media_hashes=media_hashes)
        require(source["author"] is None or isinstance(source["author"], str), "rights_invalid")
        date.fromisoformat(source["retrieved_on"])
        require(all(isinstance(value, str) and value.strip() for value in (
            rights["description"], license["name"], rights["verification"]["reason"])),
            "rights_invalid")
        require(rights["verification"]["by"] == "grok", "rights_invalid")
        for values in (rights["tags"], scope["platforms"], license["restrictions"]):
            require(isinstance(values, list) and all(isinstance(v, str) for v in values),
                    "rights_invalid")
        require(bool(scope["platforms"]) and set(scope["platforms"]) <= {"shorts", "tiktok", "reels"},
                "rights_invalid")
        attribution = license["attribution_required"]
        attribution_text = license["attribution_text"]
        require(type(attribution) is bool and
                (attribution_text is None or isinstance(attribution_text, str)) and
                (not attribution or bool((attribution_text or "").strip())), "attribution_unproven")
        require(rights["asin"] is None or re.fullmatch(r"[A-Z0-9]{10}", rights["asin"]),
                "rights_invalid")
        require("authorization" in rights, "rights_incomplete")
    except MediaRefusal:
        raise
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise MediaRefusal("rights_incomplete") from exc


def check_authorization(rights, media_path, *, media_hashes=()):
    try:
        proof = rights["authorization"]
        path = Path(proof["evidence_path"])
        require(proof["type"] in {"written_permission", "manufacturer_license", "owner_shot"}
                and isinstance(proof["scope"], list) and "commercial_video" in proof["scope"]
                and proof["by"].strip() and re.fullmatch(r"[A-Z0-9]{10}", rights["asin"]), "exact_product_unauthorized")
        require(isinstance(proof["recorded_by"], str) and proof["recorded_by"].strip()
                and proof["reviewed_by_human"] is True, "exact_product_unauthorized")
        date.fromisoformat(proof["date"])
        require(not path.is_absolute() and path.parts and ".." not in path.parts
                and path.suffix.lower() in {".eml", ".pdf", ".txt", ".md", ".png", ".jpg"},
                "exact_product_unauthorized")
        evidence = media_path.parent / path
        require(evidence != media_path, "exact_product_unauthorized")
        with open_regular(evidence) as stream:
            info = os.fstat(stream.fileno())
            require(info.st_nlink == 1 and info.st_size > 0, "exact_product_unauthorized")
            fingerprint = hashlib.file_digest(stream, "sha256").hexdigest()
        require(fingerprint == proof["evidence_sha256"]
                and fingerprint != rights["sha256"] and fingerprint not in media_hashes,
                "exact_product_unauthorized")
        return evidence
    except (KeyError, TypeError, OSError, ValueError, AttributeError) as exc:
        raise MediaRefusal("exact_product_unauthorized") from exc


def live_rights(row, sha, library, asin, *, platform=None):
    try:
        with open_regular(Path(row["rights_path"])) as stream:
            raw = stream.read()
        live = json.loads(raw)
    except (OSError, ValueError) as exc:
        raise MediaRefusal("rights_missing_or_invalid") from exc
    origin = Path(row["origin_path"])
    check_rights(live, origin, sha, library.banned(), media_hashes=library.records())
    require(platform is None or platform in live["scope"]["platforms"], "platform_unproven")
    require(all(live[field] == row[field] for field in
                         ("kind", "depicts", "asin", "scope")), "rights_changed")
    if live["depicts"] == "exact_product":
        require(asin == live["asin"], "exact_product_unauthorized")
    return live, hashlib.sha256(raw).hexdigest()


def probe(path, kind, *, ffmpeg=FFMPEG, threads=4):
    report = voice.run(visual.ffmpeg_args(ffmpeg, threads) + visual.media_input(path, threads) + [
        "-map", "0:v:0", "-frames:v", "1", "-xerror", "-threads", str(threads), "-f", "null", "-"
    ], threads=threads).stderr.split("Output #", 1)[0]
    stream = re.search(r"Video: (\w+)[^\n]*?\b(\d{2,5})x(\d{2,5})\b([^\n]*)", report)
    require(stream, "media_probe_failed")
    codec, width, height, tail = stream.groups()
    width, height = int(width), int(height)
    fps = re.search(r"([\d.]+) fps", tail)
    duration = re.search(r"Duration: (\d+):(\d+):([\d.]+)", report)
    rotation = re.search(r"rotation of ([-\d.]+) degrees", report)
    angle = float(rotation[1]) if rotation else 0
    if round(angle) % 180 == 90:
        width, height = height, width
    seconds = (int(duration[1])*3600 + int(duration[2])*60 + float(duration[3])
               if duration else None)
    audio = bool(re.search(r"Stream .* Audio:", report))
    image_input = re.search(r"Input #0, (?:image2|jpeg_pipe|png_pipe|webp_pipe),", report)
    require((kind == "photo") == bool(image_input), "media_type_mismatch")
    if kind == "photo":
        seconds = None
    if kind == "photo":
        require(codec == FORMATS[Path(path).suffix.lower()[1:]], "media_type_mismatch")
    return dict(width=width, height=height, duration=seconds, fps=float(fps[1]) if fps else None,
                codec=codec, audio=audio, rotation=angle)


def hashes(path, info, *, ffmpeg=FFMPEG, threads=4):
    result = []
    times = [None] if info["duration"] is None else [info["duration"]*x for x in (.1, .5, .9)]
    for time in times:
        seek = [] if time is None else ["-ss", str(time)]
        cmd = visual.ffmpeg_args(ffmpeg, threads) + seek + visual.media_input(path, threads) + [
            "-vf", "scale=9:8,format=gray", "-threads", str(threads),
            "-frames:v", "1", "-f", "rawvideo", "-"]
        frame = subprocess.run(cmd, capture_output=True, check=True, timeout=60).stdout
        require(len(frame) == 72, "dhash_failed")
        value = 0
        for row in range(0, 72, 9):
            for col in range(row, row+8):
                value = (value << 1) | (frame[col] > frame[col+1])
        result.append(f"{value:016x}")
    return result


def atomic_json(path, value):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     delete=False) as stream:
        tmp = Path(stream.name)
        try:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


class MediaLibrary:
    def __init__(self, root=None, *, refusals=REFUSALS, ffmpeg=FFMPEG, threads=4, reference_root=None):
        self.root = Path(root or os.environ.get("VIDEOFORGE_MEDIA_LIBRARY")
                         or ROOT / "essais/medias/bibliotheque")
        self.registry = self.root / "registre.json"
        self.refusals = Path(refusals)
        self.reference_root = Path(reference_root or os.environ.get("VIDEOFORGE_REFUSED_REFERENCE_ROOT")
                                   or STAGING_UPLOADS)
        self.ffmpeg = ffmpeg
        self.threads = threads

    def records(self):
        try:
            return read_json(self.registry)
        except FileNotFoundError:
            return {}

    def banned(self):
        try:
            rows = read_json(self.refusals)
            require(isinstance(rows, list) and all(
                SHA.fullmatch(entry["sha256"]) and isinstance(entry["path"], str)
                for entry in rows), "refusal_registry_unavailable")
            return {entry["sha256"]: entry for entry in rows}
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise MediaRefusal("refusal_registry_unavailable") from exc

    @contextmanager
    def locked(self):
        self.root.mkdir(parents=True, exist_ok=True)
        with (self.root / ".registre.lock").open("a") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            yield

    def register_refusal(self, records, sha):
        record = records[sha]
        refusal = {"status": "refused", "code": "registered_refusal"}
        if record["admission"] != refusal:
            record["admission"] = refusal
            atomic_json(self.registry, records)

    def import_media(self, path, rights_path=None):
        path = Path(path).resolve()
        rights_path = Path(rights_path or path.with_name("rights.json")).resolve()
        sha = digest(path)
        with self.locked():
            records = self.records()
            forbidden = self.banned()
            if sha in records:
                if sha in forbidden:
                    self.register_refusal(records, sha)
                return records[sha]
            info, dhash, rights = None, [], {}
            suffix = path.suffix.lower()[1:]
            code = None
            with tempfile.TemporaryDirectory(prefix=".media-", dir=self.root) as temporary:
                snapshot = Path(temporary) / path.name
                try:
                    try:
                        rights = read_json(rights_path)
                    except (OSError, ValueError) as exc:
                        raise MediaRefusal("rights_missing_or_invalid") from exc
                    require(isinstance(rights, dict), "rights_invalid")
                    check_rights(rights, path, sha, forbidden, media_hashes=records)
                    require(suffix in FORMATS and ((suffix in PHOTOS) == (rights["kind"] == "photo")),
                            "media_type_mismatch")
                    shutil.copyfile(path, snapshot)
                    require(digest(snapshot) == sha, "sha256_mismatch")
                    info = probe(snapshot, rights["kind"], ffmpeg=self.ffmpeg, threads=self.threads)
                    if rights["kind"] == "photo":
                        require(max(info["width"], info["height"]) >= 1920, "resolution_too_low")
                    else:
                        require(min(info["width"], info["height"]) >= 720 and
                                (info["fps"] or 0) >= 23, "resolution_too_low")
                        duration = info.get("duration")
                        if type(duration) not in (int, float) or not math.isfinite(duration):
                            info["duration"] = None
                            raise MediaRefusal("clip_too_short")
                        require(duration >= 2, "clip_too_short")
                    dhash = hashes(snapshot, info, ffmpeg=self.ffmpeg, threads=self.threads)
                except MediaRefusal as exc:
                    code = exc.code
                except (OSError, RuntimeError, subprocess.SubprocessError):
                    code = "media_probe_failed"
                if code is None:
                    snapshot.replace(self.root / f"{sha}.{suffix}")
                record = {**(rights if isinstance(rights, dict) else {}), "probe": info,
                          "dhash": dhash, "admission": {"status": "refused" if code else "admissible",
                                                        "code": code},
                          "imported_on": date.today().isoformat(), "origin_path": str(path),
                          "rights_path": str(rights_path), "stored_extension": suffix}
                records[sha] = record
                atomic_json(self.registry, records)
            return record

    def resolve(self, sha256, *, asin=None, platform=None, update_refusal=True):
        require(isinstance(sha256, str) and SHA.fullmatch(sha256), "invalid_sha256")
        records = self.records()
        record = records.get(sha256)
        require(record is not None, "media_not_found")
        forbidden = self.banned()
        if sha256 in forbidden:
            if update_refusal:
                with self.locked():
                    self.register_refusal(self.records(), sha256)
            raise MediaRefusal("registered_refusal")
        require(record["admission"]["status"] == "admissible", record["admission"]["code"])
        extension = record["stored_extension"]
        require(extension in FORMATS, "media_type_mismatch")
        path = self.root / f"{sha256}.{extension}"
        try:
            require(digest(path) == sha256, "sha256_mismatch")
        except (OSError, ValueError) as exc:
            raise MediaRefusal("sha256_mismatch") from exc
        origin = Path(record["origin_path"])
        check_rights(record, origin, sha256, forbidden, media_hashes=records)
        require(platform is None or platform in record["scope"]["platforms"], "platform_unproven")
        if record["depicts"] == "exact_product":
            require(asin == record["asin"], "exact_product_unauthorized")
        return {"path": path, "probe": record["probe"], "depicts": record["depicts"],
                "asin": record["asin"], "rights": record,
                "badge": "Ambiance" if record["depicts"] == "ambiance" else None}

    def search(self, *, asin=None, depicts=None, kind=None, tags=(), min_size=None,
               min_duration=None, admitted_only=False):
        matches = []
        for sha, record in self.records().items():
            if any(wanted is not None and record.get(field) != wanted for field, wanted in
                   (("asin", asin), ("depicts", depicts), ("kind", kind))):
                continue
            if admitted_only and record["admission"]["status"] != "admissible":
                continue
            if not set(tags).issubset(record.get("tags", [])):
                continue
            info = record["probe"] or {}
            if min_size and (info.get("width", 0) < min_size[0] or info.get("height", 0) < min_size[1]):
                continue
            if min_duration and (info.get("duration") or 0) < min_duration:
                continue
            if admitted_only:
                try:
                    self.resolve(sha, asin=record.get("asin"))
                except MediaRefusal:
                    continue
            matches.append({"media_sha256": sha, **record})
        return matches

    def verify(self, sha=None):
        records = self.records()
        result = {}
        for item in [sha] if sha else records:
            try:
                self.resolve(item, asin=records.get(item, {}).get("asin"))
                result[item] = {"status": "admissible", "code": None}
            except MediaRefusal as exc:
                result[item] = {"status": "refused", "code": exc.code}
        return result

    def local_refused_hashes(self, sha, paths, kind):
        for candidate in paths:
            try:
                if candidate.is_file() and digest(candidate) == sha:
                    info = probe(candidate, kind, ffmpeg=self.ffmpeg, threads=self.threads)
                    return hashes(candidate, info, ffmpeg=self.ffmpeg, threads=self.threads)
            except (OSError, KeyError, ValueError, RuntimeError, subprocess.SubprocessError):
                continue
        return []

    def refused_reference_hashes(self, banned):
        result = {}
        for sha, entry in banned.items():
            path = Path(entry["path"])
            values = self.local_refused_hashes(sha, (self.reference_root / path, path, self.refusals.parent / path, ROOT / path),
                                               "clip" if path.suffix[1:].lower() in FORMATS.keys() - PHOTOS
                                               else "photo")
            if values:
                result[sha] = values
        return result

    def duplicates(self):
        banned = self.banned()
        candidates = [(sha, values, True)
                      for sha, values in self.refused_reference_hashes(banned).items()]
        result = []
        for sha, record in sorted(self.records().items()):
            if sha in banned:
                continue
            refused = record["admission"]["status"] == "refused"
            values = record["dhash"]
            if refused and not values:
                path = Path(record["origin_path"])
                kind = "clip" if path.suffix[1:].lower() in FORMATS.keys() - PHOTOS else "photo"
                values = self.local_refused_hashes(sha, (path,), kind)
            for other, comparison, other_refused in candidates:
                distances = [(int(a, 16) ^ int(b, 16)).bit_count() for a in values for b in comparison]
                if distances and min(distances) <= 6:
                    result.append(dict(sha256=sha, other_sha256=other, distance=min(distances),
                                       refused_reference=refused or other_refused))
            candidates.append((sha, values, refused))
        return result

    def preview(self, sha):
        record = self.records().get(sha, {})
        media = self.resolve(sha, asin=record.get("asin"))
        directory = self.root / "apercus"
        photo = record["kind"] == "photo"
        target = directory / f"{sha}.jpg"
        video = target.with_suffix(".mp4")
        products = {"poster": str(target), **({} if photo else {"video": str(video)})}
        fit = ("scale=540:960:force_original_aspect_ratio=decrease:force_divisible_by=2,"
               "pad=540:960:(ow-iw)/2:(oh-ih)/2,setsar=1")
        with self.locked():
            directory.mkdir(exist_ok=True)
            index = target.with_suffix(".json")
            if index.is_file():
                try:
                    expected = read_json(index)
                    require(expected == {name: digest(path) for name, path in products.items()},
                            "preview_cache_integrity")
                except (OSError, ValueError) as exc:
                    raise MediaRefusal("preview_cache_integrity") from exc
                return products
            with tempfile.TemporaryDirectory(dir=directory) as temporary:
                for dest, options in [(target, ["-frames:v", "1"])] + ([] if photo else [
                    (video, ["-t", "6", "-c:v", "libx264", "-pix_fmt", "yuv420p"])]):
                    tmp = Path(temporary) / dest.name
                    voice.run(visual.ffmpeg_args(self.ffmpeg, self.threads)
                              + visual.media_input(media["path"], self.threads)
                              + ["-vf", fit, "-an", "-threads", str(self.threads), *options, str(tmp)],
                              threads=self.threads)
                for path in products.values():
                    dest = Path(path)
                    (Path(temporary) / dest.name).replace(dest)
                atomic_json(index, {name: digest(path) for name, path in products.items()})
        return products

    def sheet(self, out):
        from .montage import image_grid

        cells = []
        for sha, record in sorted(self.records().items()):
            status = record["admission"]["status"]
            path = None
            if status == "admissible":
                try:
                    path = self.preview(sha)["poster"]
                except MediaRefusal as exc:
                    status = exc.code
            kind = re.sub(r"[^a-z_]", "", record.get("kind") or "")
            depicts = re.sub(r"[^a-z_]", "", record.get("depicts") or "")
            cells.append((path, None, f"{sha[:8]} {kind} {depicts} {status}"))
        return image_grid(cells, out, ffmpeg=self.ffmpeg, threads=self.threads)
