"""Isolated storyboard rendering. Outputs remain private technical artifacts."""
from collections import Counter
from contextlib import contextmanager
from array import array
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import sys
import wave

from . import commercial, lexicon, media, medialib, provenance, qa, readiness, render_journal, storyboard, subs, visual, voice
from .voice import MAX_NARRATION_TEMPO

ROOT = Path(__file__).resolve().parents[2]
EXPERIMENTS = ROOT / "essais"
FPS = visual.FPS
AUDIO_RATE = 48000
FRAME_SAMPLES = AUDIO_RATE // FPS
TRIM_DBFS = -50
TRIM_MARGIN_SECONDS = .025


def private_cache(manifest):
    qa_result = manifest.get("qa")
    return (manifest.get("purpose") != "voice_trial"
            and manifest.get("published") is False
            and isinstance(qa_result, dict) and qa_result.get("ok") is True)


def cached_commercial_status_matches(manifest, purpose, montage_sources, document):
    expected = "BLOCKED" if purpose == "technical_demo" else "prototype_technique"
    montage = manifest.get("montage")
    if montage_sources is None:
        return montage is None and manifest.get("commercial_status") == expected
    if not isinstance(montage, dict):
        return False
    fields = ("shot_id", "media_sha256", "kind", "depicts", "asin")
    expected_shots = [(scene["scene_id"], *(shot[field] for field in fields))
                      for scene in document["scenes"] for shot in scene["shots"]]
    shots = montage.get("shots")
    if not isinstance(shots, list) or not all(isinstance(shot, dict) for shot in shots):
        return False
    if [(shot.get("scene_id"), *(shot.get(field) for field in fields))
        for shot in shots] != expected_shots:
        return False
    _, entries, _, asin = montage_sources
    verdict = commercial.commercial_status(manifest, entries, asin)
    if purpose == "technical_demo":
        verdict.update(status="BLOCKED", code="technical_demo", reasons=["technical_demo"])
    return (montage.get("commercial") == verdict
            and manifest.get("commercial_status") == verdict["status"])


def local_input(path):
    path = Path(path).absolute()
    if not path.is_relative_to(ROOT) or path == ROOT or {".git", ".."}.intersection(path.parts) or any(
        node.is_symlink() for node in [path, *path.parents]
    ):
        raise ValueError("storyboard_input_outside_workspace")
    return path


def json_digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def resolve_media(document, context, root, work, platform):
    snapshots = {}
    audit = []
    for scene in document["scenes"]:
        item = scene["media"]
        if item is None:
            continue
        refusal, entry = media.admission(item, context, document["product"])
        if refusal:
            raise ValueError(refusal)
        scene_id = scene["scene_id"]
        if entry is None:
            audit.append(dict(scene_id=scene_id, depiction="ambience", generated_local=True,
                              label="Illustration", provenance=item["provenance"]))
            continue
        media.current_rights(entry, root, platform=platform, product=document["product"],
                             depiction=item["depiction"])
        suffix = Path(item["path"]).suffix.lower()
        snapshot = work / f"input-{scene_id}{suffix}"
        sha = media.snapshot(root, item["path"], item["sha256"], context["registry"], snapshot)
        snapshots[scene_id] = snapshot
        audit.append(dict(scene_id=scene_id, path=item["path"], sha256=sha,
                          depiction=item["depiction"], kind=item["kind"], provenance=item["provenance"],
                          rights=entry))
    return snapshots, audit


def inspect_media(binary, threads, snapshots, audit):
    formats = {"image/png": "png", "image/jpeg": "jpeg", "image/webp": "webp",
               "video/mp4": "mp4", "video/webm": "webm"}
    patterns = {
        "png": r"Video: png\b", "jpeg": r"Video: mjpeg\b", "jpg": r"Video: mjpeg\b",
        "webp": r"Video: webp\b", "mp4": r"Input #0, mov,mp4,",
        "webm": r"Input #0, matroska,webm",
    }
    for record in audit:
        if record.get("generated_local"):
            continue
        path = snapshots[record["scene_id"]]
        expected = record["rights"].get("decoded_type")
        expected = formats.get(expected, expected)
        pattern = patterns.get(expected)
        if pattern is None or ((expected in {"mp4", "webm"}) != (record["kind"] == "clip")):
            raise ValueError("media_type_unverified")
        report = voice.run(visual.ffmpeg_args(binary, threads) + visual.media_input(path, threads) + [
            "-map", "0:v:0", "-frames:v", "1", "-xerror", "-threads", str(threads), "-f", "null", "-"
        ], threads=threads).stderr
        if not re.search(pattern, report):
            raise ValueError("media_type_mismatch")


def ffmpeg_audio(binary, threads, destination, inputs, graph):
    return voice.run(visual.ffmpeg_args(binary, threads) + inputs + [
        "-filter_complex", graph, "-map", "[audio]", "-ar", "48000",
        "-ac", "1", "-c:a", "pcm_s16le", "-threads", str(threads), str(destination)
    ], threads=threads)


