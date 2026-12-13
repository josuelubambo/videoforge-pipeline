"""Offline word timestamps using an explicitly installed local Whisper model."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path


def resolve_model(models, requested):
    """Resolve an installed model without importing Whisper or downloading."""
    root = Path(models) / "whisper"
    if not requested or not all(
        character.isalnum() or character in ".-_" for character in requested
    ):
        raise ValueError("Invalid ASR model name")
    names = [requested]
    if requested == "small.en":
        names.append("base.en")
    for name in names:
        snapshots = root / f"models--Systran--faster-whisper-{name}" / "snapshots"
        candidates = sorted(snapshots.glob("*"))
        candidates.append(root / name)
        for candidate in candidates:
            if (candidate / "model.bin").is_file():
                return candidate, name
    raise RuntimeError(
        f"Local ASR model missing: {', '.join(names)}; downloads are disabled; "
        "whisper/model.bin alone cannot identify a model; "
        "use a named model directory such as whisper/base.en"
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("audio")
    parser.add_argument("--models", required=True)
    parser.add_argument(
        "--model", default=os.environ.get("VIDEOFORGE_ASR_MODEL", "small.en"),
    )
    parser.add_argument("--hotwords")
    parser.add_argument("--threads", type=int, choices=range(1, 9), default=4)
    args = parser.parse_args()
    os.environ["OMP_NUM_THREADS"] = str(args.threads)
    os.environ["CT2_INTRA_THREADS"] = str(args.threads)
    import numpy as np
    import soundfile
    os.environ["HF_HUB_OFFLINE"] = "1"
    from faster_whisper import WhisperModel

    samples, rate = soundfile.read(args.audio, dtype="float32")
    if samples.ndim > 1:
        samples = samples.mean(axis=1)
    if rate != 16000:
        count = round(len(samples) * 16000 / rate)
        samples = np.interp(
            np.arange(count) * rate / 16000, np.arange(len(samples)), samples,
        ).astype("float32")
    import sys

    model_path, model_name = resolve_model(args.models, args.model)
    model = WhisperModel(
        str(model_path), device="cpu", compute_type="int8", local_files_only=True,
        cpu_threads=args.threads,
    )
    print(f"asr_model={model_name}", file=sys.stderr, flush=True)
    segments, _ = model.transcribe(samples, word_timestamps=True, language="en",
                                   hotwords=args.hotwords)
    words = [
        {"word": w.word.strip(), "start": float(w.start), "end": float(w.end)}
        for segment in segments for w in (segment.words or [])
    ]
    print(json.dumps(words, allow_nan=False))


if __name__ == "__main__":
    main()
