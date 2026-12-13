#!/usr/bin/env python3
"""Generate a private C01 narration trial, with no render or rotation writes."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from twpipe.videoforge import provenance, storyboard, storyboard_render, visual, voice_selection


def output_path(path):
    output = Path(path).absolute()
    experiments = ROOT / "essais"
    if (not output.is_relative_to(experiments) or output.suffix != ".wav"
            or output.is_relative_to(experiments / "renders")
            or {"outbox", ".git", ".."}.intersection(output.parts)
            or any(parent.is_symlink() for parent in [output, *output.parents])):
        raise ValueError("voice_trial_output_forbidden")
    return output


def profile(path, document):
    ids = [item["narration"]["segment_id"] for item in [
        document["scenes"][0], document["disclosure"], *document["scenes"][1:],
    ]]
    if (any(not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,119}", value)
            for value in ids) or len(set(ids)) != len(ids)):
        raise ValueError("voice_trial_segment_id")
    options = dict(spoken={}, pauses={}, trim=False, lexicon=None, proof=None)
    if path is None:
        return options
    data = json.loads(storyboard_render.local_input(path).read_text())
    if set(data) != {"spoken", "pauses", "trim", "pending_lexicon"}:
        raise ValueError("voice_trial_profile")
    if (not isinstance(data["spoken"], dict) or not isinstance(data["pauses"], dict)
            or set(data["spoken"]) - set(ids) or set(data["pauses"]) - set(ids[:-1])
            or any(not isinstance(value, str) for value in data["spoken"].values())
            or any(type(value) not in (int, float) or not math.isfinite(value)
                   or not .15 <= value <= .45 for value in data["pauses"].values())
            or type(data["trim"]) is not bool or type(data["pending_lexicon"]) is not bool):
        raise ValueError("voice_trial_profile")
    options.update(spoken=data["spoken"], pauses=data["pauses"], trim=data["trim"])
    if data["pending_lexicon"]:
        options.update(lexicon=ROOT / "tests/fixtures/lexicon/lexique-marques.json",
                       proof=ROOT / "voix/preuve-kokoro-is-phonemes.json")
    return options


def generate(brief, output, profile_path, *, binary, python, models, threads):
    output = output_path(output)
    metadata = output.with_suffix(".json")
    if any(path.exists() or path.is_symlink() for path in (output, metadata)):
        raise ValueError("voice_trial_output_collision")
    document = storyboard.load_storyboard(storyboard_render.local_input(brief))
    if document["disclosure"]["text"] != storyboard.DISCLOSURE:
        raise ValueError("disclosure_text")
    options = profile(profile_path, document)
    owner = voice_selection.load_owner_selection(ROOT / "essais/voix/selection-proprietaire.json")
    document["voice"] = voice_selection.apply_owner_selection(document["voice"], owner)
    timeline = visual.frame_plan(document["scenes"])
    if timeline[-1][1] > 24 * visual.FPS:
        raise ValueError("voice_trial_duration_limit")
    with tempfile.TemporaryDirectory(prefix=".voice-trial-", dir=output.parent) as work:
        audio, records, _, _, report = storyboard_render.narration(
            document, timeline, Path(work), binary=binary, python=python, models=models,
            threads=threads, owner=owner, trial=options,
        )
        report.update(purpose="voice_trial", publishable=False, published=False,
                      listening="pending_human", narration=records,
                      narration_sha256=provenance.digest(audio))
        created = []
        try:
            with output.open("xb") as target, audio.open("rb") as source:
                created.append(output)
                shutil.copyfileobj(source, target)
            with metadata.open("x", encoding="utf-8") as target:
                created.append(metadata)
                json.dump(report, target, indent=2, ensure_ascii=False)
                target.write("\n")
        except OSError:
            for path in created:
                path.unlink()
            raise
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("storyboard")
    parser.add_argument("output")
    parser.add_argument("--profile")
    parser.add_argument("--ffmpeg", default=os.environ.get("TWPIPE_FFMPEG", "ffmpeg"))
    parser.add_argument("--python", default=os.environ.get("TWPIPE_TTS_PYTHON", sys.executable))
    parser.add_argument("--models", default=os.environ.get("TWPIPE_TTS_MODELS"), required="TWPIPE_TTS_MODELS" not in os.environ)
    parser.add_argument("--threads", type=int, default=4, choices=range(1, 5))
    args = parser.parse_args()
    try:
        generate(args.storyboard, args.output, args.profile, binary=args.ffmpeg,
                 python=args.python, models=args.models, threads=args.threads)
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(2, f"{error}\n")


if __name__ == "__main__":
    main()
