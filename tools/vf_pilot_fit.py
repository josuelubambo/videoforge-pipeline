#!/usr/bin/env python3
"""Measure whether a pilot script fits its scene windows at natural speed.

Synthesizes each spoken segment once with the pilot's declared Kokoro voice at
speed 1.0 (private WAVs under essais/, no render, no rotation write), then
applies the render's own window fit with the ×1.08 tempo ceiling.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from twpipe.videoforge import storyboard, storyboard_render as render, visual, voice  # noqa: E402

FAST_WPM = 190


def measure(brief, cache, *, python, models, ffmpeg, threads=4):
    document = storyboard.load_storyboard(brief)
    scenes = document["scenes"]
    spoken = [scenes[0], document["disclosure"], *scenes[1:]]
    texts = [scenes[0]["approved_text"], document["disclosure"]["text"],
             *(scene["approved_text"] for scene in scenes[1:])]
    speaker = document["voice"]["voice_id"]
    cache.mkdir(parents=True, exist_ok=True)
    records = []
    for item, text in zip(spoken, texts):
        key = hashlib.sha256(f"{speaker}|1.0|{text}".encode()).hexdigest()[:16]
        path = cache / f"{item['narration']['segment_id']}-{key}.wav"
        if path.exists():
            seconds = voice.duration(path)
        else:
            seconds = voice.tts_segment(text, speaker, path, python=python, models=models,
                                        provider="kokoro", speed=1.0, threads=threads,
                                        ffmpeg=ffmpeg)["duration_seconds"]
        words = len(text.split())
        records.append(dict(segment_id=item["narration"]["segment_id"], text=text,
                            words=words, duration_seconds=round(seconds, 3),
                            wpm=round(60 * words / seconds, 1), fast=60 * words / seconds > FAST_WPM))
    timeline = visual.frame_plan(scenes)
    gaps = [.08] * (len(records) - 1) + [0]
    result = dict(pilot=str(brief), voice=speaker, segments=records,
                  speech_seconds=round(sum(r["duration_seconds"] for r in records), 3),
                  video_seconds=timeline[-1][1] / visual.FPS)
    try:
        tempo, _ = render.narration_plan(scenes, timeline, records, gaps, False)
        result.update(fits=True, tempo=tempo)
    except voice.NarrationDurationError as error:
        result.update(fits=False, error=str(error))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("storyboards", nargs="+")
    parser.add_argument("--cache", default=str(ROOT / "essais/voix-pilotes"))
    args = parser.parse_args()
    cache = Path(args.cache).absolute()
    if not cache.is_relative_to(ROOT / "essais") or "renders" in cache.parts or "outbox" in cache.parts:
        parser.exit(2, "cache must stay under essais/, outside renders and outbox\n")
    for brief in args.storyboards:
        print(json.dumps(measure(Path(brief), cache / Path(brief).stem,
                                 python=os.environ.get("TWPIPE_TTS_PYTHON", sys.executable),
                                 models=os.environ["TWPIPE_TTS_MODELS"],
                                 ffmpeg=os.environ.get("TWPIPE_FFMPEG", "ffmpeg")), ensure_ascii=False))


if __name__ == "__main__":
    main()
