"""External-environment adapter. Third-party imports stay outside twpipe."""
from __future__ import annotations

import argparse
from importlib.metadata import version
import json
import re
import os
from pathlib import Path
import sys


def catalog(models):
    import numpy as np
    with np.load(models / "voices-v1.0.bin", allow_pickle=False) as voices:
        keys = sorted(voices.files)
    return {
        "total": len(keys),
        "american_english": [key for key in keys if key.startswith(("af_", "am_"))],
        "kokoro": version("kokoro-onnx"),
        "piper": version("piper-tts"),
    }


def phonemize(engine, text, entries):
    phonemes = engine.tokenizer.phonemize(text, lang="en-us")
    replacements = {}
    for entry in entries:
        original = engine.tokenizer.phonemize(entry["spelling"], lang="en-us")
        if not original or original in replacements:
            raise ValueError("phoneme_adapter_missing")
        count = len(re.findall(r"(?<!\S)" + re.escape(original) + r"(?!\w)", phonemes))
        expected = len(re.findall(r"(?<!\w)" + re.escape(entry["spelling"]) +
                                  r"(?!\w)", text, re.IGNORECASE))
        if count != expected:
            raise ValueError("phoneme_adapter_missing")
        replacements[original] = entry["phonemes"]
    pattern = "|".join(map(re.escape, sorted(replacements, key=len, reverse=True)))
    return re.sub(r"(?<!\S)(?:" + pattern + r")(?!\w)",
                  lambda match: replacements[match[0]], phonemes)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", choices=["kokoro", "piper", "catalog"], required=True)
    parser.add_argument("--models", required=True)
    parser.add_argument("--voice")
    parser.add_argument("--speed", type=float, default=1)
    parser.add_argument("--output")
    parser.add_argument("--threads", type=int, choices=range(1, 5), default=4)
    parser.add_argument("--phoneme-entries", action="store_true")
    args = parser.parse_args()
    os.environ["OMP_NUM_THREADS"] = str(args.threads)
    os.environ["OPENBLAS_NUM_THREADS"] = str(args.threads)
    os.environ["CT2_INTRA_THREADS"] = str(args.threads)
    models = Path(args.models)
    if args.provider == "catalog":
        print(json.dumps(catalog(models)))
        return
    if not args.voice or not args.output:
        parser.error("voice and output required")
    if not 0.9 <= args.speed <= 1.15:
        parser.error("speed outside 0.9–1.15")
    text = sys.stdin.read()
    if not text.strip():
        parser.error("empty speech")
    output = Path(args.output)
    if output.exists() or output.is_symlink():
        parser.error("output already exists or is symbolic")
    if args.provider == "kokoro":
        import onnxruntime as ort
        import soundfile
        from kokoro_onnx import Kokoro

        options = ort.SessionOptions()
        options.intra_op_num_threads = args.threads
        options.inter_op_num_threads = 1
        session = ort.InferenceSession(str(models / "kokoro-v1.0.onnx"),
                                       sess_options=options, providers=["CPUExecutionProvider"])
        engine = Kokoro.from_session(session, str(models / "voices-v1.0.bin"))
        if args.phoneme_entries:
            if version("kokoro-onnx") != "0.6.1":
                parser.error("phoneme_adapter_unqualified")
            payload = json.loads(text)
            text = phonemize(engine, payload["text"], payload["entries"])
        samples, rate = engine.create(
            text, voice=args.voice, speed=args.speed, lang="en-us",
            is_phonemes=args.phoneme_entries,
        )
        soundfile.write(args.output, samples, rate, subtype="PCM_16")
    else:
        if args.phoneme_entries:
            parser.error("phoneme_adapter_missing")
        model = models / "en_US-libritts-high.onnx"
        prefix = "en_US-libritts-high:"
        if not args.voice.startswith(prefix):
            parser.error("explicit Piper speaker required")
        speaker = int(args.voice.removeprefix(prefix))
        from piper import PiperVoice, SynthesisConfig
        import wave

        voice = PiperVoice.load(model)
        if not 0 <= speaker < voice.config.num_speakers:
            parser.error("unknown Piper speaker")
        with wave.open(args.output, "wb") as wav:
            voice.synthesize_wav(text, wav, syn_config=SynthesisConfig(
                speaker_id=speaker, length_scale=1 / args.speed))


if __name__ == "__main__":
    main()
