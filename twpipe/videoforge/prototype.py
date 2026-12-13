"""Offline reconstruction: silent audio, text boards, no rendered video.

Validation was not executed in files mode. Independent review remains required.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import html
import io
import json
import os
from pathlib import Path
import re
import stat
import textwrap
import unicodedata
import uuid
import wave
from xml.sax.saxutils import escape

from . import ScriptStage, VoiceStage, VisualsStage, EditStage, ExportStage
from . import plan

WORDS_PER_SECOND = 2.5
MAX_WORDS_PER_SCENE = 45
MIN_SCENE_SECONDS = 2.0
WIDTH, HEIGHT = 1080, 1920
SAMPLE_RATE = 22050
DISCLOSURE = "Disclosure: This demo contains partner links."
_JSON = {"ensure_ascii": False, "sort_keys": True, "indent": 2}
_ID = re.compile(r"scene-[0-9]{3}\Z")
_DOMAIN = r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,63}"
_URL = re.compile(
    r"https?://|www\.|/go/|"
    r"(?:amzn\.(?:to|com)|amazon\.[a-z.]+|a\.co)(?![a-z0-9-])|"
    + _DOMAIN + r"/\S*",
    re.I,
)


def _clean(text):
    text = "".join(
        char if char.isspace() or not (
            ord(char) < 32 or 127 <= ord(char) <= 159
        ) else ""
        for char in text
    )
    return " ".join(word for word in text.split() if not _URL.search(word))


def _excerpt(text):
    kept = []
    count = 0
    for sentence in re.split(r"(?<=[.!?])\s+", _clean(text)):
        if not sentence or "placeholder" in sentence.casefold():
            continue
        words = sentence.split()
        if count + len(words) > MAX_WORDS_PER_SCENE:
            if not kept:
                kept.append(" ".join(words[:MAX_WORDS_PER_SCENE]) + "…")
            break
        kept.append(sentence)
        count += len(words)
    return " ".join(kept)


def _validate_ids(scenes, boundaries=False):
    seen = set()
    for scene in scenes:
        identifier = scene.get("id")
        if (
            not isinstance(identifier, str)
            or not _ID.fullmatch(identifier)
            or identifier in seen
            or (not boundaries and identifier in {"scene-000", "scene-999"})
        ):
            raise ValueError("Invalid or duplicate scene id")
        seen.add(identifier)

def _unreviewed(text):
    """Vrai si le texte contient « placeholder », même entrecoupé de caractères invisibles.

    Sont retirés avant la recherche : contrôles (Cc), formats invisibles (Cf : U+200B, U+FEFF, U+00AD…)
    et marques combinantes (Mn), après décomposition NFKD (revue 57277d0d).
    """
    stripped = "".join(
        char for char in unicodedata.normalize("NFKD", text)
        if unicodedata.category(char) not in ("Cc", "Cf", "Mn")
    )
    return any("placeholder" in value.casefold() for value in (text, stripped, _clean(text)))


class LocalScriptStage(ScriptStage):
    def build(self, article):
        if isinstance(article, dict) and isinstance(article.get("title"), str):
            if "placeholder" in article["title"].casefold():
                raise ValueError("Article title contains placeholder")
        source = plan.build_plan(article)
        # Décision APRÈS nettoyage : un caractère de contrôle glissé dans le mot ne doit pas le masquer.
        if _unreviewed(source["title"]):
            raise ValueError("Article title contains placeholder")
        _validate_ids(source["scenes"])
        content = []
        for scene in source["scenes"]:
            rejected = any(_unreviewed(scene[field]) for field in ("heading", "script"))
            content.append({
                "id": scene["id"],
                # Un titre de scène non relu n'est pas conservé dans le script sérialisé.
                "heading": "" if _unreviewed(scene["heading"]) else _clean(scene["heading"]),
                "script": "" if rejected else _excerpt(scene["script"]),
            })
        if not any(scene["script"] for scene in content):
            raise ValueError("No usable content scenes")
        if len(content) > 998:
            raise ValueError("At most 998 content scenes are supported")
        title = _clean(source["title"])
        scenes = [
            {"id": "scene-000", "heading": "Intro", "script": title},
            *content,
            {"id": "scene-999", "heading": "Disclosure", "script": DISCLOSURE},
        ]
        elapsed = 0.0
        for scene in scenes:
            scene["skipped"] = not bool(scene["script"])
            scene["requires_editorial_review"] = True
            if scene["skipped"]:
                continue
            words = len(scene["script"].split())
            estimate = words / WORDS_PER_SECOND
            duration = round(max(MIN_SCENE_SECONDS, estimate), 2)
            scene.update(
                words=words,
                duration_seconds=duration,
                start_seconds=elapsed,
                duration_basis=(
                    "minimum_2s" if estimate < MIN_SCENE_SECONDS
                    else "estimate_150wpm"
                ),
            )
            elapsed = round(elapsed + duration, 2)
        return {
            "schema_version": 1,
            "mode": "offline_prototype",
            "article_slug": source["article_slug"],
            "title": title,
            "scenes": scenes,
            "total_seconds": elapsed,
            "voice": {"engine": "none", "silent": True},
            "publication": {"enabled": False},
        }


def _directory(output_dir):
    path = Path(output_dir)
    if any(part in {"..", ".git"} for part in path.parts):
        raise ValueError("Unsafe output directory")
    absolute = path.absolute()
    for candidate in reversed((absolute, *absolute.parents)):
        if candidate.is_symlink():
            raise ValueError("Symbolic links are forbidden")
        if candidate.exists() and not candidate.is_dir():
            raise ValueError("Output path component is not a directory")
    return absolute


@contextmanager
def _locked_directory(output_dir):
    directory = _directory(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    _directory(directory)
    fd = None
    try:
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        if not stat.S_ISDIR(os.fstat(fd).st_mode):
            raise ValueError("Output path is not a directory")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError("Output directory is busy") from error
        yield fd
    except OSError as error:
        raise ValueError(f"Unsafe output directory: {error.strerror}") from error
    finally:
        if fd is not None:
            os.close(fd)


def _name(name):
    if not isinstance(name, str) or Path(name).name != name or name in {"", ".", ".."}:
        raise ValueError("Unsafe artifact name")


def _existing(fd, name):
    _name(name)
    try:
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Artifact must be a regular, unlinked file")
    descriptor = os.open(
        name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd,
    )
    with os.fdopen(descriptor, "rb") as stream:
        opened = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(opened.st_mode)
            or opened.st_nlink != 1
            or (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino)
        ):
            raise ValueError("Artifact changed during validation")
        return stream.read()


def _check(fd, name, data):
    existing = _existing(fd, name)
    if existing is not None and existing != data:
        raise ValueError(f"Existing artifact differs: {name}")
    return existing is not None


def _write(fd, name, data):
    if _check(fd, name, data):
        return
    temporary = ".videoforge-" + uuid.uuid4().hex
    descriptor = os.open(
        temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
        0o600, dir_fd=fd,
    )
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fchmod(stream.fileno(), 0o644)
            os.fsync(stream.fileno())
        if not _check(fd, name, data):
            os.replace(temporary, name, src_dir_fd=fd, dst_dir_fd=fd)
    finally:
        try:
            os.unlink(temporary, dir_fd=fd)
        except FileNotFoundError:
            pass


def _json_bytes(value):
    return (json.dumps(value, **_JSON) + "\n").encode("utf-8")


def _active(script):
    return [scene for scene in script["scenes"] if not scene["skipped"]]


def _allowed(script):
    _validate_ids(script["scenes"], boundaries=True)
    return {
        "script.json", "voice-track.wav", "subtitles.srt", "subtitles.vtt",
        "storyboard.html", "manifest.json",
        *(scene["id"] + ".svg" for scene in _active(script)),
    }


def _stored_artifacts(fd, allowed):
    names = sorted(os.listdir(fd))
    for name in names:
        if name not in allowed:
            raise ValueError(f"Unexpected file in output directory: {name}")
    return {name: _existing(fd, name) for name in names}


def _commit(script, output_dir, artifacts, export=False):
    allowed = _allowed(script)
    if not set(artifacts).issubset(allowed):
        raise ValueError("Unexpected artifact")
    with _locked_directory(output_dir) as fd:
        existing = _stored_artifacts(fd, allowed)
        manifest = None
        if export:
            manifest = _manifest(script, {**existing, **artifacts})
            artifacts = {**artifacts, "manifest.json": _json_bytes(manifest)}
        for name, data in sorted(artifacts.items()):
            _check(fd, name, data)
        for name, data in sorted(artifacts.items()):
            _write(fd, name, data)
        os.fsync(fd)
        return manifest


def _render_audio(script):
    buffer = io.BytesIO()
    frames = round(script["total_seconds"] * SAMPLE_RATE)
    with wave.open(buffer, "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(SAMPLE_RATE)
        remaining = frames
        while remaining:
            count = min(remaining, 8192)
            stream.writeframesraw(b"\0\0" * count)
            remaining -= count
    return buffer.getvalue()


def _audio_metadata(script):
    return {
        "file": "voice-track.wav", "engine": "none", "silent": True,
        "seconds": script["total_seconds"],
    }


class SilentVoiceStage(VoiceStage):
    def synthesize(self, script, output_dir):
        _commit(script, output_dir, {"voice-track.wav": _render_audio(script)})
        return _audio_metadata(script)


def _render_svg(scene):
    lines = textwrap.wrap(
        scene["script"], width=28, break_long_words=False,
        break_on_hyphens=False,
    )
    heading = textwrap.wrap(
        scene["heading"], width=28, break_long_words=False,
        break_on_hyphens=False,
    )
    line_count = max(1, len(heading) + len(lines) + 2)
    step = min(66, 1420 / line_count)
    font = min(48, step * 0.75)
    nodes = []
    y = 180
    for line in heading:
        nodes.append(
            f'<text x="80" y="{y:.2f}" font-weight="bold">'
            f'{escape(line)}</text>'
        )
        y += step
    y += step
    for line in lines:
        nodes.append(f'<text x="80" y="{y:.2f}">{escape(line)}</text>')
        y += step
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}">'
        '<defs><linearGradient id="background" x2="0" y2="1">'
        '<stop stop-color="#145C63"/>'
        '<stop offset="1" stop-color="#0d3b40"/>'
        '</linearGradient></defs>'
        '<rect width="1080" height="1920" fill="url(#background)"/>'
        f'<g fill="white" font-family="sans-serif" font-size="{font:.2f}">'
        + "".join(nodes)
        + '</g><rect y="1740" width="1080" height="180" fill="#0d3b40"/>'
        '<text x="540" y="1835" text-anchor="middle" fill="white" '
        'font-family="sans-serif" font-size="36">'
        'PROTOTYPE — visuel provisoire</text></svg>\n'
    ).encode("utf-8")


def _visual_metadata(script):
    return {"frames": [
        {"scene": scene["id"], "file": scene["id"] + ".svg"}
        for scene in _active(script)
    ]}


class StoryboardVisualsStage(VisualsStage):
    def build(self, plan, output_dir):
        _commit(plan, output_dir, {
            scene["id"] + ".svg": _render_svg(scene)
            for scene in _active(plan)
        })
        return _visual_metadata(plan)


def _timestamp(seconds, separator):
    milliseconds = round(seconds * 1000)
    hours, remainder = divmod(milliseconds, 3600000)
    minutes, remainder = divmod(remainder, 60000)
    seconds, milliseconds = divmod(remainder, 1000)
    return f"{hours:02}:{minutes:02}:{seconds:02}{separator}{milliseconds:03}"


def _caption(text):
    cleaned = "".join(
        " " if char.isspace() else char
        for char in text
        if char.isspace() or not (ord(char) < 32 or 127 <= ord(char) <= 159)
    )
    return " ".join(cleaned.split())


def _render_subtitles(script, vtt=False):
    blocks = []
    for index, scene in enumerate(_active(script), 1):
        start = scene["start_seconds"]
        end = start + scene["duration_seconds"]
        separator = "." if vtt else ","
        caption = _caption(scene["script"])
        if vtt:
            caption = html.escape(caption, quote=False)
        blocks.append(
            f"{index}\n{_timestamp(start, separator)} --> "
            f"{_timestamp(end, separator)}\n{caption}\n\n"
        )
    return (("WEBVTT\n\n" if vtt else "") + "".join(blocks)).encode("utf-8")


def _render_html(script, visuals):
    frames = {frame["scene"]: frame["file"] for frame in visuals["frames"]}
    sections = []
    for scene in _active(script):
        filename = frames[scene["id"]]
        if filename != scene["id"] + ".svg" or not _ID.fullmatch(scene["id"]):
            raise ValueError("Unsafe storyboard frame")
        start = f'{scene["start_seconds"]:.2f}'
        duration = f'{scene["duration_seconds"]:.2f}'
        sections.append(
            f'<section class="scene" data-start="{start}" '
            f'data-duration="{duration}" style="animation-delay:{start}s;'
            f'animation-duration:{duration}s">'
            f'<img src="{filename}" '
            f'alt="{html.escape(scene["heading"], quote=True)}" />'
            '</section>'
        )
    return (
        '<!DOCTYPE html>\n<html lang="fr"><head><meta charset="utf-8" />'
        '<meta name="robots" content="noindex" />'
        '<meta name="viewport" content="width=device-width, initial-scale=1" />'
        f'<title>{html.escape(script["title"])}</title>'
        '<style>'
        'html,body{margin:0;width:100%;height:100%;background:#0d3b40}'
        'main{position:relative;height:100vh;max-width:100vw;'
        'aspect-ratio:9/16;margin:auto;overflow:hidden}'
        '.scene{position:absolute;inset:0;opacity:0;'
        'animation-name:scene;animation-timing-function:linear;'
        'animation-fill-mode:both}'
        '.scene img{width:100%;height:100%;object-fit:contain}'
        '@keyframes scene{0%{opacity:0}0.001%{opacity:1}'
        '99.999%{opacity:1}100%{opacity:0}}'
        '</style></head>'
        f'<body data-total-seconds="{script["total_seconds"]:.2f}">'
        '<main aria-label="Reconstruction neuve, prototype silencieux">'
        + "".join(sections) + '</main></body></html>\n'
    ).encode("utf-8")


def _edit_metadata(script):
    return {
        "preview": "storyboard.html",
        "subtitles": ["subtitles.srt", "subtitles.vtt"],
        "total_seconds": script["total_seconds"],
    }


class HtmlEditStage(EditStage):
    def assemble(self, plan, audio, visuals, output_dir):
        _commit(plan, output_dir, {
            "subtitles.srt": _render_subtitles(plan),
            "subtitles.vtt": _render_subtitles(plan, True),
            "storyboard.html": _render_html(plan, visuals),
        })
        return _edit_metadata(plan)


def _manifest(script, artifacts):
    return {
        "schema_version": 1,
        "mode": "offline_prototype",
        "article_slug": script["article_slug"],
        "title": script["title"],
        "total_seconds": script["total_seconds"],
        "files": [
            {"name": name, "sha256": hashlib.sha256(data).hexdigest(),
             "bytes": len(data)}
            for name, data in sorted(artifacts.items())
            if name != "manifest.json"
        ],
        "video_file": None,
        "render": "not_rendered",
        "voice": script["voice"],
        "publication": {"enabled": False},
        "limitations": [
            "Reconstruction neuve : le VIDEOFORGE d’origine est perdu.",
            "Pas de voix : la piste audio contient uniquement du silence.",
            "Pas d’encodage vidéo.",
            "Visuels provisoires : cartons de texte uniquement.",
            "Relecture éditoriale requise ; durées estimées à 150 mots/minute.",
        ],
    }


class ManifestExportStage(ExportStage):
    def export(self, montage, output_dir):
        return _commit(montage["script"], output_dir, {}, export=True)


def build_video_package(article, output_dir, *, dry_run=True):
    script = LocalScriptStage().build(article)
    visuals = _visual_metadata(script)
    names = sorted(_allowed(script))
    if dry_run:
        return {"dry_run": True, "script": script, "would_write": names}
    artifacts = {
        "script.json": _json_bytes(script),
        "voice-track.wav": _render_audio(script),
        "subtitles.srt": _render_subtitles(script),
        "subtitles.vtt": _render_subtitles(script, True),
        "storyboard.html": _render_html(script, visuals),
    }
    artifacts.update({
        scene["id"] + ".svg": _render_svg(scene)
        for scene in _active(script)
    })
    manifest = _commit(script, output_dir, artifacts, export=True)
    return {
        "dry_run": False,
        "manifest": manifest,
        "output_dir": str(output_dir),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("article_json")
    parser.add_argument("output_dir")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)
    with open(args.article_json, encoding="utf-8") as stream:
        article = json.load(stream)
    result = build_video_package(article, args.output_dir, dry_run=not args.write)
    print(json.dumps(result, **_JSON))
    return result


if __name__ == "__main__":
    main()
