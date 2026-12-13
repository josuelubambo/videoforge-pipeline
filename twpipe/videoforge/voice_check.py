"""Measure private narration audio and compare a local ASR transcript."""
from array import array
from fractions import Fraction
from itertools import chain
import math
import re
import subprocess
import sys
import wave

from . import storyboard, subs, voice

SILENCE_THRESHOLD_DBFS = -45
BOUNDARY_WINDOW_MS = 5
# Shortest quiet run that counts as a silence for speech-cut detection.
# Owner decision (19/11): 4 ms. On the 58 distinct local narration WAVs, 4 ms
# (and 3 ms) found exactly the same cuts as 5 ms, so no new false positive.
MIN_SILENCE_MS = 4
QUIET_THRESHOLD_DBFS = -60
MIN_FULL_SCALE_FADE_MS = 8


def abrupt_edges(samples, channels, rate, rail, radius, threshold):
    """Find speech above a linear envelope on either side of a quiet run.

    Relative to the quiet floor, the envelope rises from zero at the
    adjacent frame to full scale in 8 ms. Only frames at speech level
    (−45 dBFS) or above can violate it. Inspect every frame in that
    window, using the highest absolute sample across channels.
    """
    quiet_scale = 10 ** (-QUIET_THRESHOLD_DBFS // 20)
    peaks = (list(map(abs, samples)) if channels == 1 else
             [max(map(abs, samples[index:index + channels]))
              for index in range(0, len(samples), channels)])
    fade_milliframes = MIN_FULL_SCALE_FADE_MS * rate
    fade_frames = (fade_milliframes + 999) // 1000
    # Multiply the ceiling and the sample by the same positive denominator.
    envelope_scale = quiet_scale * fade_milliframes
    envelope_start = rail * fade_milliframes
    envelope_step = rail * (quiet_scale - 1) * 1000

    def exceeds_envelope(first, step):
        available = len(peaks) - first if step > 0 else first + 1
        return any(
            (peak := peaks[first + distance * step]) >= threshold
            and peak * envelope_scale > envelope_start + envelope_step * distance
            for distance in range(min(available, fade_frames))
        )

    cuts = []
    quiet_start = 0
    for frame, peak in enumerate(chain(peaks, (rail,))):
        if peak * quiet_scale <= rail:
            continue
        if frame - quiet_start >= radius:
            if quiet_start and exceeds_envelope(quiet_start - 1, -1):
                cuts.append(quiet_start / rate)
            if frame < len(peaks) and exceeds_envelope(frame, 1):
                cuts.append(frame / rate)
        quiet_start = frame + 1
    return cuts


def tokens(text):
    return re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)?", text.lower().replace("’", "'"))


def asr_tokens(text):
    # Whisper writes spoken number ranges as digits (e.g. "1–2 seconds").
    def spoken_range(match):
        numbers = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
        return f"{numbers[int(match[1])]} to {numbers[int(match[2])]}"

    return tokens(re.sub(r"(?<![\w\d])([0-9])\s*[-–—]\s*([0-9])(?![\w\d])",
                         spoken_range, text))


def edits(reference, observed):
    row = list(range(len(observed) + 1))
    for index, expected in enumerate(reference, 1):
        updated = [index]
        for column, actual in enumerate(observed, 1):
            updated.append(min(row[column] + 1, updated[-1] + 1,
                               row[column - 1] + (expected != actual)))
        row = updated
    return row[-1]


