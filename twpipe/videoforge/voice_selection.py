"""One-storyboard override backed by the owner's sealed listening sample."""
import hashlib
import json
from pathlib import Path
import re


from .provenance import digest


def sealed_c01(path):
    raw = Path(path).read_bytes()
    # Decode only the object carrying the C01 sample code.
    marker = re.search(rb'"sample_code"\s*:\s*"C01"', raw)
    if not marker:
        raise ValueError("owner_selection_missing_sample")
    start = raw.rfind(b"{", 0, marker.start())
    match = re.match(rb'\{(?:"(?:[^"\\]|\\.)*"|[^"{}])*\}', raw[start:])
    if not match:
        raise ValueError("owner_selection_invalid_seal")
    entry = json.loads(match[0])
    if entry.get("sample_code") != "C01":
        raise ValueError("owner_selection_invalid_seal")
    return entry, hashlib.sha256(raw).hexdigest()


def load_owner_selection(path):
    try:
        selection = json.loads(Path(path).read_text(encoding="utf-8"))
        entry, seal_hash = sealed_c01(selection["seal_path"])
        expected = dict(sample="C01", sample_sha256=entry["wav_sha256"],
                        engine=entry["engine"], voice_id=entry["voice_id"],
                        params={"speed": entry["speed"]}, model=entry["model"],
                        model_version=entry["package"].split("==", 1)[1],
                        seal_sha256=seal_hash, status="owner_preference",
                        expressed_on="2026-11-18")
        if (any(selection[field] != value for field, value in expected.items())
                or type(selection["params"]["speed"]) not in {int, float}
                or selection["validated_by_ear"] is not False
                or not selection["note"].strip()
                or digest(selection["sample_path"]) != expected["sample_sha256"]):
            raise ValueError("selection mismatch")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
        raise ValueError("owner_selection_integrity") from exc
    return selection


def apply_owner_selection(voice, selection):
    return {**voice, "engine": selection["engine"], "voice_id": selection["voice_id"],
            "params": dict(selection["params"]),
            "model": selection["model"],
            "version": selection["model_version"],
            "selection": {field: selection[field] for field in ("sample", "sample_sha256")}
            | {"source": "owner_preference"},
            "listening_validation": {"status": "pending_human", "by": None, "date": None,
                                     "render_sha256": None, "evidence_ref": None}}
