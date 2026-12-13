"""Local media inspection. No publication or network operations."""
from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from . import prototype

DISCLOSURE = prototype.DISCLOSURE
NOTICE = "PROTOTYPE — visuel provisoire"
DURATION_TOLERANCE = 0.5


def parse_ebur128(text):
    """Read only the final EBU summary; missing measurements remain unknown."""
    summaries = text.split("Summary:")
    tail = summaries[-1] if len(summaries) > 1 else ""
    integrated = re.search(r"\bI:\s*(-?(?:\d+(?:\.\d+)?|inf))\s*LUFS", tail)
    peak = re.search(
        r"True peak:\s*Peak:\s*(-?(?:\d+(?:\.\d+)?|inf))\s*dBFS",
        tail, re.S,
    )
    return {
        "integrated_lufs": float(integrated[1]) if integrated else None,
        "true_peak_dbtp": float(peak[1]) if peak else None,
    }


def parse_silencedetect(text, duration):
    starts = []
    intervals = []
    for match in re.finditer(
        r"silence_(start|end):\s*([0-9]+(?:\.[0-9]+)?)", text,
    ):
        kind, value = match[1], float(match[2])
        if kind == "start":
            starts.append(value)
        elif starts:
            intervals.append((starts.pop(), value))
    intervals.extend((start, duration) for start in starts)
    final = [max(0.0, min(end, duration) - start)
             for start, end in intervals if abs(end - duration) <= 0.08]
    return max(final, default=0.0)


def average_hash(raw):
    if len(raw) != 64:
        raise ValueError("Expected an 8x8 grayscale image")
    average = sum(raw) / 64
    return sum((value >= average) << index for index, value in enumerate(raw))


def subtitle_checks(path, brief, records):
    """Inspect actual ASS events against independently derived segment limits."""
    from . import subs

    names = (
        "subtitle_position", "subtitle_segments", "subtitle_gaps",
        "cta_without_subtitles", "subtitle_width",
    )
    try:
        raw = Path(path).read_text(encoding="utf-8")
        style_section = raw.split("[V4+ Styles]", 1)[1].split("[Events]", 1)[0]
        fields = next(line[8:].split(",") for line in style_section.splitlines()
                      if line.startswith("Format: "))
        values = next(line[7:].split(",") for line in style_section.splitlines()
                      if line.startswith("Style: Default,"))
        style = dict(zip((field.strip() for field in fields), values))
        position = all(style.get(key) == value for key, value in {
            "Fontsize": "84", "Outline": "6", "Shadow": "2",
            "Alignment": "2", "MarginL": "80", "MarginR": "80",
            "MarginV": "400",
        }.items())
        position &= "PlayResX: 1080" in raw and "PlayResY: 1920" in raw

        def seconds(value):
            h, m, s = value.split(":")
            return int(h) * 3600 + int(m) * 60 + float(s)

        segments = [brief["hook"], *brief["beats"], brief["cta"]]
        if len(segments) != len(records):
            raise ValueError("Segment record count mismatch")
        bounds = []
        offset = 0.0
        for record in records:
            duration = record["duration_seconds"]
            if not math.isfinite(duration) or duration <= 0:
                raise ValueError("Invalid segment duration")
            bounds.append((offset, offset + duration))
            offset += duration + 0.15
        events = [[] for _ in segments]
        valid = True
        cta_clear = True
        previous_end = 0.0
        width_ok = "WrapStyle: 2" in raw
        maximum_length = 0
        for line in raw.splitlines():
            if not line.startswith("Dialogue:"):
                continue
            parts = line.split(",", 9)
            start, end = map(seconds, parts[1:3])
            match = re.fullmatch(r"segment_(\d+)", parts[4])
            if not match:
                valid = False
                continue
            index = int(match[1])
            if index >= len(segments):
                valid = False
                continue
            left, right = bounds[index]
            plain = re.sub(r"\{[^}]*\}", "", parts[9])
            length = len(plain)
            maximum_length = max(maximum_length, length)
            scales = re.findall(r"\{\\fscx(\d+)\}", parts[9])
            scale = int(scales[0]) if len(scales) == 1 else 100
            without_scale = re.sub(r"\{\\fscx\d+\}", "", parts[9])
            malformed_scale = "\\fscx" in without_scale
            width_ok &= length <= 16 and not scales
            width_ok &= (
                not malformed_scale and 1 <= len(plain.split()) <= 4
                and not any(token in plain for token in ("\\N", "\\n", "\\h"))
            )
            expected = segments[index]["text"].upper()
            expected = expected.replace("\\", "").replace("{", "").replace("}", "")
            from .subs import tokens, normalized
            wanted = [normalized(word) for word in tokens(expected)]
            displayed = [normalized(word) for word in tokens(plain)]
            text_ok = bool(displayed) and any(
                wanted[i:i + len(displayed)] == displayed
                for i in range(len(wanted) - len(displayed) + 1)
            )
            valid &= (
                start >= left - 0.011 and end <= right + 0.101
                and end > start and start >= previous_end - 0.001 and text_ok
                and parts[3] == "Default" and parts[5:9] == ["0", "0", "0", ""]
                and not re.search(
                    r"\{[^}]*\\(?:an|pos|move|r|fs|bord|shad)",
                    without_scale,
                )
            )
            previous_end = end
            cta_start, cta_end = bounds[-1]
            cta_clear &= not (start < cta_end + 0.5 and end > cta_start)
            events[index].append((start, end))
        gaps = []
        for index, (left, right) in enumerate(bounds[:-1]):
            cursor = left
            maximum = 0.0
            for start, end in events[index]:
                maximum = max(maximum, start - cursor)
                cursor = max(cursor, end)
            maximum = max(maximum, right - cursor)
            gaps.append(maximum)
        return {
            "subtitle_position": (bool(position and valid), style),
            "subtitle_segments": (bool(valid and all(events[:-1])), [
                len(items) for items in events
            ]),
            # Allow 0.15 s voice pauses plus ASR timing margin up to 0.35 s.
            # Retain 0.011 s tolerance for ASS centisecond flooring.
            "subtitle_gaps": (all(gap <= 0.35 + 0.011 for gap in gaps), gaps),
            "cta_without_subtitles": (bool(cta_clear and not events[-1]), bounds[-1]),
            "subtitle_width": (bool(width_ok and any(events)), maximum_length),
        }
    except (OSError, ValueError, TypeError, KeyError, IndexError, StopIteration) as error:
        return {name: (False, str(error)) for name in names}


