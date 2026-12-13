"""Render reviewed VIDEOFORGE packages locally; default mode prints commands."""
from __future__ import annotations

import argparse
from abc import ABC, abstractmethod
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid

from . import prototype, qa


def resolve_ffmpeg(explicit=None):
    value = explicit or os.environ.get("TWPIPE_FFMPEG")
    if not value:
        raise RuntimeError("FFmpeg absent: supply --ffmpeg or TWPIPE_FFMPEG")
    path = Path(value).absolute()
    if not path.is_file() or not os.access(path, os.X_OK):
        raise RuntimeError(f"FFmpeg executable unavailable: {path}")
    return str(path)


def _number(value):
    return (
        isinstance(value, (int, float)) and not isinstance(value, bool)
        and math.isfinite(value) and value > 0
    )


def _load(fd, name):
    raw = prototype._existing(fd, name)
    if raw is None:
        raise ValueError(f"Missing artifact: {name}")
    return json.loads(raw)


def assert_renderable(package_dir):
    directory = prototype._directory(package_dir)
    if not directory.is_dir():
        raise ValueError("Package directory absent")
    with prototype._locked_directory(directory) as fd:
        # Reject unsafe entries even when they are not manifest-listed.
        for name in os.listdir(fd):
            prototype._existing(fd, name)
        script = _load(fd, "script.json")
        manifest = _load(fd, "manifest.json")
        if not isinstance(script, dict) or not isinstance(manifest, dict):
            raise ValueError("Script and manifest must be objects")
        for document in (script, manifest):
            if document.get("publication", {}).get("enabled") is not False:
                raise ValueError("Publication must be disabled")
            if document.get("published", False) is not False:
                raise ValueError("Published package refused")
        scenes = script.get("scenes")
        if not isinstance(scenes, list) or not all(isinstance(s, dict) for s in scenes):
            raise ValueError("Invalid scenes")
        prototype._validate_ids(scenes, boundaries=True)
        texts = [script.get("title", "")]
        for scene in scenes:
            texts.extend([scene.get("heading", ""), scene.get("script", "")])
            if not isinstance(scene.get("skipped"), bool):
                raise ValueError("Scene skipped flag missing")
        if any(not isinstance(t, str) or prototype._unreviewed(t) for t in texts):
            raise ValueError("Unreviewed package text")
        active = prototype._active(script)
        if not active or not _number(script.get("total_seconds")):
            raise ValueError("Missing active scenes or total duration")
        elapsed = 0.0
        for scene in active:
            duration = scene.get("duration_seconds")
            if not _number(duration) or abs(duration - round(duration, 2)) > 1e-8:
                raise ValueError("Scene duration must be positive with two decimals")
            start = scene.get("start_seconds")
            if not isinstance(start, (int, float)) or not math.isfinite(start):
                raise ValueError("Missing scene start")
            if abs(start - elapsed) > 0.02:
                raise ValueError("Inconsistent scene timeline")
            elapsed = round(elapsed + duration, 2)
            if all(prototype._existing(fd, scene["id"] + ext) is None
                   for ext in (".png", ".svg")):
                raise ValueError("Scene has neither PNG nor SVG")
        if abs(elapsed - script["total_seconds"]) > 0.02:
            raise ValueError("Inconsistent total duration")
        if manifest.get("total_seconds") != script["total_seconds"]:
            raise ValueError("Manifest duration differs from script")
        entries = manifest.get("files")
        if not isinstance(entries, list):
            raise ValueError("Manifest files missing")
        seen = set()
        for entry in entries:
            name = entry["name"]
            prototype._name(name)
            if name in seen or name == "manifest.json":
                raise ValueError("Duplicate or recursive manifest entry")
            seen.add(name)
            raw = prototype._existing(fd, name)
            if (raw is None or entry.get("bytes") != len(raw)
                    or entry.get("sha256") != hashlib.sha256(raw).hexdigest()):
                raise ValueError(f"Manifest integrity failure: {name}")
        required = {"script.json", "subtitles.srt", "voice-track.wav"}
        if not required.issubset(seen):
            raise ValueError("Required package files absent from manifest")
        state = manifest.get("render")
        if state == "not_rendered":
            if manifest.get("video_file") is not None:
                raise ValueError("Unrendered manifest has video_file")
        elif state == "rendered_local":
            name = manifest.get("video_file")
            if name != "video.mp4":
                raise ValueError("Invalid rendered video_file")
            raw = prototype._existing(fd, name)
            if not raw or hashlib.sha256(raw).hexdigest() != manifest.get("video_sha256"):
                raise ValueError("Rendered video integrity failure")
        else:
            raise ValueError("Unknown render state")
    return script, manifest


class VoiceEngine(ABC):
    name = None

    @abstractmethod
    def synthesize_scene(self, scene, output_wav):
        raise NotImplementedError