def too_long(required, available):
    return voice.NarrationDurationError(f"narration_too_long: required={required:.3f}s available={available:.3f}s")


def check_tempo(tempo):
    if not 1 <= tempo <= MAX_NARRATION_TEMPO:
        raise ValueError("narration_tempo_out_of_range")


def fit_windows(scenes, planned, records, gaps=None, *, tempo=1.0):
    """Fit scene windows to a single narration tempo, keeping the target frame count."""
    check_tempo(tempo)
    gaps = [.08] * (len(records) - 1) + [0] if gaps is None else gaps
    wanted = [end - start for start, end in planned]
    maximum = [math.floor(s["duration"]["max"] * FPS + 1e-8) for s in scenes]
    minimum = [math.ceil(s["duration"]["min"] * FPS - 1e-8) for s in scenes]
    speech = [record["duration_seconds"] / tempo + gap for record, gap in zip(records, gaps)]
    counts = [max(low, math.ceil(FPS * seconds - 1e-8))
              for low, seconds in zip(minimum, [speech[0], *speech[2:]])]
    missing = max(0, math.ceil(FPS * sum(speech[:3]) - 1e-8) - sum(counts[:2]))
    for index in (1, 0):
        added = min(missing, max(0, maximum[index] - counts[index]))
        counts[index] += added
        missing -= added
    for count, limit in zip(counts, maximum):
        if count > limit:
            raise too_long(count / FPS, limit / FPS)
    if missing or sum(counts) > sum(wanted):
        raise too_long((sum(counts) + missing) / FPS, sum(wanted) / FPS)
    while sum(counts) < sum(wanted):
        _, reverse_index = max((target - count, -index)
                               for index, (target, count, limit) in enumerate(zip(wanted, counts, maximum))
                               if count < limit)
        counts[-reverse_index] += 1
    timeline = []
    start = 0
    for count in counts:
        timeline.append((start, start + count))
        start += count
    return timeline


def narration_plan(scenes, timeline, records, gaps, trial, *, first_step=0):
    available = timeline[-1][1] / FPS
    for step in range(first_step, round((MAX_NARRATION_TEMPO - 1) * 200) + 1):
        tempo = 1 + step / 200
        if trial:
            seconds = sum(record["duration_seconds"] for record in records) / tempo + sum(gaps)
            if seconds <= available:
                return tempo, timeline
            error = too_long(seconds, available)
        else:
            try:
                return tempo, fit_windows(scenes, timeline, records, gaps, tempo=tempo)
            except voice.NarrationDurationError as refusal:
                error = refusal
    raise error


def trim_edges(path, destination):
    with wave.open(str(path), "rb") as source:
        params = source.getparams()
        if params.sampwidth != 2 or params.nchannels != 1:
            raise ValueError("narration_trim_format")
        data = source.readframes(params.nframes)
    samples = array("h", data)
    if sys.byteorder != "little":
        samples.byteswap()
    threshold = 32768 * 10 ** (TRIM_DBFS / 20)
    margin = round(params.framerate * TRIM_MARGIN_SECONDS)
    first = next((i for i, value in enumerate(samples) if abs(value) >= threshold), None)
    if first is None:
        raise ValueError("narration_trim_no_speech")
    last = next(i for i, value in enumerate(reversed(samples)) if abs(value) >= threshold)
    start = max(0, first - margin)
    stop = min(len(samples), len(samples) - last + margin)
    with wave.open(str(destination), "wb") as output:
        output.setparams(params)
        output.writeframes(data[2 * start:2 * stop])
    return start / params.framerate, (len(samples) - stop) / params.framerate


def measured_word_gaps(audio, words):
    """Refine adjacent ASR timestamps only where the normalized PCM is quiet."""
    with wave.open(str(audio), "rb") as source:
        rate = source.getframerate()
        samples = array("h", source.readframes(source.getnframes()))
    if sys.byteorder != "little":
        samples.byteswap()
    threshold = 32768 * 10 ** (-52 / 20)
    minimum = math.ceil(rate * (1 / FPS + .010))
    quiet = []
    first = None
    for index, sample in enumerate(samples):
        if abs(sample) < threshold:
            if first is None:
                first = index
        elif first is not None:
            if index - first >= minimum:
                quiet.append((first / rate + .005, index / rate - .005))
            first = None
    words = [item.copy() for item in words]
    adjustments = []
    for before, after in zip(words, words[1:]):
        if after["start"] - before["end"] >= 1 / FPS:
            continue
        midpoint = (before["end"] + after["start"]) / 2
        candidates = [(abs(midpoint - (start + end) / 2), start, end)
                      for start, end in quiet
                      if max(start - midpoint, midpoint - end, 0) <= .25
                      and before["start"] + .035 < start < end < after["end"] - .035]
        if not candidates:
            continue
        _, start, end = min(candidates)
        adjustments.append(dict(before=before["word"], after=after["word"], start=start, end=end))
        before["end"], after["start"] = start, end
    return words, adjustments