def measure(audio, manifest, *, binary, python, models, threads=4):
    with wave.open(str(audio), "rb") as source:
        rate = source.getframerate()
        channels = source.getnchannels()
        width = source.getsampwidth()
        duration = source.getnframes() / rate
        data = source.readframes(source.getnframes())
    rail = 1 << (8 * width - 1)
    if width == 1:
        samples = [sample - rail for sample in data]
    elif width == 3:
        samples = [int.from_bytes(data[index:index + 3], "little", signed=True)
                   for index in range(0, len(data), 3)]
    else:
        samples = array({2: "h", 4: "i"}[width], data)
        if sys.byteorder != "little":
            samples.byteswap()
    clipped = sum(value <= -rail or value >= rail - 1 for value in samples)
    log = voice.run([binary, "-hide_banner", "-nostdin", "-threads", str(threads),
                     "-protocol_whitelist", "file", "-i", audio, "-vn",
                     "-af", f"silencedetect=noise={SILENCE_THRESHOLD_DBFS}dB:d=0.01,ebur128=peak=true",
                     "-f", "null", "-"], threads=threads).stderr
    summary = log.rsplit("Summary:", 1)[-1]
    levels = [re.search(pattern, summary) for pattern in (
        r"I:\s+([\d.-]+|-inf) LUFS", r"Peak:\s+([\d.-]+|-inf) dBFS",
    )]
    lufs, peak = [float(match[1]) if match and match[1] != "-inf" else None for match in levels]
    starts = list(map(float, re.findall(r"silence_start: ([\d.e+-]+)", log)))
    ends = list(map(float, re.findall(r"silence_end: ([\d.e+-]+)", log)))
    silence = [(start, min(end, duration)) for start, end in zip(starts, [*ends, duration])]
    epsilon = max(1 / rate, .0001)
    head = silence[0][1] if silence and silence[0][0] <= epsilon else 0.0
    tail = duration - silence[-1][0] if silence and silence[-1][1] >= duration - epsilon else 0.0
    longest = max((b - a for a, b in silence if a > epsilon and b < duration - epsilon), default=0.0)
    records = manifest["narration"]
    declared = manifest.get("tempo", manifest.get("audio", {}).get("tempo"))
    tempos = [record.get("ffmpeg_tempo") for record in records]
    tempo_ok = (bool(tempos) and all(type(value) in (int, float) and math.isfinite(value)
                 and 1 <= value <= voice.MAX_NARRATION_TEMPO for value in tempos)
                and len(set(tempos)) == 1 and (declared is None or tempos[0] == declared))
    errors = [name for name, success in (
        ("integrated_lufs", lufs is not None and -15 <= lufs <= -13),
        ("true_peak", peak is not None and peak <= -1),
        ("clipping", clipped == 0),
        ("tempo", tempo_ok),
        ("duration", 0 < duration <= 24),
        ("head_silence", head <= .3),
        ("internal_silence", longest <= .6),
    ) if not success]
    words = None
    asr_model = None
    asr_error = None
    if models is not None:
        try:
            words = subs.transcribe(audio, python=python, models=models, threads=threads)
            asr_model = words.asr_model
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            asr_error = type(error).__name__
    reference = asr_tokens(" ".join(record["text"] for record in records))
    transcript = " ".join(word["word"] for word in words) if words is not None else None
    observed = asr_tokens(transcript) if transcript is not None else None
    distance = edits(reference, observed) if observed is not None else None
    wer = distance / len(reference) if distance is not None and reference else None
    spoken = f" {' '.join(observed)} " if observed is not None else None
    product = " acme precision " in spoken if spoken is not None else None
    disclosure = f" {' '.join(tokens(storyboard.DISCLOSURE))} " in spoken if spoken is not None else None
    if words is not None:
        errors.extend(name for name, success in (
            ("wer", wer is not None and wer <= .05), ("product_name", product),
            ("disclosure", disclosure),
        ) if not success)

    # The fourth power of the −45 dBFS amplitude ratio is 10⁻⁹.
    # Find the smallest integer magnitude at or above the speech threshold.
    speech_scale = 10 ** (-SILENCE_THRESHOLD_DBFS // 5)
    rail_fourth = rail ** 4
    threshold = math.isqrt(math.isqrt(rail_fourth // speech_scale))
    threshold += threshold ** 4 * speech_scale < rail_fourth
    radius = max(1, round(Fraction(BOUNDARY_WINDOW_MS * rate, 1000)))

    def active(start, stop):
        return any(abs(value) >= threshold
                   for value in samples[max(0, start)*channels:max(0, stop)*channels])

    boundaries = []
    asr_boundary_crossings = []
    silence_radius = max(1, round(Fraction(MIN_SILENCE_MS * rate, 1000)))
    speech_cut_points = abrupt_edges(samples, channels, rate, rail, silence_radius, threshold)
    for previous, following in zip(records, records[1:]):
        midpoint = (previous["end"] + following["start"]) / 2
        for boundary in sorted({previous["end"], midpoint, following["start"]}):
            frame = round(boundary * rate)
            # ASR timestamps can overlap a pause. Require PCM activity at
            # −45 dBFS or above in both adjacent 5 ms windows.
            active_on_both_sides = active(frame - radius, frame) and active(frame, frame + radius)
            crossing = any(word["start"] < boundary < word["end"] for word in (words or []))
            if crossing:
                asr_boundary_crossings.append(boundary)
            if active_on_both_sides:
                speech_cut_points.append(boundary)
            if boundary == midpoint and active_on_both_sides:
                boundaries.append(midpoint)
    edge = active(0, radius) or active(len(samples) // channels - radius, len(samples) // channels)
    invalid_bounds = any(not 0 <= record["start"] < record["end"] <= duration + epsilon
                         for record in records)
    if boundaries or edge or invalid_bounds:
        errors.append("possible_cut")
    if speech_cut_points:
        errors.append("speech_cut_at_boundary")
    speech_cut_points = sorted(set(speech_cut_points))
    segments = []
    for record in records:
        start, end = record["start"], record["end"]
        count = len(tokens(record["text"]))
        segments.append(dict(id=record["segment_id"], words=count, start=start, end=end,
                             wpm=60 * count / (end - start) if end > start else None))
    return dict(status=("FAIL" if speech_cut_points or (words is not None and errors)
                        else "UNKNOWN" if words is None else "PASS"),
                listening="pending_human", failures=errors, duration=duration, words=len(reference),
                wpm=60 * len(reference) / duration if duration else None, segments=segments,
                integrated_lufs=lufs, true_peak_dbtp=peak, clipped_samples=clipped,
                silence_threshold_dbfs=SILENCE_THRESHOLD_DBFS, silence_start_s=head, silence_end_s=tail,
                max_internal_silence_s=longest, all_silences=silence, possible_cut_points=boundaries,
                active_audio_at_file_edge=edge, asr_boundary_crossings=asr_boundary_crossings,
                boundary_window_seconds=BOUNDARY_WINDOW_MS / 1000, min_silence_seconds=MIN_SILENCE_MS / 1000,
                quiet_threshold_dbfs=QUIET_THRESHOLD_DBFS,
                min_full_scale_fade_seconds=MIN_FULL_SCALE_FADE_MS / 1000,
                speech_cut_points=speech_cut_points,
                tempo=declared, segment_tempos=tempos,
                asr_status="UNKNOWN" if words is None else "MEASURED", asr_error=asr_error,
                asr_model=asr_model, transcript=transcript, asr_words=words,
                wer=wer, edit_distance=distance, alpha_grillers_exact=product,
                disclosure_exact_words=disclosure)


def markdown(result):
    def value(name):
        metric = result[name]
        return f"{metric:.3f}" if metric is not None else "UNKNOWN"

    return (f"| {result['status']} | {value('duration')} s | {value('integrated_lufs')} LUFS | "
            f"{value('true_peak_dbtp')} dBTP | {result['clipped_samples']} | "
            f"{value('wer')} | pending_human |")
