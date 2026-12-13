"""Voice policy and an append-only journal of local rendering and listening."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
from datetime import date

CANDIDATES = ("af_heart", "af_bella", "af_sarah", "am_michael", "am_adam")
ROOT = Path(__file__).resolve().parents[2]
PIPER_MODEL = "en_US-libritts-high.onnx"
KOKORO_MODEL = "kokoro-v1.0.onnx"


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def journal_path():
    return Path(os.environ.get("VIDEOFORGE_VOICE_HISTORY",
                               ROOT / "essais/voice-history.jsonl"))


def history(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as stream:
        fcntl.flock(stream, fcntl.LOCK_SH)
        return [json.loads(line) for line in stream if line.strip()]


def append(path, event, *, once=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+", encoding="utf-8") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        if once:
            stream.seek(0)
            if any(json.loads(line) == event for line in stream if line.strip()):
                return
        stream.write(json.dumps(event, sort_keys=True) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def human_evidence(event, hash_field):
    if not all(isinstance(event.get(key), str) and event[key].strip()
               for key in ("approved_by", "decision_statement", "date", hash_field)):
        return False
    statement = event["decision_statement"].strip()
    if len(statement) < 20 or len(re.findall(r"\b[^\W_]+\b", statement)) < 4:
        return False
    try:
        date.fromisoformat(event["date"])
    except ValueError:
        return False
    return re.fullmatch(r"[0-9a-f]{64}", event[hash_field]) is not None


def segment_voice(brief):
    voices = {segment["voice"] for segment in [brief["hook"], *brief["beats"], brief["cta"]]
              if "voice" in segment}
    if len(voices) > 1:
        raise ValueError("voice_mismatch")
    return next(iter(voices), None)


def select(available, events, *, model_sha256, pilot=False):
    decisions = {}
    for event in events:
        if (event.get("event") == "candidate_listening"
                and event.get("voice_id") in CANDIDATES
                and event.get("listening_state") != "validated_by_ear"
                and event.get("model_sha256") == model_sha256
                and human_evidence(event, "wav_sha256")):
            decisions[event["voice_id"]] = event.get("candidate_status")
    qualified = [v for v in CANDIDATES if v in available and decisions.get(v) == "qualified"]
    if pilot and len(qualified) < 3:
        raise ValueError("multivoice_pilot_requires_three_qualified_kokoro")
    mode = "qualified_cycle" if qualified else "technical_unvalidated"
    pool = qualified or [v for v in CANDIDATES if v in available]
    if not pool:
        raise ValueError("voice_key_absent")
    # If the latest accepted Short used Piper, the latest accepted Kokoro
    # still supplies the rotation anchor. Listening decisions are independent.
    previous = next((item["effective_voice"] for item in reversed(events)
                     if item.get("event") == "short_accepted"
                     and item.get("qa_ok") is True
                     and item.get("listening_state") == "pending_human"
                     and item.get("engine") == "kokoro"
                     and item.get("effective_voice") in CANDIDATES), None)
    if previous is None:
        order = pool
    else:
        index = CANDIDATES.index(previous) + 1
        order = [v for v in CANDIDATES[index:] + CANDIDATES[:index] if v in pool]
    first = order[0]
    alternate = next((v for v in order[1:] if v != previous), None)
    return first, alternate, mode


def record_accepted(path, manifest):
    if manifest["qa"]["ok"] is not True:
        raise ValueError("rotation_requires_qa_ok")
    summary = manifest["voice"]
    append(path, dict(event="short_accepted", qa_ok=True,
                      listening_state="pending_human", engine=summary["engine"],
                      effective_voice=summary["effective_voice"],
                      video_sha256=manifest["video_sha256"]), once=True)


def record_listening(decision_path, artifact, path, *, seal=None):
    """Import a dated decision supplied explicitly by the human listener."""
    decision = json.loads(Path(decision_path).read_text(encoding="utf-8"))
    artifact = Path(artifact)
    event = decision.get("event")
    if event == "candidate_listening" and artifact.suffix == ".wav":
        field = "wav_sha256"
        if (decision.get("listening_state") == "validated_by_ear"
                or decision.get("candidate_status") not in {"qualified", "rejected", "deferred"}
                or decision.get("voice_id") not in CANDIDATES
                or not re.fullmatch(r"[0-9a-f]{64}", decision.get("model_sha256", ""))):
            raise ValueError("invalid_candidate_decision")
        if seal is None:
            raise ValueError("candidate_listening_requires_seal")
        samples = json.loads(Path(seal).read_text(encoding="utf-8"))["samples"]
        if not any(sample["sample_code"] == artifact.stem
                   and all(sample[key] == decision[key] for key in (
                       "voice_id", "model_sha256", "wav_sha256",
                   )) for sample in samples):
            raise ValueError("candidate_listening_does_not_match_seal")
    elif event == "short_listening" and artifact.name == "video.mp4":
        field = "video_sha256"
        manifest = json.loads(artifact.with_name("manifest.json").read_text(encoding="utf-8"))
        narration = manifest["voice"]
        if (manifest["qa"]["ok"] is not True
                or manifest[field] != decision.get(field)
                or decision.get("listening_state") not in {"validated_by_ear", "rejected_by_ear"}):
            raise ValueError("invalid_short_decision")
        decision.update(engine=narration["engine"], effective_voice=narration["effective_voice"])
    else:
        raise ValueError("invalid_listening_artifact")
    if not human_evidence(decision, field) or digest(artifact) != decision[field]:
        raise ValueError("invalid_listening_evidence")
    append(path, decision)


def listening_state(events, video_sha256):
    for event in reversed(events):
        if (event.get("event") == "short_listening"
                and event.get("video_sha256") == video_sha256
                and human_evidence(event, "video_sha256")
                and event.get("listening_state") in {"validated_by_ear", "rejected_by_ear"}):
            return event["listening_state"]
    return "pending_human"