def assembly(binary, threads, directory, paths, records, timeline, gaps, tempo, trial):
    # Measure the actual FFmpeg sample counts. atempo can differ from the predicted length.
    check_tempo(tempo)
    prepared = []
    for index, path in enumerate(paths):
        output = directory / f"prepared-{index}.wav"
        graph = "[0:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=mono"
        if tempo != 1:
            graph += f",atempo={tempo:.8f}"
        ffmpeg_audio(binary, threads, output, visual.media_input(path, threads), graph + "[audio]")
        prepared.append(output)
    starts, lengths = [], []
    cursor = 0
    for index, path in enumerate(prepared):
        with wave.open(str(path), "rb") as sample:
            lengths.append(sample.getnframes())
        if not trial and index >= 2:
            scene_start = timeline[index - 1][0] * FRAME_SAMPLES
            if index > 2 and cursor > scene_start:
                raise too_long(cursor / AUDIO_RATE, scene_start / AUDIO_RATE)
            cursor = max(cursor, scene_start)
        starts.append(cursor)
        cursor += lengths[-1] + round(gaps[index] * AUDIO_RATE)
    end = timeline[-1][1] * FRAME_SAMPLES
    if cursor > end:
        raise too_long(cursor / AUDIO_RATE, end / AUDIO_RATE)
    if trial:
        end = cursor
    filters = []
    for index, (record, start, stop, length) in enumerate(
        zip(records, starts, [*starts[1:], end], lengths)
    ):
        padding = stop - start - length
        filters.append(f"[{index}:a]apad=pad_len={padding}[a{index}]")
        record.update(start=start / AUDIO_RATE, end=(start + length) / AUDIO_RATE, ffmpeg_tempo=tempo)
    refs = "".join(f"[a{i}]" for i in range(len(paths)))
    filters.append(f"{refs}concat=n={len(paths)}:v=0:a=1[audio]")
    assembled = directory / "assembled.wav"
    inputs = [arg for path in prepared for arg in visual.media_input(path, threads)]
    ffmpeg_audio(binary, threads, assembled, inputs, ";".join(filters))
    return assembled


def disclosure_start(observed, records, text, latest_start):
    """Verify the disclosure against ASR wording and measured timestamps."""
    previous, disclosure, following = records[:3]
    before, expected, after = [subs.tokens(line.casefold()) for line in text[:3]]
    window = [
        (token, word["start"])
        for word in observed
        if disclosure["start"] - .12 <= word["start"] < disclosure["end"]
        for token in subs.tokens(word["word"].casefold())
    ]
    tokens = [token for token, _ in window]
    # VeloPack leads the following segment's calculated start by 245 ms.
    # Allow up to 300 ms, only for a scripted suffix or prefix at the edge.
    tolerance = .30
    for first in range(len(tokens) - len(expected) + 1):
        stop = first + len(expected)
        if tokens[first:stop] != expected or window[first][1] > latest_start:
            continue
        if tokens[:first] != before[len(before) - first:] or tokens[stop:] != after[:len(tokens) - stop]:
            continue
        if any(abs(start - previous["end"]) > tolerance for _, start in window[:first]):
            continue
        if any(abs(start - following["start"]) > tolerance for _, start in window[stop:]):
            continue
        return window[first][1]
    raise ValueError("disclosure_audible_start_unverified")


def pronunciation_sources(purpose):
    configured = os.environ.get("VIDEOFORGE_BRAND_LEXICON")
    proof = os.environ.get("VIDEOFORGE_PHONEME_PROOF")
    if purpose == "commercial" and not configured:
        return ROOT / "tests/fixtures/lexicon/lexique-marques.json", proof or ROOT / "voix/preuve-kokoro-is-phonemes.json"
    return configured, proof