def ass_groups(path):
    """Return consecutive visual groups, retaining their first ASS timestamp."""
    from . import subs

    groups = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.startswith("Dialogue:"):
            continue
        parts = line.split(",", 9)
        if len(parts) != 10:
            raise ValueError("Malformed ASS event")
        def seconds(value):
            hours, minutes, secs = value.split(":")
            return int(hours) * 3600 + int(minutes) * 60 + float(secs)
        start, end = map(seconds, parts[1:3])
        plain = re.sub(r"\{[^}]*\}", "", parts[9])
        words = [subs.normalized(word) for word in subs.tokens(plain)]
        if not words or not math.isfinite(start) or end <= start:
            raise ValueError("Invalid ASS group")
        if (groups and groups[-1]["words"] == words
                and groups[-1]["segment"] == parts[4]
                and abs(groups[-1]["end"] - start) <= .011):
            groups[-1]["end"] = end
        else:
            groups.append({
                "words": words, "segment": parts[4], "start": start, "end": end,
            })
    if not groups:
        raise ValueError("No ASS groups")
    return groups


def measured_words(observations):
    """Keep observation bounds; multiword observations have no word timing."""
    from . import subs

    result = []
    for observation in observations:
        start, end = float(observation["start"]), float(observation["end"])
        words = subs.tokens(observation["word"])
        if not words or not all(map(math.isfinite, (start, end))) or end <= start:
            continue
        for word in words:
            result.append({
                "word": subs.normalized(word), "start": start, "end": end,
                "timing_measured": len(words) == 1,
            })
    return [item for _, _, item in sorted(
        (item["start"], index, item) for index, item in enumerate(result)
    )]


