"""Local provenance validation for the proposed Short contract."""
from __future__ import annotations

import hashlib
import json
import os
import stat
from contextlib import contextmanager
from pathlib import Path

SOURCES = {"pexels", "owner", "amazon_paapi", "generated_local"}


@contextmanager
def open_regular(path):
    """Walk every component through directory descriptors without following links."""
    path = Path(path).absolute()
    directory = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for component in path.parts[1:-1]:
            following = os.open(
                component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                dir_fd=directory,
            )
            os.close(directory)
            directory = following
        fd = os.open(
            path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
            dir_fd=directory,
        )
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError("Expected regular file")
            yield stream
    finally:
        os.close(directory)


def digest(path):
    h = hashlib.sha256()
    with open_regular(path) as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def canonical(value):
    return json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def inspect_media(path, *, base=None):
    path = Path(path)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("Media must be relative to its base")
    path = Path(base or ".").absolute() / path
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Media absent or symbolic: {path}")
    sidecar = Path(str(path) + ".provenance.json")
    if sidecar.is_symlink() or not sidecar.is_file():
        raise ValueError(f"Provenance missing: {sidecar}")
    with open_regular(sidecar) as stream:
        sidecar_raw = stream.read()
    record = json.loads(sidecar_raw)
    if not isinstance(record, dict):
        raise ValueError("Provenance must be an object")
    if record.get("source") not in SOURCES or record.get("authorized") is not True:
        raise ValueError("Unauthorized provenance")
    if not isinstance(record.get("license"), str) or not record["license"].strip():
        raise ValueError("License missing")
    for field in ("url", "author"):
        if field not in record or (
            record[field] is not None and not isinstance(record[field], str)
        ):
            raise ValueError(f"Invalid provenance {field}")
    sha = digest(path)
    if record.get("sha256") != sha:
        raise ValueError(f"Media hash mismatch: {path}")
    return {
        "file": str(path), "sha256": sha, "provenance": record,
        "provenance_sha256": hashlib.sha256(sidecar_raw).hexdigest(),
    }


def collect(brief, base):
    segments = [brief["hook"], *brief["beats"]]
    records = []
    base = Path(base).absolute()
    current = Path(base.anchor)
    for component in base.parts[1:]:
        current = current / component
        if current.is_symlink():
            raise ValueError("Symbolic media root refused")
    for index, segment in enumerate(segments):
        key = "clip" if index == 0 else "image"
        value = segment.get(key)
        if not isinstance(value, str) or not value:
            raise ValueError(f"Missing {key}")
        relative = Path(value)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Media must be relative to the brief directory")
        current = base
        for part in relative.parts:
            current = current / part
            if current.is_symlink():
                raise ValueError("Symbolic media paths refused")
        records.append(inspect_media(relative, base=base))
    return records


def fingerprint(brief, records):
    return hashlib.sha256(canonical({
        "brief": brief,
        "media": [
            {"sha256": r["sha256"], "provenance_sha256": r["provenance_sha256"]}
            for r in records
        ],
    })).hexdigest()