def narration(document, timeline, directory, *, binary, python, models, threads, owner=None, trial=None):
    scenes = document["scenes"]
    spoken = [scenes[0], document["disclosure"], *scenes[1:]]
    text = [
        scenes[0]["approved_text"], document["disclosure"]["text"],
        *(scene["approved_text"] for scene in scenes[1:]),
    ]
    spoken_text = [trial["spoken"].get(item["narration"]["segment_id"], value) if trial else value
                   for item, value in zip(spoken, text)]
    punctuation = str.maketrans("", "", ",.:")
    if any(a.translate(punctuation) != b.translate(punctuation) for a, b in zip(text, spoken_text)):
        raise ValueError("narration_spoken_words_changed")
    gaps = [trial["pauses"].get(item["narration"]["segment_id"], .08) if trial else .08
            for item in spoken[:-1]] + [0]
    declared = document["voice"]
    installed = voice.catalog(python, models, threads)
    engine = declared["engine"]
    model_names = {"kokoro": voice.rotation.KOKORO_MODEL, "piper": voice.rotation.PIPER_MODEL}
    if declared["model"] != model_names[engine] or installed[engine] != declared["version"]:
        raise ValueError("voice_model_mismatch")
    segments = [{"text": value} for value in spoken_text]
    proof = trial["proof"] if trial else None
    if trial is None:
        configured, proof = pronunciation_sources(document.get("purpose", "commercial"))
        pronunciation = lexicon.matching_entries(segments, configured)
    elif trial["lexicon"] is None:
        pronunciation = [[] for _ in segments]
    else:
        pronunciation = [
            [entry for entry in group if entry.get("status") == "pending_human"]
            for group in lexicon.matching_entries(segments, trial["lexicon"])
        ]
    piper = ("piper", f"en_US-libritts-high:{int(os.environ.get('VIDEOFORGE_PIPER_SPEAKER', '0'))}")
    if owner is not None:
        candidates = [(engine, declared["voice_id"])]
        mode = "owner_preference"
    elif engine == "kokoro":
        first, alternate, mode = voice.rotation.select(
            installed["american_english"], voice.rotation.history(voice.rotation.journal_path()),
            model_sha256=provenance.digest(Path(models) / model_names["kokoro"]),
        )
        candidates = [("kokoro", first)]
        if alternate is not None:
            candidates.append(("kokoro", alternate))
        candidates.append(piper)
    else:
        candidates = [(engine, declared["voice_id"])]
        mode = "forced_piper"
    # Validated before any attempt: an unjustified speed must stop the render,
    # not fall through to the next voice.
    speed, speed_reason = ((owner["params"]["speed"], "owner_selection") if owner
                           else voice.rotation_speed(declared))
    attempts = []
    for engine, voice_id in candidates:
        model = model_names[engine]
        model_sha = provenance.digest(Path(models) / model)
        lexicon.require_adapter(pronunciation, engine, installed["kokoro"], model_sha,
                                trial=trial is not None, proof_path=proof)
        attempt_dir = directory / f"speech-attempt-{len(attempts)}"
        attempt_dir.mkdir()
        records, paths = [], []
        attempt = dict(engine=engine, voice_id=voice_id)
        attempts.append(attempt)
        try:
            for item, approved, value, entries in zip(spoken, text, spoken_text, pronunciation):
                segment_id = item["narration"]["segment_id"]
                sample = attempt_dir / f"{segment_id}.wav"
                record = voice.tts_segment(value, voice_id, sample, python=python, models=models,
                                           provider=engine, speed=speed, threads=threads,
                                           ffmpeg=binary, entries=entries)
                record.setdefault("model_sha256", model_sha)
                record.update(speed_reason=speed_reason)
                record.update(segment_id=segment_id, text=approved, approved_text=approved,
                              spoken_text=value, natural_duration_seconds=record["duration_seconds"],
                              lexicon=[{field: entry.get(field) for field in ("spelling", "phonemes", "status")}
                                       for entry in entries])
                if trial and trial["trim"]:
                    trimmed = sample.with_suffix(".trimmed.wav")
                    head, tail = trim_edges(sample, trimmed)
                    record.update(trim_head_seconds=head, trim_tail_seconds=tail,
                                  duration_seconds=voice.duration(trimmed))
                    sample = trimmed
                records.append(record)
                paths.append(sample)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            shutil.rmtree(attempt_dir)
            attempt.update(status="failed", reason=str(error))
            if str(error) in {"phoneme_adapter_missing", "phoneme_adapter_unqualified",
                              "brand_pronunciation_unqualified"} or len(attempts) == len(candidates):
                raise
        else:
            attempt["status"] = "success"
            break
    voice.require_one_voice(records, (engine, voice_id, model_sha, speed))
    first_step = 0
    while True:
        tempo, fitted = narration_plan(scenes, timeline, records, gaps, trial is not None,
                                       first_step=first_step)
        steps_used = round((tempo - 1) * 200)
        assembly_dir = directory / f"assembly-{steps_used}"
        assembly_dir.mkdir()
        try:
            assembled = assembly(binary, threads, assembly_dir, paths, records, fitted, gaps,
                                 tempo, trial is not None)
        except voice.NarrationDurationError:
            if tempo == MAX_NARRATION_TEMPO:
                raise
            # A possible sample-count overrun can require the next global tempo.
            first_step = steps_used + 1
        else:
            timeline = fitted
            break
    # Refine loudness against the peak-limited PCM from the first pass.
    # Measuring the original alone can leave a large loudness deficit after limiting.
    norm = "loudnorm=I=-14:TP=-2.0:LRA=11"
    first_pass = directory / "loudnorm-pass-1.wav"
    measure = ffmpeg_audio(binary, threads, first_pass, visual.media_input(assembled, threads),
                           f"[0:a]{norm}:print_format=json,aresample=48000[audio]").stderr
    values = json.loads(measure[measure.rfind("{"):measure.rfind("}")+1])
    for target, source in (("I", "i"), ("TP", "tp"), ("LRA", "lra"), ("thresh", "thresh")):
        value = float(values[f"output_{source}"])
        if not math.isfinite(value):
            raise ValueError("narration_loudness_unavailable")
        norm += f":measured_{target}={value}"
    offset = float(values["target_offset"])
    if not math.isfinite(offset):
        raise ValueError("narration_loudness_unavailable")
    norm += f":offset={offset}:linear=true"
    audio = directory / "narration.wav"
    ffmpeg_audio(binary, threads, audio, visual.media_input(first_pass, threads),
                 f"[0:a]{norm},aresample=48000[audio]")
    report = dict(
        tempo=tempo, tempo_reason="fit_narration_windows" if tempo > 1 else "natural",
        pauses=[dict(after=record["segment_id"], seconds=gap)
                for record, gap in zip(records[:-1], gaps[:-1])],
        voice=dict(declared, engine=engine, voice_id=voice_id, model=model, speed=speed,
                   version=installed[engine], model_sha256=model_sha, effective_voice=voice_id,
                   status="synthesized", selection_reason=mode, attempts=attempts,
                   qualification_status=mode if engine == "kokoro" else "technical_unvalidated",
                   listening_state="pending_human"),
    )
    if trial is not None:
        report["trim"] = (dict(threshold_dbfs=TRIM_DBFS, margin_seconds=TRIM_MARGIN_SECONDS)
                          if trial["trim"] else None)
        return audio, records, [], timeline, report
    script = " ".join(text)
    required = []
    names = []
    cursor = 0
    for item, line in zip(spoken, text):
        line_tokens = subs.tokens(line)
        for claim in item.get("claims", []):
            name = claim["text"]
            # A cited, verbatim opening label identifies the product on a card.
            label = subs.tokens(name)
            if (label and name.casefold() in claim["source_quote"].casefold()
                    and [word.casefold() for word in line_tokens[:len(label)]]
                    == [word.casefold() for word in label]):
                names.append(name)
                required.extend(range(cursor, cursor+len(label)))
        if item.get("role") == "product":
            required.extend(range(cursor, cursor+len(line_tokens)))
        cursor += len(line_tokens)
    measured = subs.transcribe(audio, python=python, models=models, threads=threads)
    try:
        words, coverage = subs.align(script, measured, mode="reread", minimum=.90,
                                     required_product_indices=sorted(set(required)))
    except ValueError as error:
        if not names or not str(error).startswith("product_name_unaligned:"):
            raise
        measured = subs.transcribe(audio, python=python, models=models, threads=threads,
                                   hotwords=", ".join(dict.fromkeys(names)))
        words, coverage = subs.align(script, measured, mode="reread", minimum=.90,
                                     required_product_indices=sorted(set(required)))
        asr_hotwords = True
    else:
        asr_hotwords = False
    if coverage < .90:
        raise ValueError(f"subtitle_alignment_coverage:{coverage:.3f}")
    first_disclosure = disclosure_start(
        measured, records, text, document["disclosure"]["spoken_start_max"],
    )
    if owner is not None:
        words, adjustments = measured_word_gaps(audio, words)
        report["word_gap_refinements"] = adjustments
    return audio, records, words, timeline, dict(
        coverage=coverage, asr_model=measured.asr_model,
        unaligned_words=list((Counter(subs.tokens(" ".join(text))) - Counter(
            subs.tokens(" ".join(item["word"] for item in words))
        )).elements()),
        disclosure_first_word_seconds=first_disclosure,
        **report,
        product_names_aligned=list(dict.fromkeys(names)), asr_hotwords=asr_hotwords,
    )