def timestamp_checks(brief, observations, groups):
    from difflib import SequenceMatcher
    import statistics
    from . import short, subs

    measured = measured_words(observations)
    segments = [brief["hook"], *brief["beats"], brief["cta"]]
    expected = [
        subs.normalized(word)
        for segment in segments for word in subs.tokens(segment["text"])
    ]
    measured = subs.compound_observations(expected, measured)
    actual = [subs.normalized(word["word"]) for word in measured]
    mapping = {}
    for block in SequenceMatcher(None, expected, actual, autojunk=False).get_matching_blocks():
        for offset in range(block.size):
            mapping[block.a + offset] = block.b + offset
    cta_count = len(subs.tokens(brief["cta"]["text"]))
    cta_first = len(expected) - cta_count
    try:
        substitutions = subs.validate_mapping(
            expected, actual, set(mapping), set(mapping.values()),
            allowed_substitutions=(
                short.product_tokens(brief) if "product_name" in brief else set()
            ),
            listening_approvals=brief.get("listening_approvals", []),
            mode="reread",
        )
        mapping.update(substitutions)
        if cta_count and not any(
            index in mapping for index in range(cta_first, len(expected))
        ):
            raise ValueError("alignment_missing_words: CTA has no matched words")
    except ValueError as error:
        return len(mapping) / len(expected) if expected else 0, None, {
            "status": "fail", "value": str(error), "mode": "reread",
            "tolerated_differences": [],
            "median_seconds": None, "matched_fraction": 0,
            "matched_groups": 0, "total_groups": len(groups),
            "excluded_groups": 0, "excluded_fraction": 0,
        }
    detail = subs.alignment_diagnostic(
        expected, actual, set(mapping), set(mapping.values()),
    )
    tolerated = detail.split("; ")[:5] if detail else []
    coverage = len(mapping) / len(expected) if expected else 0
    cta = None
    if cta_count and all(
        index in mapping and measured[mapping[index]]["timing_measured"]
        for index in range(cta_first, len(expected))
    ):
        cta = measured[mapping[len(expected) - 1]]["end"] - measured[mapping[cta_first]]["start"]

    bounds = []
    cursor = 0
    for segment in segments:
        count = len(subs.tokens(segment["text"]))
        bounds.append((cursor, cursor + count))
        cursor += count
    offsets = []
    excluded = 0
    cursors = {}
    for group in groups:
        match = re.fullmatch(r"segment_(\d+)", group["segment"])
        if not match or int(match[1]) >= len(bounds):
            continue
        segment = int(match[1])
        left, right = bounds[segment]
        left = max(left, cursors.get(segment, left))
        words = group["words"]
        candidate = next((
            index for index in range(left, right - len(words) + 1)
            if expected[index:index + len(words)] == words
        ), None)
        if candidate is None:
            continue
        cursors[segment] = candidate + len(words)
        indices = range(candidate, candidate + len(words))
        if all(index in mapping for index in indices):
            if any(not measured[mapping[index]]["timing_measured"] for index in indices):
                excluded += 1
                continue
            offsets.append(abs(group["start"] - measured[mapping[candidate]]["start"]))
    ratio = len(offsets) / len(groups) if groups else 0
    median = statistics.median(offsets) if offsets else None
    return coverage, cta, {
        "mode": "reread", "tolerated_differences": tolerated,
        "median_seconds": median, "matched_fraction": ratio,
        "matched_groups": len(offsets), "total_groups": len(groups),
        "excluded_groups": excluded,
        "excluded_fraction": excluded / len(groups) if groups else 0,
    }


def audio_construction_ok(command, media, records, directory):
    """Inspect actual composition inputs and the selected audio map."""
    from . import voice

    if not command or "-filter_complex" not in command:
        return False
    inputs = [str(command[i + 1]) for i, arg in enumerate(command[:-1]) if arg == "-i"]
    expected = [str(record["file"]) for record in media]
    expected += ["color=c=0x16181D:s=1080x1920:r=30", str(Path(directory) / "voice.wav")]
    maps = [str(command[i + 1]) for i, arg in enumerate(command[:-1]) if arg == "-map"]
    paths = [Path(directory) / record.get("file", f"voice-{i}.wav")
             for i, record in enumerate(records)]
    if any(path.parent != Path(directory) or path.suffix != ".wav" for path in paths):
        return False
    render_graph = str(command[command.index("-filter_complex") + 1])
    if re.search(r"amovie|movie\s*=", render_graph):
        return False
    assembly = voice.assemble_argv("ffmpeg", paths, None)
    graph = assembly[assembly.index("-filter_complex") + 1]
    return (
        inputs == expected and maps == ["[video]", f"{len(media) + 1}:a:0"]
        and all(f"[{i}:a]" in graph for i in range(len(paths)))
        and "anullsrc" in graph and "amovie" not in graph and "movie=" not in graph
        and all(path.is_file() and not path.is_symlink() for path in paths)
    )