def _atomic(fd, name, data):
    """Replace a regular file atomically, preserving mode and a backup."""
    previous = prototype._existing(fd, name)
    mode = 0o644
    if previous is not None:
        mode = stat.S_IMODE(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode)
        if previous == data:
            return
        prototype._write(fd, name + ".backup-" + uuid.uuid4().hex, previous)
    temporary = ".render-" + uuid.uuid4().hex
    descriptor = os.open(
        temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
        mode, dir_fd=fd,
    )
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
        prototype._existing(fd, name)
        os.replace(temporary, name, src_dir_fd=fd, dst_dir_fd=fd)
        os.fsync(fd)
    finally:
        try:
            os.unlink(temporary, dir_fd=fd)
        except FileNotFoundError:
            pass


class SilentVoice(VoiceEngine):
    name = "silent"

    def synthesize_scene(self, scene, output_wav):
        duration = scene.get("duration_seconds")
        if not _number(duration):
            raise ValueError("Invalid silence duration")
        target = Path(output_wav)
        with prototype._locked_directory(target.parent) as fd:
            _atomic(fd, target.name, prototype._render_audio({"total_seconds": duration}))
        return {
            "engine": self.name, "silent": True,
            "frames": round(duration * prototype.SAMPLE_RATE),
            "sample_rate": prototype.SAMPLE_RATE,
        }


def voice_engine(name="silent"):
    if name != "silent":
        raise ValueError("moteur TTS absent, non simulé")
    return SilentVoice()


def ffmpeg_argv(script, ffmpeg, package_dir):
    directory = prototype._directory(package_dir)
    scenes = prototype._active(script)
    if not scenes:
        raise ValueError("No active scenes")
    argv = [str(ffmpeg), "-hide_banner", "-nostdin", "-y",
            "-filter_threads", "4", "-filter_complex_threads", "4"]
    # Input-scoped whitelist is repeated for every input.
    for scene in scenes:
        prototype._validate_ids([scene], boundaries=True)
        argv += [
            "-threads", "4", "-protocol_whitelist", "file", "-loop", "1",
            "-t", f'{scene["duration_seconds"]:.2f}',
            "-i", str(directory / (scene["id"] + ".png")),
        ]
    for name in ("voice-track.wav", "subtitles.srt"):
        argv += ["-threads", "4", "-protocol_whitelist", "file", "-i", str(directory / name)]
    filters = [
        f"[{index}:v]scale=1080:1920,fps=30,setpts=PTS-STARTPTS[v{index}]"
        for index in range(len(scenes))
    ]
    filters.append(
        "".join(f"[v{i}]" for i in range(len(scenes)))
        + f"concat=n={len(scenes)}:v=1:a=0[v]"
    )
    argv += [
        "-filter_complex", ";".join(filters),
        "-map", "[v]", "-map", f"{len(scenes)}:a:0",
        "-map", f"{len(scenes) + 1}:s:0",
        "-c:v", "libx264", "-threads", "4", "-pix_fmt", "yuv420p", "-r", "30",
        "-s", "1080x1920", "-c:a", "aac", "-c:s", "mov_text",
        "-t", f'{script["total_seconds"]:.2f}', "-movflags", "+faststart",
        str(directory / "video.mp4"),
    ]
    return argv


_PLAYWRIGHT = r"""
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    context = browser.new_context(viewport={"width": 1080, "height": 1920},
                                  service_workers="block")
    context.route("**/*", lambda route: route.continue_()
                  if route.request.url.startswith("file://") else route.abort())
    page = context.new_page()
    page.goto(Path(sys.argv[1]).absolute().as_uri(), wait_until="load")
    page.screenshot(path=sys.argv[2], full_page=False)
    browser.close()
"""


def rasterizer_argv(svg, png, *, rasterizer=None, rasterizer_python=None):
    if rasterizer and rasterizer_python:
        raise ValueError("Choose one rasterizer")
    if rasterizer:
        return [str(Path(rasterizer).absolute()), str(svg), str(png), "1080", "1920"]
    interpreter = rasterizer_python
    if not interpreter:
        if importlib.util.find_spec("playwright") is None:
            raise RuntimeError("Playwright absent: configure a local rasterizer")
        interpreter = sys.executable
    return [str(Path(interpreter).absolute()), "-c", _PLAYWRIGHT, str(svg), str(png)]


def _run(argv):
    return subprocess.run(
        argv, shell=False, capture_output=True, text=True, check=True,
    )


def _probe(directory, ffmpeg, ffprobe):
    video = str(directory / "video.mp4")
    if ffprobe:
        result = _run([
            str(Path(ffprobe).absolute()), "-v", "error",
            "-protocol_whitelist", "file",
            "-show_entries", "stream=codec_type,width,height:format=duration",
            "-of", "default=noprint_wrappers=1", video,
        ])
        return result.stdout
    # ffmpeg -i exits nonzero when no output is requested.
    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostdin", "-threads", "4",
         "-protocol_whitelist", "file", "-i", video],
        shell=False, capture_output=True, text=True, check=False,
    )
    return result.stderr