def subtitles(words, spec, scene_start, scene_end, speech_start, speech_end):
    if spec["style"] == "none":
        return
    visible_start = max(scene_start, speech_start - .08)
    visible_end = min(scene_end, speech_end + .08)
    for word in words:
        if not visible_start <= word["start"] < visible_end:
            continue
        label = word["word"]
        if len(label) > spec["max_chars"]:
            raise ValueError("text_overflow:subtitle")
        start = max(0, word["start"] - scene_start)
        end = min(visible_end, word["end"]) - scene_start
        # Very short recognized words can fall between frames.
        frame_start, frame_end = math.ceil(start*FPS - 1e-8), math.ceil(end*FPS - 1e-8)
        if frame_start < frame_end:
            yield label, f"gte(n,{frame_start})*lt(n,{frame_end})"


@contextmanager
def output_lock(directory):
    directory.mkdir(parents=True, exist_ok=True)
    fd = os.open(directory / ".storyboard.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def render(brief, directory, context, *, execute, binary, python, models, threads,
           font, quality, platform, runtime=None, post_id=None):
    directory = Path(directory).absolute()
    if not directory.is_relative_to(EXPERIMENTS) or directory == EXPERIMENTS or ".." in directory.parts or any(
        p.is_symlink() for p in [directory, *directory.parents]
    ):
        raise ValueError("storyboard_output_outside_essais")
    if quality not in visual.CANVAS:
        raise ValueError("storyboard_quality")
    stored = dict(context)
    stored["registry"] = [*media.load_registry(), *context.get("registry", [])]
    stored["fixture_compatibility"] = False
    brief = local_input(brief)
    document = storyboard.load_storyboard(brief)
    use_montage = os.environ.get("VIDEOFORGE_MONTAGE_ENABLED") == "1" and any(
        scene.get("shots") for scene in document.get("scenes", []) if isinstance(scene, dict)
    )
    validation_document = document
    if use_montage:
        validation_document = {**document, "voice": {k: v for k, v in document["voice"].items()
                              if k not in {"selection", "params"}},
                              "scenes": [{k: v for k, v in scene.items() if k != "shots"}
                                         for scene in document["scenes"]]}
    purpose = document.get("purpose", "commercial")
    gate = None
    if execute:
        library = medialib.MediaLibrary()
        gate = readiness.product_media_ready(
            library, document["product"]["asin"], document, platform=platform,
        )
        if not gate["ready"] and (purpose != "technical_demo" or
                                 {"planned_media_not_ready", "planned_weights_invalid", "platform_not_covered"}
                                 .intersection(gate["reasons"])):
            raise ValueError(f'{gate["status"]}: ' + ", ".join(gate["reasons"]))
    validation = storyboard.validate_storyboard(validation_document, stored)
    if validation["decision"] == "refuse":
        raise ValueError(validation["codes"][0])
    owner = None
    if use_montage:
        from . import montage_render
        owner = montage_render.select_voice(document)
    # Explicit metadata for a standalone handoff. The native swarm command does not pass it.
    handoff = {}
    if post_id is not None:
        from ..swarm.bus import identifier
        handoff = dict(post_id=identifier(post_id), video_file="video.mp4")
    size = visual.CANVAS[quality]
    safe = visual.safe_area(platform, size, context.get("platform_safe_zones", {}).get(platform))
    timeline = visual.frame_plan(document["scenes"])
    options = dict(quality=quality, platform=platform, size=size, safe_area=safe)
    if not execute:
        return dict(dry_run=True, validation=validation, published=False, **options)
    if not os.environ.get("VIDEOFORGE_LIMITED_RUN"):
        raise ValueError("storyboard_requires_vf_limits")
    if runtime is not None:
        binary, python, models = runtime()
    montage_sources = (montage_render.inputs(document, platform, binary, threads)
                       if use_montage else None)
    if montage_sources is not None and any(
        shot["depicts"] == "exact_product" and shot["media_sha256"] not in gate["media"]
        for shot in montage_sources[0].values()
    ):
        raise ValueError(f"{readiness.NOT_READY}: planned_media_not_ready")
    montage_identity = (dict(montage=montage_sources[2], owner=owner, layout=montage_render.layout_identity()) if use_montage else {})
    pronunciation_inputs = [
        provenance.digest(path) if path and Path(path).is_file() else None
        for path in pronunciation_sources(purpose)
    ]
    identity = json_digest(dict(pronunciation_inputs=pronunciation_inputs, document=document, source_context=stored, options=options,
                                media_root=str(Path(brief).absolute().parent),
                                font_sha256={role: provenance.digest(font or visual.LATO / f"Lato-{weight}.ttf")
                                             for role, weight in visual.DISPLAY_FONTS.items()},
                                icon_sha256=provenance.digest(visual.ICONS) if visual.ICONS.is_file() else None,
                                pipeline=7, product_media_ready=gate, handoff=handoff, **montage_identity))
    with output_lock(directory), tempfile.TemporaryDirectory(prefix=".storyboard-", dir=directory) as tmp:
        work = Path(tmp)
        snapshots, audit = {}, []
        if not use_montage:
            snapshots, audit = resolve_media(document, stored, Path(brief).absolute().parent, work, platform)
        result_path = directory / "storyboard"
        manifest_path = result_path / "manifest.json"
        if result_path.exists() or result_path.is_symlink():
            if result_path.is_symlink() or manifest_path.is_symlink() or not manifest_path.is_file():
                raise ValueError("storyboard_cache_integrity")
            video = result_path / "video.mp4"
            audio = result_path / "narration.wav"
            try:
                raw = manifest_path.read_bytes()
                manifest = json.loads(raw)
                if not isinstance(manifest, dict) or video.is_symlink() or not video.is_file():
                    raise ValueError(render_journal.MISMATCH)
                render_journal.verify(video.read_bytes(), raw, manifest, binary=binary, threads=threads)
            except (OSError, ValueError, TypeError):
                raise ValueError(render_journal.MISMATCH) from None
            if (not private_cache(manifest) or manifest.get("input_sha256") != identity
                    or manifest.get("purpose") != purpose or manifest.get("product_media_ready") != gate
                    or not cached_commercial_status_matches(manifest, purpose, montage_sources, document)
                    or audio.is_symlink() or not audio.is_file()
                    or provenance.digest(audio) != manifest.get("narration_sha256")):
                raise ValueError("storyboard_cache_integrity")
            return dict(dry_run=False, cached=True, manifest=manifest)
        artifacts = work / "artifacts"
        artifacts.mkdir()
        audio, records, words, timeline, audio_report = narration(
            document, timeline, work, binary=binary, python=python, models=models, threads=threads,
            **({"owner": owner} if use_montage else {}))
        if not use_montage:
            inspect_media(binary, threads, snapshots, audit)
        by_segment = {r["segment_id"]: r for r in records}
        layout, scene_reports, scene_files, frame_checks = [], [], [], []
        reusable = {}

        def layer(label, role, max_lines=None):
            key = (label, role, max_lines)
            if key not in reusable:
                path = work / f"text-{len(reusable)}.txt"
                role_font = font or visual.LATO / f"Lato-{visual.DISPLAY_FONTS[role]}.ttf"
                reusable[key] = visual.ink_fit(binary, threads, role_font, path, label, role, safe,
                                               scale=size[0]/1080, max_lines=max_lines)
            return reusable[key]

        disclosure = layer(storyboard.DISCLOSURE, "disclosure")
        disclosure_end = math.ceil(records[1]["end"]*FPS)
        video = artifacts / "video.mp4"
        if use_montage:
            shots, layers, overlap, stage = montage_render.encode(
                document, timeline, words, records, montage_sources, audio, video,
                work, size, safe, platform, binary, threads, font)
            layout, frame_checks = layers
            first_shot = {shot["scene_id"]: shot for shot in reversed(shots)}
            scene_starts = [round(first_shot[scene["scene_id"]]["start"]*FPS)
                            for scene in document["scenes"]]
            scene_reports = [
                dict(scene_id=scene["scene_id"], role=scene["role"], start_frame=start, end_frame=end)
                for scene, start, end in zip(document["scenes"], scene_starts,
                                             [*scene_starts[1:], timeline[-1][1]])
            ]
            audit = [
                dict(scene_id=shot["scene_id"], shot_id=shot["shot_id"], sha256=shot["media_sha256"],
                     depiction="product" if shot["depicts"] == "exact_product" else "ambience",
                     provenance=shot["provenance"])
                for shot in shots if shot.get("provenance")
            ]
        else:
            feature_ordinal = 0
            for index, (scene, (start, end)) in enumerate(zip(document["scenes"], timeline)):
                role = scene["role"]
                feature_ordinal += role == "feature"
                scene_id = scene["scene_id"]
                clip = work / f"scene-{index}.mp4"
                scene_files.append(clip)
                overlays = [(layer(scene["approved_text"], role), None)]
                if start < disclosure_end or role == "cta":
                    overlays.append((disclosure, None if role == "cta" else f"lt(n,{disclosure_end-start})"))
                if scene["media"] and scene["media"]["depiction"] == "ambience":
                    label = ("Illustration" if scene["media"]["kind"] == "illustration"
                             or scene["media"]["provenance"]["source_type"] == "generated_local"
                             else "Ambience")
                    overlays.append((layer(label, "illustration"), None))
                speech = by_segment[scene["narration"]["segment_id"]]
                overlays.extend(
                    (layer(label, "subtitle", scene["subtitles"]["max_lines"]), timing)
                    for label, timing in subtitles(words, scene["subtitles"], start/FPS, end/FPS,
                                                   speech["start"], speech["end"])
                )
                frame_checks.append((start + (end-start)//2, overlays[0][0]))
                if index == 0 or role == "cta":
                    frame_checks.append((start, disclosure))
                if start < disclosure_end <= end:
                    frame_checks.append((disclosure_end-1, disclosure))
                if role == "cta":
                    frame_checks.append((end-1, disclosure))
                frame_checks.extend((start + (end-start)//2, ink) for ink, _ in overlays
                                    if ink.role == "illustration")
                layout.extend(dict(ink.metrics(), scene_id=scene_id, enabled=enabled,
                                   safe_margin=[ink.box[0]-safe[0], ink.box[1]-safe[1],
                                                safe[2]-ink.box[2], safe[3]-ink.box[3]])
                              for ink, enabled in overlays)
                report = visual.render_scene(binary, threads, size, scene, end-start, overlays, clip,
                                             snapshot=snapshots.get(scene_id),
                                             editorial=(safe, role, feature_ordinal, index, len(timeline)))
                scene_reports.append(dict(report, scene_id=scene_id, start_frame=start, end_frame=end))
                for record in audit:
                    if record["scene_id"] == scene_id and record.get("generated_local"):
                        record["rendered_scene_sha256"] = provenance.digest(clip)
            listing = work / "concat.txt"
            listing.write_text("".join(f"file '{p.name}'\nduration {(end-start)/FPS:.8f}\n"
                                       for p, (start, end) in zip(scene_files, timeline)), encoding="utf-8")
            video = artifacts / "video.mp4"
            voice.run(visual.ffmpeg_args(binary, threads) + [
                "-threads", str(threads), "-protocol_whitelist", "file", "-f", "concat", "-safe", "1",
                "-i", str(listing), *visual.media_input(audio, threads), "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
                "-threads", str(threads), str(video)
            ], threads=threads)
        probe = voice.run(visual.ffmpeg_args(binary, threads) + visual.media_input(video, threads) + [
            "-vf", "blackdetect=d=0.2:pix_th=0.05", "-af", "ebur128=peak=true",
            "-threads", str(threads), "-progress", "pipe:1", "-nostats", "-f", "null", "-"
        ], threads=threads)
        report = probe.stderr
        frame_counts = re.findall(r"^frame=(\d+)$", probe.stdout, re.M)
        measured = qa.parse_media_description(report.split("Output #0", 1)[0])
        fps = re.search(r"(\d+(?:\.\d+)?) fps", report)
        measured["fps"] = float(fps[1]) if fps else None
        if not measured["duration_seconds"] or not 20 <= measured["duration_seconds"] <= 24 or (
            measured["width"], measured["height"]
        ) != size or measured["fps"] != FPS or "black_start:" in report or (
            measured["video_tracks"] != 1 or measured["audio_tracks"] != 1
            or not frame_counts or int(frame_counts[-1]) != timeline[-1][1]
        ):
            raise ValueError("storyboard_video_qa")
        checks = [visual.decoded_ink(binary, threads, size, video, frame, ink,
                                     require_contrast=use_montage)
                  for frame, ink in frame_checks]
        loudness = re.findall(r"^\s*I:\s+(-?[\d.]+) LUFS", report, re.M)
        peak = re.findall(r"^\s*Peak:\s+(-?[\d.]+) dBFS", report, re.M)
        # Frame count and frame rate were verified against the decoded CFR video.
        measured["duration_seconds"] = round(int(frame_counts[-1]) / FPS, 6)
        measured.update(integrated_lufs=float(loudness[-1]) if loudness else "UNKNOWN",
                        true_peak_dbfs=float(peak[-1]) if peak else "UNKNOWN",
                        audio_duration_seconds=voice.duration(audio),
                        video_frames=int(frame_counts[-1]))
        shutil.copyfile(audio, artifacts / "narration.wav")
        (artifacts / "input.json").write_text(json.dumps(document, ensure_ascii=False, indent=2)+"\n")
        title_metrics = [
            dict(scene_id=row["scene_id"], font_px=row["font_px"], glyph_box=row["ink_box"],
                 safe_margin=row["safe_margin"])
            for row in layout if row["role"] in {"product", "cta"}
        ]
        disclosure_frames = [[0, disclosure_end], list(timeline[-1])]
        manifest = dict(input_sha256=identity, video_sha256=provenance.digest(video),
                        narration_sha256=provenance.digest(audio), published=False,
                        publishable=False, prototype_technique=True, validation=validation,
                        product=document["product"], guide_destination=storyboard.guide_destination(document["product"]),
                        guide_text_sha256=hashlib.sha256(context["guide_text"].encode()).hexdigest(),
                        text_layout=layout, title_metrics=title_metrics, decoded_text_checks=checks,
                        frame0_disclosure=True, disclosure_on_frame0=True,
                        disclosure=dict(text=storyboard.DISCLOSURE, visual_frame_ranges=disclosure_frames,
                                        spoken_start_seconds=audio_report["disclosure_first_word_seconds"],
                                        spoken_segment_window_seconds=[records[1]["start"], records[1]["end"]]),
                        scenes=scene_reports, qa={"ok": True},
                        commercial_status="prototype_technique", purpose=purpose,
                        product_media_ready=gate,
                        voice=audio_report["voice"], voices=records,
                        media=audit, narration=records, audio=audio_report,
                        measurements=measured, duration_seconds=measured["duration_seconds"],
                        width=size[0], height=size[1], **options, **handoff)
        if use_montage:
            manifest["montage"] = montage_render.inspect(
                shots, overlap, checks, video, words, montage_sources, binary, threads, stage)
            manifest["commercial_status"] = manifest["montage"]["commercial"]["status"]
            manifest["subtitle_words"] = words
            cta_index = next(i for i, shot in enumerate(shots) if shot["role"] == "cta")
            cta_start = shots[cta_index-1]["end"] if cta_index else shots[0]["start"]
            manifest["disclosure"]["visual_frame_ranges"][-1] = [
                round(cta_start*FPS), scene_reports[-1]["end_frame"]]
            manifest["disclosure"]["repeat_on_cta"] = True
        if purpose == "technical_demo":
            manifest["commercial_status"] = "BLOCKED"
            if use_montage:
                manifest["montage"]["commercial"].update(
                    status="BLOCKED", code="technical_demo", reasons=["technical_demo"],
                )
        raw = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        (artifacts / "manifest.json").write_bytes(raw)
        artifacts.rename(result_path)
        try:
            render_journal.record(
                result_path / "video.mp4", manifest_path, expected_raw=raw,
                storyboard_sha256=json_digest(document),
                media_sha256=(row.get("sha256") or row["rendered_scene_sha256"] for row in audit),
            )
        except Exception:
            result_path.rename(artifacts)
            raise
        # The preview is a derivative of the same Short. Only its accepted master
        # advances the voice journal so both resolutions use the same rotation slot.
        if quality == "master" and not use_montage:
            voice.rotation.record_accepted(voice.rotation.journal_path(), manifest)
        return dict(dry_run=False, cached=False, manifest=manifest)
