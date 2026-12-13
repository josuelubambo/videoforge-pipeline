#!/usr/bin/env python3
"""Check a narration WAV and emit JSON plus a Markdown result line."""
import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from twpipe.videoforge import voice_check


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav")
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--ffmpeg", default=os.environ.get("TWPIPE_FFMPEG", "ffmpeg"))
    parser.add_argument("--python", default=os.environ.get("TWPIPE_TTS_PYTHON", sys.executable))
    parser.add_argument("--models", default=os.environ.get("TWPIPE_TTS_MODELS"))
    parser.add_argument("--no-asr", action="store_true")
    parser.add_argument("--threads", type=int, default=4, choices=range(1, 5))
    args = parser.parse_args()
    result = voice_check.measure(
        args.wav, json.loads(args.manifest.read_text()), binary=args.ffmpeg,
        python=args.python, models=None if args.no_asr else args.models, threads=args.threads,
    )
    encoded = json.dumps(result, indent=2, ensure_ascii=False)
    if args.json:
        with args.json.open("x", encoding="utf-8") as output:
            output.write(encoded + "\n")
    else:
        print(encoded)
    print(voice_check.markdown(result))
    return {"PASS": 0, "FAIL": 1, "UNKNOWN": 2}[result["status"]]


if __name__ == "__main__":
    sys.exit(main())