def render_package(package_dir, *, ffmpeg=None, ffprobe=None, rasterizer=None,
                   rasterizer_python=None, voice="silent", dry_run=True):
    script, manifest = assert_renderable(package_dir)
    directory = prototype._directory(package_dir)
    executable = resolve_ffmpeg(ffmpeg)
    engine = voice_engine(voice)
    commands = []
    for scene in prototype._active(script):
        png = directory / (scene["id"] + ".png")
        if not png.exists():
            commands.append(rasterizer_argv(
                directory / (scene["id"] + ".svg"), png,
                rasterizer=rasterizer, rasterizer_python=rasterizer_python,
            ))
    commands.append(ffmpeg_argv(script, executable, directory))
    if dry_run:
        return {"dry_run": True, "commands": commands}
    if manifest["render"] == "rendered_local":
        raise ValueError("Already rendered; use a new prototype package")

    # External tools write only into a private, disposable staging directory.
    # Existing package artifacts are replaced only after successful QA.
    with tempfile.TemporaryDirectory(prefix=".render-", dir=directory) as temporary:
        staging = Path(temporary)
        with prototype._locked_directory(directory) as fd:
            originals = {
                name: prototype._existing(fd, name)
                for name in os.listdir(fd) if name != staging.name
            }
        with prototype._locked_directory(staging) as fd:
            for name, raw in originals.items():
                if raw is not None:
                    prototype._write(fd, name, raw)
        for scene in prototype._active(script):
            png = staging / (scene["id"] + ".png")
            if not png.exists():
                _run(rasterizer_argv(
                    staging / (scene["id"] + ".svg"), png,
                    rasterizer=rasterizer, rasterizer_python=rasterizer_python,
                ))
        engine.synthesize_scene(
            {"duration_seconds": script["total_seconds"]}, staging / "voice-track.wav",
        )
        _run(ffmpeg_argv(script, executable, staging))
        measured = qa.evaluate(
            staging, staging / "video.mp4",
            _probe(staging, executable, ffprobe), script["total_seconds"],
        )
        if not measured["ok"]:
            return {"dry_run": False, "qa": measured, "manifest": manifest}
        names = [
            *(s["id"] + ".png" for s in prototype._active(script)),
            "voice-track.wav", "video.mp4",
        ]
        with prototype._locked_directory(staging) as fd:
            outputs = {name: prototype._existing(fd, name) for name in names}
        if any(raw is None for raw in outputs.values()):
            raise RuntimeError("Render output missing")
        updated = dict(manifest)
        updated.update(
            video_file="video.mp4", render="rendered_local", published=False,
            publication={"enabled": False},
            video_sha256=hashlib.sha256(outputs["video.mp4"]).hexdigest(),
        )
        records = {entry["name"]: entry for entry in manifest["files"]}
        for name, raw in outputs.items():
            records[name] = {
                "name": name, "bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
        updated["files"] = [records[name] for name in sorted(records)]
        with prototype._locked_directory(directory) as fd:
            for name, raw in originals.items():
                if prototype._existing(fd, name) != raw:
                    raise ValueError("Package changed during rendering")
            # Backups survive both success and rollback.
            previous = {name: prototype._existing(fd, name) for name in outputs}
            old_manifest = prototype._existing(fd, "manifest.json")
            installed = []
            try:
                for name, raw in outputs.items():
                    _atomic(fd, name, raw)
                    installed.append(name)
                _atomic(fd, "manifest.json", prototype._json_bytes(updated))
            except Exception as error:
                try:
                    for name in reversed(installed):
                        if previous[name] is None:
                            os.unlink(name, dir_fd=fd)
                        else:
                            _atomic(fd, name, previous[name])
                    _atomic(fd, "manifest.json", old_manifest)
                except Exception as rollback:
                    raise RuntimeError(
                        f"Commit failed; restoration also failed: {rollback}"
                    ) from error
                raise
        return {"dry_run": False, "qa": measured, "manifest": updated}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package")
    parser.add_argument("--ffmpeg")
    parser.add_argument("--ffprobe")
    parser.add_argument("--rasterizer")
    parser.add_argument("--rasterizer-python")
    parser.add_argument("--voice", default="silent")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = render_package(
            args.package, ffmpeg=args.ffmpeg, ffprobe=args.ffprobe,
            rasterizer=args.rasterizer, rasterizer_python=args.rasterizer_python,
            voice=args.voice, dry_run=not args.execute,
        )
        if result["dry_run"]:
            for command in result["commands"]:
                print(json.dumps(command, ensure_ascii=False))
        else:
            print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 0 if result.get("qa", {"ok": True})["ok"] else 1
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