def card_duration_from_rgb(raw, interval=0.25):
    """Measure the final continuous run of 16x16 RGB background samples."""
    frame_size = 16 * 16 * 3
    if not raw or len(raw) % frame_size:
        raise ValueError("Missing or incomplete CTA frames")
    target = (22, 24, 29)
    regions = (
        [(x, y) for y in range(8) for x in range(16)],
        [(x, y) for y in range(16) for x in range(16)
         if x in (0, 15) or y in (0, 15)],
    )
    matches = []
    for offset in range(0, len(raw), frame_size):
        frame = raw[offset:offset + frame_size]
        matches.append(all(
            abs(sum(frame[(y * 16 + x) * 3 + channel] for x, y in region)
                / len(region) - target[channel]) <= 12
            for region in regions for channel in range(3)
        ))
    count = 0
    for matched in reversed(matches):
        if not matched:
            break
        count += 1
    return count * interval


def measure_cta_card(video, ffmpeg, seconds, threads):
    import subprocess

    if seconds is None or not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("Missing video duration")
    result = subprocess.run(
        ["nice", "-n", "10", str(ffmpeg), "-hide_banner", "-nostdin",
         "-filter_threads", str(threads), "-threads", str(threads), "-protocol_whitelist", "file",
         "-i", str(video), "-ss", str(max(0, seconds - 6)),
         "-t", str(min(seconds, 6)), "-vf", "fps=4,scale=16:16,format=rgb24",
         "-an", "-threads", str(threads), "-f", "rawvideo", "-"],
        shell=False, check=True, capture_output=True, timeout=120,
    )
    expected = min(seconds, 6) * 4
    if abs(len(result.stdout) / 768 - expected) > 1:
        raise ValueError("Incomplete CTA sampling window")
    return card_duration_from_rgb(result.stdout)


def subtitle_difference_ok(measurements):
    """Require a visible reference and a closer match to its burned pixels."""
    return bool(measurements) and all(
        all(math.isfinite(value) and value >= 0 for value in (
            item["d_sans"], item["d_avec"], item["reference_mad"],
        ))
        and item["d_avec"] < .5 * item["d_sans"]
        and item["reference_mad"] > 2
        for item in measurements
    )


def subtitle_pixel_measurement(final, without, with_subtitles):
    """Measure three equally sized grayscale subtitle bands."""
    if not final or not (len(final) == len(without) == len(with_subtitles)):
        raise ValueError("Missing or mismatched subtitle pixels")

    def mad(left, right):
        return sum(abs(a - b) for a, b in zip(left, right)) / len(left)

    return {
        "d_sans": mad(final, without),
        "d_avec": mad(final, with_subtitles),
        "reference_mad": mad(without, with_subtitles),
    }


def voice_track_measurement(probe, path, expected_sha256=None):
    """Inspect stream counts and hash a regular, unlinked voice file."""
    import hashlib
    import os
    import stat

    description = parse_media_description(probe)
    measurement = {
        "audio_tracks": description["audio_tracks"],
        "video_tracks": description["video_tracks"],
        "signal_analysis": "UNKNOWN",
        "voice_file_verified": "UNKNOWN" if expected_sha256 is None else False,
        "manifest_sha256_provided": expected_sha256 is not None,
    }
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                raise ValueError("Voice must be a regular file without links")
            digest = hashlib.sha256()
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
            after = os.fstat(stream.fileno())
            if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                after.st_size, after.st_mtime_ns, after.st_ctime_ns
            ):
                raise ValueError("Voice changed during inspection")
        measurement["sha256"] = digest.hexdigest()
        measurement["voice_file_verified"] = (
            "UNKNOWN" if expected_sha256 is None
            else digest.hexdigest() == expected_sha256
        )
    except (OSError, ValueError) as error:
        measurement["error"] = str(error)
    return (
        measurement["audio_tracks"] == 1
        and measurement["video_tracks"] == 1
        and (expected_sha256 is None
             or measurement["voice_file_verified"] is True)
    ), measurement


