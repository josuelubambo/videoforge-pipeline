"""Local record of accepted VIDEOFORGE outputs."""
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess

from . import provenance, readiness, visual, voice

JOURNAL = Path(__file__).resolve().parents[2] / "essais/renders/journal.jsonl"
MISMATCH = "render_journal_mismatch"


@contextmanager
def opened(*, append=False):
    if JOURNAL.parent.resolve() != JOURNAL.parent:
        raise ValueError(MISMATCH)
    if append:
        JOURNAL.parent.mkdir(exist_ok=True)
    directory = os.open(JOURNAL.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        flags = os.O_RDWR | os.O_APPEND | os.O_CREAT if append else os.O_RDONLY
        fd = os.open(JOURNAL.name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600,
                     dir_fd=directory)
        with os.fdopen(fd, "ab" if append else "rb") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX if append else fcntl.LOCK_SH)
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or stat.S_IMODE(info.st_mode) != 0o600):
                raise ValueError(MISMATCH)
            yield stream
    finally:
        os.close(directory)


def fingerprint(data):
    return hashlib.sha256(data).hexdigest()


def record(video, manifest_path, *, expected_raw, storyboard_sha256, media_sha256):
    with provenance.open_regular(manifest_path) as stream:
        raw = stream.read()
    if raw != expected_raw:
        raise ValueError(MISMATCH)
    manifest = json.loads(raw)
    with provenance.open_regular(video) as stream:
        video_sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
    if video_sha256 != manifest.get("video_sha256"):
        raise ValueError(MISMATCH)
    entry = {
        "video_sha256": video_sha256,
        "manifest_sha256": fingerprint(raw),
        "purpose": manifest["purpose"],
        "product_media_ready": manifest["product_media_ready"],
        "commercial_status": manifest["commercial_status"],
        "publishable": manifest["publishable"],
        "published": manifest["published"],
        "storyboard_sha256": storyboard_sha256,
        "media_sha256": sorted(set(media_sha256)),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    with opened(append=True) as stream:
        fd = stream.fileno()
        size = os.fstat(fd).st_size
        prefix = b"\n" if size and os.pread(fd, 1, size - 1) != b"\n" else b""
        stream.write(prefix + json.dumps(entry, separators=(",", ":")).encode() + b"\n")
        stream.flush()
        os.fsync(stream.fileno())


def decoded_video(binary, threads, video, *, inherited=()):
    command = visual.ffmpeg_args(binary, threads) + [
        "-xerror", *visual.media_input(video, threads), "-map", "0:v:0",
        "-an", "-fps_mode", "passthrough", "-threads", str(threads),
        "-progress", "pipe:1", "-nostats", "-f", "null", "-",
    ]
    progress = voice.run(command, threads=threads, timeout=120, pass_fds=inherited).stdout
    frames = re.findall(r"^frame=\s*(\d+)$", progress, re.M)
    times = re.findall(r"^out_time_us=(\d+)$", progress, re.M)
    if not frames or not times or not progress.rstrip().endswith("progress=end"):
        raise ValueError(MISMATCH)
    return int(frames[-1]), int(times[-1]) / 1_000_000


def verify(video, raw, manifest, *, binary, threads=4):
    """Verify the exact bytes used by the caller and decode that same snapshot."""
    gate = manifest.get("product_media_ready")
    if (manifest.get("purpose") != "commercial" or not isinstance(gate, dict)
            or gate.get("status") != readiness.READY or gate.get("ready") is not True
            or manifest.get("commercial_status") != "PASS"
            or manifest.get("publishable") is not False or manifest.get("published") is not False):
        raise ValueError(MISMATCH)
    expected = {
        "video_sha256": fingerprint(video),
        "manifest_sha256": fingerprint(raw),
        "purpose": "commercial",
        "product_media_ready": gate,
        "commercial_status": "PASS",
        "publishable": False,
        "published": False,
    }
    if expected["video_sha256"] != manifest.get("video_sha256"):
        raise ValueError(MISMATCH)
    try:
        with opened() as stream:
            for line in stream:
                if not line.endswith(b"\n"):
                    continue
                try:
                    entry = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if (isinstance(entry, dict) and entry.get("publishable") is False
                        and entry.get("published") is False
                        and all(entry.get(field) == value for field, value in expected.items())):
                    break
            else:
                raise ValueError(MISMATCH)
        # An inherited anonymous file keeps the data seekable and avoids path swaps.
        with os.fdopen(os.memfd_create("videoforge-qa"), "w+b") as snapshot:
            snapshot.write(video)
            snapshot.seek(0)
            fd = snapshot.fileno()
            frames, duration = decoded_video(binary, threads, f"/proc/self/fd/{fd}", inherited=(fd,))
        measurements = manifest["measurements"]
        declared_duration = manifest["duration_seconds"]
        if (type(measurements["video_frames"]) is not int or frames != measurements["video_frames"]
                or type(declared_duration) not in (int, float)
                or not abs(duration - declared_duration) <= 0.000001
                or measurements["duration_seconds"] != declared_duration):
            raise ValueError(MISMATCH)
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        raise ValueError(MISMATCH) from None
