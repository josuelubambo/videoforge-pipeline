"""Load operator-approved brand pronunciations for whole-utterance synthesis."""
import json
import os
from pathlib import Path
import re


def matching_entries(segments, path=None):
    path = path or os.environ.get("VIDEOFORGE_BRAND_LEXICON")
    if not path:
        return [[] for _ in segments]
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    entries = data if isinstance(data, list) else data["entries"]
    return [
        [entry for entry in entries if re.search(
            r"(?<!\w)" + re.escape(entry["spelling"]) + r"(?!\w)",
            segment["text"], re.IGNORECASE,
        )]
        for segment in segments
    ]


def require_adapter(entries, provider, runtime_version, model_sha256, *, trial=False, proof_path=None):
    matching = [entry for group in entries for entry in group]
    if not matching:
        return
    if any(not entry.get("phonemes") or not (
        (entry.get("status") == "approved" and entry.get("approved_by") and entry.get("date"))
        or (trial and entry.get("status") == "pending_human" and entry.get("approved_by") is None)
    ) for entry in matching):
        raise ValueError("brand_pronunciation_unqualified")
    proof_path = proof_path or os.environ.get("VIDEOFORGE_PHONEME_PROOF")
    proof = json.loads(Path(proof_path).read_text(encoding="utf-8")) if proof_path else {}
    if (runtime_version != "0.6.1" or proof.get("kokoro_onnx") != runtime_version
            or proof.get("model_sha256") != model_sha256
            or proof.get("is_phonemes_verified") is not True):
        raise ValueError("phoneme_adapter_unqualified")
    if provider != "kokoro":
        raise ValueError("phoneme_adapter_missing")