def burned_subtitle_check(video, ffmpeg, command, groups, threads,
                          control_time=None):
    """Bind the rendered ASS to the inspected content before pixel comparison."""
    import hashlib
    import os
    import stat
    import subprocess
    import tempfile

    measurements = []
    ass_sha256 = None

    def digest(path):
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode):
                raise ValueError("ASS must be a regular file")
            value = hashlib.sha256()
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                value.update(chunk)
            after = os.fstat(stream.fileno())
            if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                after.st_size, after.st_mtime_ns, after.st_ctime_ns
            ):
                raise ValueError("ASS changed during inspection")
        return value.hexdigest()

    def pixels(path, when, filters):
        return subprocess.run(
            ["nice", "-n", "10", str(ffmpeg), "-hide_banner", "-nostdin",
             "-filter_threads", str(threads), "-threads", str(threads), "-protocol_whitelist", "file",
             "-i", str(path), "-ss", str(when), "-frames:v", "1",
             "-vf", filters, "-an", "-threads", str(threads),
             "-f", "rawvideo", "-"],
            shell=False, check=True, capture_output=True, timeout=600,
        ).stdout

    try:
        if (not command or command.count("-filter_complex") != 1
                or "-map" not in command):
            return False, "render_command_unsupported"
        graph_index = command.index("-filter_complex") + 1
        map_index = command.index("-map")
        if graph_index >= len(command) or map_index <= graph_index:
            return False, "render_command_unsupported"
        graph = str(command[graph_index])
        # Count both names across the complete graph, including extra branches.
        filters = re.findall(r"(?<![\w])(?:ass|subtitles)\s*=", graph)
        if len(filters) != 1:
            return False, "Expected exactly one ass= or subtitles= filter"
        pattern = r"\[([^\]]+)\]((?:ass|subtitles)=filename='([^']*)')\[video\]"
        matches = list(re.finditer(pattern, graph))
        if len(matches) != 1:
            return False, "render_command_unsupported"
        ass_filter = matches[0][2]
        # Reverse only the path escapes emitted by the render graph.
        encoded_path = matches[0][3]
        ass_path = re.sub(r"\\([\\:])", r"\1", encoded_path)
        if "\\" in re.sub(r"\\[\\:]", "", encoded_path):
            return False, "render_command_unsupported"
        expected_digest = digest(Path(video).parent / "subtitles.ass")
        ass_sha256 = digest(Path(ass_path))
        if ass_sha256 != expected_digest:
            return False, {
                "error": "ass_content_mismatch", "ass_sha256": ass_sha256,
                "expected_ass_sha256": expected_digest,
            }
        clean = re.sub(pattern, r"[\1]null[video]", graph)
        selected = sorted(set((0, len(groups) // 2, len(groups) - 1)))
        if len(selected) < 3:
            return False, "Three subtitle groups required"
        times = [(groups[index]["start"] + groups[index]["end"]) / 2
                 for index in selected]
        if any(not math.isfinite(when) or when < 0 for when in times):
            return False, "Invalid subtitle sample time"
        crop = "crop=1080:220:0:1300,format=gray"
        with tempfile.TemporaryDirectory(prefix="subtitle-reference-") as tmp:
            raw = Path(tmp) / "without-ass.nut"
            baseline = list(command[:map_index])
            baseline[graph_index] = clean
            baseline += [
                "-map", "[video]", "-an", "-c:v", "ffv1",
                "-threads", str(threads), "-f", "nut", str(raw),
            ]
            subprocess.run(
                baseline, shell=False, check=True, capture_output=True,
                timeout=600,
            )
            if not raw.is_file() or not raw.stat().st_size:
                return False, "Raw render without ASS unavailable"
            for when in times:
                without = pixels(raw, when, crop)
                with_subtitles = pixels(raw, when, ass_filter + "," + crop)
                final = pixels(video, when, crop)
                if any(len(frame) != 1080 * 220
                       for frame in (without, with_subtitles, final)):
                    return False, "Missing decoded subtitle pixels"
                measurement = subtitle_pixel_measurement(
                    final, without, with_subtitles,
                )
                measurement["time_seconds"] = when
                measurements.append(measurement)
        return subtitle_difference_ok(measurements), {
            "samples": measurements, "raw_render_available": True,
            "ass_sha256": ass_sha256,
            "maximum_distance_ratio_exclusive": .5,
            "minimum_reference_mad_exclusive": 2,
        }
    except (IndexError, KeyError, ValueError, OSError, TypeError,
            subprocess.SubprocessError) as error:
        # Keep unavailable paths explicit, including for callers expecting text.
        if ass_sha256 is None:
            return False, f"ASS unavailable or render_command_unsupported: {error}"
        return False, {
            "error": str(error), "samples": measurements,
            "ass_sha256": ass_sha256, "raw_render_available": False,
        }


def evaluate_short(video, *, ffmpeg, brief, media, voice_records, subtitles,
                   python, models, threads=4, render_command=None,
                   voice_sha256=None):
    """Measure the encoded output; no missing measurement is accepted."""
    import statistics
    import subprocess
    import tempfile
    from . import provenance, short, subs
    from .voice import run

    video = Path(video)
    checks = {}

    def check(name, ok, value):
        checks[name] = {"status": "ok" if ok else "fail", "value": value}

    probe = subprocess.run(
        ["nice", "-n", "10", ffmpeg, "-hide_banner", "-nostdin",
         "-filter_threads", str(threads), "-threads", str(threads), "-protocol_whitelist", "file",
         "-i", str(video)],
        shell=False, capture_output=True, text=True, timeout=120,
    ).stderr
    description = parse_media_description(probe)
    seconds = description["duration_seconds"]
    check("duration", seconds is not None and 20 <= seconds <= 24, seconds)
    check("dimensions", (description["width"], description["height"]) == (
        1080, 1920,
    ), [description["width"], description["height"]])
    fps = re.search(r"Video:[^\r\n]*?\b(\d+(?:\.\d+)?)\s+fps", probe)
    fps = float(fps[1]) if fps else None
    check("fps", fps is not None and abs(fps - 30) < 0.01, fps)
    check("streams", description["has_audio"] and description["has_video"],
          description)
    analysis = run([
        ffmpeg, "-hide_banner", "-nostdin", "-filter_threads", str(threads),
        "-threads", str(threads),
        "-protocol_whitelist", "file", "-i", video, "-vn",
        "-af", "ebur128=peak=true,silencedetect=noise=-45dB:d=0.1",
        "-f", "null", "-",
    ], timeout=120, threads=threads).stderr
    loudness = parse_ebur128(analysis)
    integrated, peak = loudness["integrated_lufs"], loudness["true_peak_dbtp"]
    check("loudness", integrated is not None and math.isfinite(integrated)
          and -15 <= integrated <= -13, integrated)
    check("true_peak", peak is not None and math.isfinite(peak) and peak <= -1, peak)
    silence = parse_silencedetect(analysis, seconds) if seconds else None
    check("final_silence", silence is not None and 0.3 <= silence <= 1, silence)
    try:
        card = measure_cta_card(video, ffmpeg, seconds, threads)
        check("cta_card_duration", 2 <= card <= 4.5, {
            "seconds": card, "sample_interval_seconds": .25,
            "source": "decoded_mp4_pixels",
        })
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        card = None
        check("cta_card_duration", False, str(error))
    # Speech duration is measured from final encoded audio.
    with tempfile.TemporaryDirectory(prefix="short-qa-", dir=video.parent) as tmp:
        audio = Path(tmp) / "encoded.wav"
        run([
            ffmpeg, "-hide_banner", "-nostdin", "-y", "-threads", str(threads),
            "-protocol_whitelist", "file", "-i", video, "-vn",
            "-ar", "16000", "-ac", "1", "-threads", str(threads), str(audio),
        ], timeout=120, threads=threads)
        observations = subs.transcribe(
            audio, python=python, models=models, threads=threads,
        )
    text = " ".join(s["text"] for s in [
        brief["hook"], *brief["beats"], brief["cta"],
    ])
    try:
        groups = ass_groups(video.parent / "subtitles.ass")
        coverage, cta, synchronization = timestamp_checks(brief, observations, groups)
        check("intelligibility", coverage >= 0.90, coverage)
        check("cta_speech_duration", cta is not None and 1 <= cta <= 4, cta)
        median = synchronization["median_seconds"]
        check("synchronization", median is not None and median <= .15
              and synchronization["matched_fraction"] >= .8
              and synchronization["excluded_fraction"] <= .2, synchronization)
        try:
            burned, measurement = burned_subtitle_check(
                video, ffmpeg, render_command, groups, threads,
                control_time=seconds - card / 2 if card else None,
            )
            check("subtitles_burned", burned, measurement)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            check("subtitles_burned", False, str(error))
    except (OSError, ValueError, TypeError, KeyError) as error:
        check("intelligibility", False, str(error))
        check("cta_speech_duration", False, None)
        check("synchronization", False, None)
        check("subtitles_burned", False, str(error))
    hashes, means = [], []
    duplicate = False
    hash_errors = []
    beat_offset = 0.0
    sample_times = []
    for index, record in enumerate(media):
        try:
            hashes.append(provenance.digest(record["file"]))
            sample_times.append(
                beat_offset + voice_records[index]["duration_seconds"] / 2
            )
            result = subprocess.run(
                ["nice", "-n", "10", ffmpeg, "-hide_banner", "-nostdin",
                 "-filter_threads", str(threads), "-threads", str(threads),
                 "-protocol_whitelist", "file", "-i", str(video),
                 "-ss", str(sample_times[-1]),
                 "-vf", "scale=8:8,format=gray", "-frames:v", "1",
                 "-threads", str(threads), "-f", "rawvideo", "-"],
                shell=False, capture_output=True, check=True, timeout=120,
            )
            means.append(average_hash(result.stdout))
            beat_offset += voice_records[index]["duration_seconds"] + .15
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            hash_errors.append({"image": index, "error": str(error)})
            break
    for i in range(len(means)):
        for j in range(i):
            duplicate |= hashes[i] == hashes[j] or (
                means[i] ^ means[j]
            ).bit_count() <= 4
    check("distinct_images", bool(means) and len(means) == len(brief["beats"]) + 1
          and not duplicate and not hash_errors, {
        "sha256": hashes, "average_hashes": means, "errors": hash_errors,
        "sample_times": sample_times,
        "timeline_source": "voice_plan",
        "sample_time_source": "edit_plan_segment_midpoints_including_hook",
    })
    try:
        fresh = [
            provenance.inspect_media(Path(r["file"]).name, base=Path(r["file"]).parent)
            for r in media
        ]
        fields = ("source", "license", "url", "author", "authorized", "sha256")
        valid = len(media) == len(fresh) and all(
            a.get("sha256") == b.get("sha256")
            and a.get("provenance", {}).get("authorized") is True
            and b.get("provenance", {}).get("authorized") is True
            and a.get("provenance", {}).get("source") in {
                "pexels", "owner", "amazon_paapi", "generated_local",
            }
            and b.get("provenance", {}).get("source") in {
                "pexels", "owner", "amazon_paapi", "generated_local",
            }
            and all(
                field in a.get("provenance", {}) and field in b.get("provenance", {})
                and a["provenance"][field] == b["provenance"][field]
                for field in fields)
            for a, b in zip(media, fresh)
        )
        check("provenance", valid, {
            "scope": "source_files", "mp4_content_verified": False,
            "source_files": fresh,
        })
    except (OSError, ValueError) as error:
        check("provenance", False, {
            "scope": "source_files", "mp4_content_verified": False,
            "error": str(error),
        })
    for name, (ok, value) in subtitle_checks(
        video.parent / "subtitles.ass", brief, voice_records,
    ).items():
        check(name, ok, value)
    construction = audio_construction_ok(
        render_command, media, voice_records, video.parent,
    )
    # Callers with a manifest pass its assembled voice.wav digest explicitly.
    track_ok, track_measurement = voice_track_measurement(
        probe, video.parent / "voice.wav", voice_sha256,
    )
    track_measurement["construction_verified"] = construction
    check("audio_single_voice_track", construction and track_ok, track_measurement)
    checks["audio_inputs_voice_only"] = dict(checks["audio_single_voice_track"])
    try:
        editorial = short.validate_brief(brief)
        check("editorial", True, editorial)
    except ValueError as error:
        check("editorial", False, str(error))
    return short.relative_report({
        "ok": all(c["status"] == "ok" for c in checks.values()),
        "checks": checks,
    }, media, brief)


def parse_media_description(text):
    result = {
        "duration_seconds": None, "width": None, "height": None,
        "has_video": False, "has_audio": False,
    }
    result["video_tracks"] = len(re.findall(
        r"(?m)^\s*Stream #\d+:\d+[^\r\n]*:\s*Video:", text,
    ))
    result["audio_tracks"] = len(re.findall(
        r"(?m)^\s*Stream #\d+:\d+[^\r\n]*:\s*Audio:", text,
    ))
    result["has_video"] = bool(re.search(r"codec_type=video\b|Video:", text))
    result["has_audio"] = bool(re.search(r"codec_type=audio\b|Audio:", text))
    durations = re.findall(r"(?m)^duration=([0-9]+(?:\.[0-9]+)?)\s*$", text)
    if durations:
        result["duration_seconds"] = float(durations[-1])
    else:
        match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
        if match:
            hours, minutes, seconds = map(float, match.groups())
            result["duration_seconds"] = hours * 3600 + minutes * 60 + seconds
    width = re.search(r"(?m)^width=(\d+)\s*$", text)
    height = re.search(r"(?m)^height=(\d+)\s*$", text)
    if width and height:
        result.update(width=int(width[1]), height=int(height[1]))
    else:
        match = re.search(r"Video:[^\r\n]*?\b(\d{2,5})x(\d{2,5})\b", text)
        if match:
            result.update(width=int(match[1]), height=int(match[2]))
    return result


def evaluate(package_dir, video_path, probe_text, expected_seconds):
    """Separate caller claims from checks verified against the actual MP4."""
    import os
    import shutil
    import subprocess

    directory = prototype._directory(package_dir)
    video_path = Path(video_path)
    if video_path.parent.absolute() != directory:
        raise ValueError("Video must be directly inside the package")
    with prototype._locked_directory(directory) as fd:
        data = prototype._existing(fd, video_path.name)
        texts = []
        for name in sorted(directory.glob("*.svg")):
            raw = prototype._existing(fd, name.name)
            try:
                root = ET.fromstring(raw)
                texts.append(" ".join(" ".join(root.itertext()).split()))
            except (ET.ParseError, TypeError):
                texts.append("")
    joined = " ".join(texts)
    common = {
        "size_bytes": None if data is None else len(data),
        "storyboard_legal": DISCLOSURE in joined,
        "storyboard_prototype_notice": NOTICE in joined,
    }

    def errors_for(description):
        errors = []
        duration = description["duration_seconds"]
        if (
            duration is None or not math.isfinite(duration)
            or abs(duration - expected_seconds) > DURATION_TOLERANCE
        ):
            errors.append("Duration missing or outside expected ±0.5 seconds")
        if (description["width"], description["height"]) != (1080, 1920):
            errors.append("Expected dimensions 1080x1920")
        for field in ("has_video", "has_audio", "storyboard_legal",
                      "storyboard_prototype_notice"):
            if not description[field]:
                errors.append(f"Missing {field}")
        if not description["size_bytes"]:
            errors.append("Video absent or empty")
        return errors

    claimed = parse_media_description(probe_text or "")
    claimed.update(common)
    claimed_ok = not errors_for(claimed)
    result = dict(claimed)
    result["probe_source"] = "caller" if probe_text is not None else "UNKNOWN"
    result["file_verified"] = False
    probe_errors = []
    ffmpeg = os.environ.get("TWPIPE_FFMPEG") or shutil.which("ffmpeg")
    if ffmpeg:
        try:
            actual_text = subprocess.run(
                ["nice", "-n", "10", ffmpeg, "-hide_banner", "-nostdin",
                 "-threads", "1", "-protocol_whitelist", "file",
                 "-i", str(video_path)],
                shell=False, capture_output=True, text=True, timeout=120,
            ).stderr
            actual = parse_media_description(actual_text)
            if probe_text is not None:
                caller_duration = claimed["duration_seconds"]
                actual_duration = actual["duration_seconds"]
                if (
                    caller_duration is None or actual_duration is None
                    or not math.isfinite(caller_duration)
                    or abs(caller_duration - actual_duration) > DURATION_TOLERANCE
                    or any(claimed[field] != actual[field] for field in (
                        "width", "height", "has_video", "has_audio",
                        "video_tracks", "audio_tracks",
                    ))
                ):
                    probe_errors.append("Caller probe differs from actual MP4")
            result = actual
            result.update(common)
            result["probe_source"] = "ffmpeg"
            result["file_verified"] = bool(
                actual["has_video"] and actual["has_audio"]
                and actual["duration_seconds"] is not None
                and math.isfinite(actual["duration_seconds"])
                and actual["width"] is not None and actual["height"] is not None
            )
        except (OSError, subprocess.SubprocessError) as error:
            probe_errors.append(f"Actual MP4 inspection failed: {error}")
    errors = probe_errors + errors_for(result)
    if not result["file_verified"]:
        errors.append("probe_unverified")
    result.update(
        ok=bool(result["file_verified"] and not errors),
        claimed_ok=bool(claimed_ok), errors=errors,
    )
    return result
