"""Generate the blind WAV series from the repository listening plan."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import random
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from twpipe.videoforge import rotation, voice


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seal", type=Path, required=True)
    args = parser.parse_args()
    plan = (rotation.ROOT / "schemas/PLAN-ECOUTE.md").read_text()
    texts = dict(re.findall(r"### Texte ([ABC]) .*?\n```\n([^\n]+)\n```", plan, re.S))
    if set(texts) != set("ABC"):
        parser.error("the three canonical excerpts are required")
    catalog = voice.catalog(sys.executable, args.models)
    if not set(rotation.CANDIDATES) <= set(catalog["american_english"]):
        parser.error("voice_key_absent")
    seed = int.from_bytes(os.urandom(16), "big")
    pairs = [(v, key) for v in rotation.CANDIDATES for key in "ABC"]
    random.Random(seed).shuffle(pairs)
    model = rotation.KOKORO_MODEL
    model_sha = rotation.digest(args.models / model)
    args.output.mkdir(parents=True, exist_ok=False)
    args.seal.parent.mkdir(parents=True, exist_ok=True)
    records = []
    fd = os.open(args.seal, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as seal:
        for number, (candidate, text_id) in enumerate(pairs, 1):
            output = args.output / f"C{number:02d}.wav"
            voice.run([sys.executable, voice.HELPER, "--provider", "kokoro",
                       "--models", args.models, "--voice", candidate, "--speed", "1.0",
                       "--output", output], input=texts[text_id], timeout=180)
            records.append(dict(sample_code=output.stem, voice_id=candidate,
                                engine="kokoro", model=model, model_sha256=model_sha,
                                package="kokoro-onnx==" + catalog["kokoro"], speed=1.0,
                                text_id=text_id, text=texts[text_id],
                                generated_at=datetime.now(timezone.utc).isoformat(),
                                wav_sha256=rotation.digest(output),
                                wav_duration_s=voice.duration(output)))
        json.dump({"seed": seed, "samples": records}, seal, indent=2)
        seal.write("\n")


if __name__ == "__main__":
    main()
