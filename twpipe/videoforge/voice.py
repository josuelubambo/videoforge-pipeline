"""Single-voice narration, whole-video fallback and two-pass normalization."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import wave

from . import lexicon, rotation

MAX_NARRATION_TEMPO = 1.08
# Rotation voices speak at their natural speed. A storyboard may only adjust it
# within these bounds, and only with an explicit "speed_reason".
ROTATION_SPEED = 1.0
ROTATION_SPEED_BOUNDS = (0.95, MAX_NARRATION_TEMPO)


def rotation_speed(declared):
    """Return (speed, reason) for a rotation voice declared by a storyboard."""
    speed = declared.get("speed", ROTATION_SPEED)
    if isinstance(speed, bool) or not isinstance(speed, (int, float)) or not math.isfinite(speed):
        raise ValueError("rotation_speed_invalid")
    if speed == ROTATION_SPEED:
        return float(speed), "natural"
    low, high = ROTATION_SPEED_BOUNDS
    if not low <= speed <= high:
        raise ValueError("rotation_speed_out_of_bounds")
    reason = declared.get("speed_reason")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("rotation_speed_unjustified")
    return float(speed), reason.strip()

HELPER = Path(__file__).resolve().parents[2] / "tools/vf_tts.py"


class NarrationDurationError(ValueError):
    @classmethod
    def too_long(cls, required, available):
        error = cls(f"narration_too_long: required={required:.3f}s available={available:.3f}s")
        error.details = {
            "code": "narration_too_long",
            "required_seconds": required,
            "available_seconds": available,
        }
        return error


def run(argv, *, input=None, timeout=600, threads=4, pass_fds=()):
    if isinstance(threads, bool) or not isinstance(threads, int) or not 1 <= threads <= 4:
        raise ValueError("threads must be an integer between 1 and 4")
    command = list(map(str, argv))
    if command[:3] != ["nice", "-n", "10"]:
        command = ["nice", "-n", "10", *command]
    environment = os.environ.copy()
    environment.update({
        "OMP_NUM_THREADS": str(threads),
        "CT2_INTRA_THREADS": str(threads),
    })
    return subprocess.run(
        command, input=input, capture_output=True, text=True,
        shell=False, check=True, timeout=timeout, env=environment, pass_fds=pass_fds,
    )


def require_one_voice(records, expected):
    fields = ("engine", "voice", "model_sha256", "speed")
    if not records or any(tuple(record.get(field) for field in fields) != expected
                          for record in records):
        raise ValueError("voice_mix_detected")


def duration(path):
    with wave.open(str(path), "rb") as wav:
        rate = wav.getframerate()
        if rate <= 0:
            raise ValueError("Invalid speech sample rate")
        seconds = wav.getnframes() / rate
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("Empty or zero-duration speech")
    return seconds


def tts_segment(text, voice, output, *, python, models, provider="kokoro",
                speed=1.0, helper=None, runner=None, threads=4, ffmpeg="ffmpeg",
                entries=()):
    if isinstance(threads, bool) or not isinstance(threads, int) or not 1 <= threads <= 4:
        raise ValueError("threads must be an integer between 1 and 4")
    if runner is None:
        def runner(argv, *, input=None):
            return run(argv, input=input, timeout=180, threads=threads)
    if provider not in {"kokoro", "piper"}:
        raise ValueError("Unknown TTS provider")
    if not 0.9 <= speed <= 1.15:
        raise ValueError("Speed must be between 0.9 and 1.15")
    output = Path(output)
    candidate = output.with_name(output.stem + "." + provider + ".wav")
    if any(path.exists() or path.is_symlink() for path in (output, candidate)):
        raise ValueError("Speech output collision")
    argv = [
        python, helper or HELPER, "--provider", provider, "--models", models,
        "--voice", voice, "--speed", str(speed), "--output", candidate,
        "--threads", str(threads),
    ]
    if entries:
        argv.append("--phoneme-entries")
        text = json.dumps({"text": text, "entries": entries})
    try:
        try:
            runner(argv, input=text)
        except subprocess.CalledProcessError as error:
            for code in ("phoneme_adapter_missing", "phoneme_adapter_unqualified"):
                if code in (error.stderr or ""):
                    raise ValueError(code) from error
            raise
        seconds = duration(candidate)
        levels = segment_levels(candidate, ffmpeg=ffmpeg, threads=threads, runner=runner)
        candidate.replace(output)
        return {
            "engine": provider, "duration_seconds": seconds, "voice": voice,
            "speed": speed, "effective_voice": voice, "levels": levels,
            "pronunciation_substitutions": [
                {"spelling": entry["spelling"], "phonemes": entry["phonemes"]}
                for entry in entries
            ],
        }
    finally:
        candidate.unlink(missing_ok=True)


def segment_levels(path, *, ffmpeg, threads=4, runner=None):
    import re

    if runner is None:
        def runner(argv):
            return run(argv, timeout=120, threads=threads)
    result = runner([
        ffmpeg, "-hide_banner", "-nostdin", "-threads", str(threads),
        "-filter_threads", str(threads), "-protocol_whitelist", "file",
        "-i", path, "-vn", "-af", "volumedetect", "-f", "null", "-",
    ])
    values = {}
    for field in ("mean_volume", "max_volume"):
        match = re.search(
            field + r":\s*(-?(?:\d+(?:\.\d+)?|inf))\s*dB", result.stderr,
        )
        values[field] = float(match[1]) if match else None
    if any(value is None or not math.isfinite(value) for value in values.values()):
        raise ValueError("Speech levels unavailable")
    if values["mean_volume"] < -45 or values["max_volume"] < -30:
        raise ValueError("Silent or inaudible speech")
    return values


def assemble_argv(ffmpeg, paths, output, *, threads=4, normalization=None):
    if isinstance(threads, bool) or not isinstance(threads, int) or not 1 <= threads <= 4:
        raise ValueError("threads must be an integer between 1 and 4")
    argv = [ffmpeg, "-hide_banner", "-nostdin", "-y",
            "-filter_complex_threads", str(threads)]
    for path in paths:
        argv += ["-threads", str(threads), "-protocol_whitelist", "file", "-i", str(path)]
    filters = []
    labels = []
    for i in range(len(paths)):
        filters.append(
            f"[{i}:a]aresample=48000,aformat=sample_fmts=fltp:"
            f"channel_layouts=mono,asetpts=PTS-STARTPTS[a{i}]"
        )
        labels.append(f"[a{i}]")
        if i < len(paths) - 1:
            filters.append(
                f"anullsrc=r=48000:cl=mono,atrim=duration=0.15[p{i}]"
            )
            labels.append(f"[p{i}]")
    filters.append("anullsrc=r=48000:cl=mono,atrim=duration=0.5[tail]")
    labels.append("[tail]")
    filters.append(
        "".join(labels) + f"concat=n={len(labels)}:v=0:a=1[joined]"
    )
    norm = "loudnorm=I=-14:TP=-2.0:LRA=11"
    if normalization:
        for name, source in (
            ("measured_I", "input_i"), ("measured_TP", "input_tp"),
            ("measured_LRA", "input_lra"), ("measured_thresh", "input_thresh"),
            ("offset", "target_offset"),
        ):
            value = float(normalization[source])
            if not math.isfinite(value):
                raise ValueError("Invalid loudnorm measurement")
            norm += f":{name}={value}"
        norm += ":linear=true"
    norm += ":print_format=json"
    if normalization:
        norm += (
            f",alimiter=limit={10 ** (-2.0 / 20):.12f}"
            ":level=disabled:latency=true"
        )
    filters.append(f"[joined]{norm}[audio]")
    argv += ["-filter_complex", ";".join(filters), "-map", "[audio]"]
    if normalization:
        argv += ["-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le",
                 "-threads", str(threads), str(output)]
    else:
        argv += ["-f", "null", "-"]
    return argv


def correct_encoded_audio(video, *, ffmpeg, integrated, peak, threads=4):
    """Correct audio only, preserving the encoded image and its timeline."""
    if not all(isinstance(v, (int, float)) and math.isfinite(v)
               for v in (integrated, peak)):
        raise ValueError("Missing finite encoded audio measurements")
    video = Path(video)
    output = video.with_name("audio-corrected.mp4")
    if output.exists() or output.is_symlink():
        raise ValueError("Audio correction output collision")
    gain = min(12.0, -14.0 - integrated)
    # Keep a margin for AAC overshoot. Limiting handles peaks when raising I.
    if peak > -1.0:
        gain = min(gain, -2.0 - peak)
    limiter = 10 ** (-2.0 / 20)
    try:
        run([
            ffmpeg, "-hide_banner", "-nostdin", "-y",
            "-filter_threads", str(threads), "-threads", str(threads),
            "-protocol_whitelist", "file", "-i", video, "-map", "0:v:0", "-map", "0:a:0",
            "-c:v", "copy", "-af",
            f"volume={gain:.8f}dB,"
            f"alimiter=limit={limiter:.12f}:level=disabled:latency=true",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "1",
            "-threads", str(threads), "-movflags", "+faststart", output,
        ])
        output.replace(video)
    finally:
        output.unlink(missing_ok=True)


def catalog(python, models, threads=4):
    return json.loads(run([python, HELPER, "--provider", "catalog",
                           "--models", models, "--threads", str(threads)],
                          threads=threads).stdout)


def synthesize(brief, directory, *, ffmpeg, python, models, provider=None,
               threads=4):
    directory = Path(directory)
    segments = [brief["hook"], *brief["beats"], brief["cta"]]
    rotation.segment_voice(brief)
    provider = provider or os.environ.get("VIDEOFORGE_TTS_PROVIDER", "kokoro")
    if provider not in {"kokoro", "piper"}:
        raise ValueError("Unknown TTS provider")
    model_root = Path(models)
    journal = rotation.journal_path()
    attempt_log = []
    selection = {"event": "voice_selection", "post_id": brief.get("post_id"),
                 "listening_state": "pending_human", "attempts": attempt_log}
    try:
        installed = catalog(python, models, threads)
        model_sha = rotation.digest(model_root / rotation.KOKORO_MODEL)
        entries = lexicon.matching_entries(segments)
        lexicon.require_adapter(entries, provider, installed["kokoro"], model_sha)
        pilot = brief.get("multivoice_pilot", False)
        speaker = int(os.environ.get("VIDEOFORGE_PIPER_SPEAKER", "0"))
        piper = ("piper", f"en_US-libritts-high:{speaker}")
        if provider == "piper":
            if pilot:
                raise ValueError("multivoice_pilot_requires_kokoro")
            candidates = [piper]
            mode = "forced_piper"
        else:
            first, alternate, mode = rotation.select(
                installed["american_english"], rotation.history(journal),
                model_sha256=model_sha, pilot=pilot,
            )
            candidates = [("kokoro", first)]
            if alternate is not None:
                candidates.append(("kokoro", alternate))
            candidates.append(piper)
        selection.update(voice_id=candidates[0][1], selection_reason=mode,
                         catalog_size=installed["total"], voices_bin="voices-v1.0.bin")
        for engine, selected in candidates:
            attempt = {"engine": engine, "voice_id": selected}
            attempt_log.append(attempt)
            try:
                lexicon.require_adapter(entries, engine, installed["kokoro"], model_sha)
                model = rotation.KOKORO_MODEL if engine == "kokoro" else rotation.PIPER_MODEL
                fingerprint = (model_sha if engine == "kokoro"
                               else rotation.digest(model_root / model))
                with tempfile.TemporaryDirectory(prefix="voice-attempt-", dir=directory) as work:
                    voice_directory = Path(work) / "voices"
                    voice_directory.mkdir(mode=0o700)
                    records = []
                    paths = [directory / f"voice-{i}.wav" for i in range(len(segments))]
                    for segment, path, substitutions in zip(segments, paths, entries):
                        attempt["segment"] = len(records)
                        record = tts_segment(
                            segment["text"], selected, voice_directory / path.name,
                            python=python, models=models, provider=engine,
                            speed=segment.get("speed", 1.0), threads=threads,
                            ffmpeg=ffmpeg, entries=substitutions,
                        )
                        record.setdefault("model_sha256", fingerprint)
                        record["file"] = path.name
                        records.append(record)
                    require_one_voice(records, (engine, selected, fingerprint, segments[0].get("speed", 1.0)))
                    seconds = assemble(records, [voice_directory / p.name for p in paths],
                                       Path(work), ffmpeg=ffmpeg, threads=threads)
                    paths.append(directory / "voice.wav")
                    if any(path.exists() or path.is_symlink() for path in paths):
                        raise ValueError("Speech artifact collision")
                    moved = []
                    try:
                        for path in paths:
                            source = Path(work) if path.name == "voice.wav" else voice_directory
                            (source / path.name).replace(path)
                            moved.append(path)
                    except OSError:
                        for path in moved:
                            path.unlink()
                        raise
                attempt.update(status="success")
                selection.update(engine=engine, effective_voice=selected, model=model,
                                 model_sha256=fingerprint, version=installed[engine],
                                 fallbacks=attempt_log[:-1], status="synthesized")
                for record in records:
                    record.update({k: v for k, v in selection.items() if k != "event"})
                return records, seconds
            except (OSError, EOFError, ValueError, RuntimeError, wave.Error,
                    subprocess.SubprocessError) as error:
                attempt.update(status="failed", reason=str(error))
                if str(error) in {"phoneme_adapter_unqualified", "phoneme_adapter_missing",
                                  "brand_pronunciation_unqualified", "voice_mix_detected"}:
                    raise
                if isinstance(error, NarrationDurationError):
                    raise
        raise RuntimeError("Speech synthesis failed: " + json.dumps(attempt_log))
    except Exception as error:
        selection.update(status="failed", reason=str(error))
        raise
    finally:
        rotation.append(journal, selection)


def assemble(records, paths, directory, *, ffmpeg, threads):
    total = sum(r["duration_seconds"] for r in records)
    total += 0.15 * (len(records) - 1) + 0.5
    if total > 24:
        raise NarrationDurationError.too_long(total, 24)
    if total < 20:
        raise NarrationDurationError("Speech duration outside contract: " + json.dumps({
            "total_seconds": total, "segments": records,
        }))
    measured = run(assemble_argv(ffmpeg, paths, None, threads=threads))
    candidates = []
    decoder = json.JSONDecoder()
    for index, character in enumerate(measured.stderr):
        if character != "{":
            continue
        try:
            value, _ = decoder.raw_decode(measured.stderr[index:])
            if isinstance(value, dict):
                candidates.append(value)
        except ValueError:
            pass
    normalization = next(
        (value for value in reversed(candidates) if "input_i" in value), None,
    )
    if normalization is None:
        raise RuntimeError("loudnorm measurements missing")
    output = directory / "voice.wav"
    temporary = directory / "voice-normalized.wav"
    if output.exists() or output.is_symlink() or temporary.exists() or temporary.is_symlink():
        raise ValueError("Normalized speech output collision")
    try:
        run(assemble_argv(
            ffmpeg, paths, temporary, threads=threads, normalization=normalization,
        ))
        seconds = duration(temporary)
        if seconds > 24:
            raise NarrationDurationError.too_long(seconds, 24)
        if seconds < 20:
            raise NarrationDurationError("Measured voice.wav duration outside 20–24 seconds")
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    return seconds
