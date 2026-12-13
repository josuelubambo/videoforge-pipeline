"""Build a single local FFmpeg composition with an external speech track."""
from __future__ import annotations

import math
import os
from pathlib import Path
import textwrap


DEFAULT_FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


def resolve_font(value=None):
    path = Path(value or os.environ.get("TWPIPE_FONT") or DEFAULT_FONT).absolute()
    if not path.is_file():
        raise ValueError(f"Font file unavailable: {path}")
    return str(path)


def card_text(text, field, width, maximum):
    try:
        return wrapped(text, width, maximum)
    except ValueError as error:
        raise ValueError(
            f"{field}: maximum {maximum} lines of {width} characters"
        ) from error


def wrapped(text, width, maximum=None):
    lines = textwrap.wrap(
        text, width=width, break_long_words=False, break_on_hyphens=False,
    )
    if any(len(line) > width for line in lines) or (
        maximum is not None and len(lines) > maximum
    ):
        raise ValueError("Text exceeds visual card capacity")
    return "\n".join(lines)


def text_assets(brief):
    return {
        "cta.txt": card_text(brief["cta"]["text"], "cta", 18, 3),
        "hook.txt": card_text(brief["hook"]["text"].upper(), "hook", 16, 3),
        "brand.txt": "VIDEO",
        "brand_wave.txt": "FORGE",
        "disclosure.txt": card_text(brief["disclosure"], "disclosure", 38, 4),
    }


def filter_path(value):
    value = str(Path(value).absolute())
    if any(c in value for c in ":髙'\\,[];\r\n".replace("髙", "")):
        raise ValueError("Unsupported character in filter path: : ' \\ , [ ] ; or newline")
    return "'" + value + "'"


def argv(ffmpeg, media, records, directory, brief, *, threads=4, font=None):
    if isinstance(threads, bool) or not isinstance(threads, int) or not 1 <= threads <= 4:
        raise ValueError("threads must be an integer between 1 and 4")
    directory = Path(directory)
    font_option = "fontfile=" + filter_path(resolve_font(font)) + ":"
    durations = [r["duration_seconds"] for r in records]
    if len(durations) != len(brief["beats"]) + 2 or any(
        not math.isfinite(d) or d <= 0 for d in durations
    ):
        raise ValueError("Invalid segment durations")
    # Add transition handles; xfade consumes these handles, preserving the
    # speech timeline. Pauses belong to the preceding visual segment.
    spans = [d + 0.15 for d in durations[:-1]] + [durations[-1] + 0.5]
    handles = [s + (0.15 if i < len(spans) - 1 else 0)
               for i, s in enumerate(spans)]
    command = [
        "nice", "-n", "10", str(ffmpeg), "-hide_banner", "-nostdin", "-y",
        "-filter_threads", str(threads), "-filter_complex_threads", str(threads),
    ]
    for i, record in enumerate(media):
        command += ["-threads", str(threads), "-protocol_whitelist", "file"]
        if i:
            command += ["-loop", "1", "-framerate", "30"]
        command += ["-i", record["file"]]
    command += [
        "-threads", str(threads), "-protocol_whitelist", "file", "-f", "lavfi", "-t", str(handles[-1]),
        "-i", "color=c=0x16181D:s=1080x1920:r=30",
        "-threads", str(threads), "-protocol_whitelist", "file", "-i",
        str(directory / "voice.wav"),
    ]
    filters = [
        f"[0:v]scale=1080:1920:force_original_aspect_ratio=increase,"
        f"crop=1080:1920,fps=30,tpad=stop_mode=clone:stop_duration={handles[0]},"
        f"trim=duration={handles[0]},setpts=PTS-STARTPTS,setsar=1,"
        f"drawtext=textfile={filter_path(directory / 'hook.txt')}:"
        f"{font_option}"
        "fontcolor=white:fontsize=88:borderw=6:bordercolor=black:"
        "text_align=C:x=(w-text_w)/2:y=260:expansion=none:"
        f"enable='lt(t,{durations[0]})'[v0]"
    ]
    for i in range(1, len(media)):
        frames = math.ceil(handles[i] * 30)
        zoom = "min(zoom+0.0004,1.08)" if (i - 1) % 2 == 0 else (
            "if(eq(on,0),1.08,max(1.0,zoom-0.0004))"
        )
        filters += [
            f"[{i}:v]split=2[bg{i}][fg{i}]",
            f"[bg{i}]scale=1080:1920:force_original_aspect_ratio=increase,"
            f"crop=1080:1920,gblur=sigma=24,eq=brightness=-0.25[b{i}]",
            f"[fg{i}]scale=900:1600:force_original_aspect_ratio=decrease,"
            f"pad=900:1600:(ow-iw)/2:(oh-ih)/2:color=black@0,"
            f"zoompan=z='{zoom}':x='iw/2-iw/zoom/2':"
            f"y='ih/2-ih/zoom/2':d={frames}:s=900x1600:fps=30[f{i}]",
            f"[b{i}][f{i}]overlay=(W-w)/2:(H-h)/2:shortest=1,"
            f"trim=duration={handles[i]},setpts=PTS-STARTPTS,setsar=1[v{i}]",
        ]
    cta_index = len(media)
    filters.append(
        f"[{cta_index}:v]drawtext=textfile={filter_path(directory / 'cta.txt')}:"
        f"fontcolor=white:fontsize=96:{font_option}"
        "text_align=C:x=(w-text_w)/2:y=650:expansion=none,"
        f"drawtext=textfile={filter_path(directory / 'brand.txt')}:"
        f"fontcolor=white:fontsize=64:{font_option}"
        "x=w/2-218:y=1050:expansion=none,"
        f"drawtext=textfile={filter_path(directory / 'brand_wave.txt')}:"
        f"fontcolor=0xE8492B:fontsize=64:{font_option}"
        "x=w/2+27:y=1050:expansion=none,"
        f"drawtext=textfile={filter_path(directory / 'disclosure.txt')}:"
        f"fontcolor=white:fontsize=40:{font_option}text_align=C:"
        "x=(w-text_w)/2:y=h-text_h-180:expansion=none,"
        f"trim=duration={handles[-1]},setpts=PTS-STARTPTS,setsar=1[v{cta_index}]"
    )
    previous = "v0"
    offset = 0.0
    for i in range(1, len(spans)):
        offset += spans[i - 1]
        label = f"x{i}"
        filters.append(
            f"[{previous}][v{i}]xfade=transition=fade:duration=0.15:"
            f"offset={offset}[{label}]"
        )
        previous = label
    filters.append(
        f"[{previous}]ass=filename={filter_path(directory / 'subtitles.ass')}[video]"
    )
    command += [
        "-filter_complex", ";".join(filters), "-map", "[video]",
        "-map", f"{len(media) + 1}:a:0", "-c:v", "libx264",
        "-pix_fmt", "yuv420p", "-r", "30", "-c:a", "aac", "-b:a", "192k",
        "-ar", "48000", "-ac", "1", "-threads", str(threads),
        "-t", str(sum(spans)), "-movflags", "+faststart",
        str(directory / "rendering.mp4"),
    ]
    return command
