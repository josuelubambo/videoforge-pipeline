"""FFmpeg composition with measured ink and a frame-based timeline."""
from dataclasses import dataclass
import math
from pathlib import Path
import re
import subprocess
import textwrap

from . import compose, voice

FPS = 30
CANVAS = {"preview": (540, 960), "master": (1080, 1920)}
ZONES = {
    "default": (0.06, 0.09, 0.94, 0.90),
    "shorts": (0.06, 0.09, 0.87, 0.83),
    "reels": (0.07, 0.10, 0.87, 0.80),
    "tiktok": (0.07, 0.11, 0.86, 0.79),
}
# Each rectangle is relative to the platform safe area.
SLOTS = {
    "hook": ((.055, .29, .945, .64), 88, 36),
    "product": ((.055, .29, .945, .67), 76, 36),
    "feature": ((.055, .29, .945, .65), 64, 36),
    "tradeoff": ((.055, .29, .945, .65), 64, 36),
    "cta": ((.055, .29, .945, .66), 82, 36),
    "disclosure": ((0, 0, 1, .18), 40, 28),
    "illustration": ((0, .68, 1, .77), 40, 28),
    "subtitle": ((0, .80, 1, 1), 52, 36),
}
BBOX = re.compile(r"x1:(\d+) x2:(\d+) y1:(\d+) y2:(\d+)")
PAPER = "0xF7F3EC"
INK = "0x1A1916"
ACCENT = "0xE8492B"
RULE = "0xE4DDD2"
GRAY = "0x5C564C"
LATO = Path("/usr/share/fonts/truetype/lato")
ICONS = Path("/usr/share/fonts/truetype/font-awesome/fontawesome-webfont.ttf")
DISPLAY_FONTS = {"hook": "Black", "product": "Black", "cta": "Black",
                 "feature": "Bold", "tradeoff": "Bold", "subtitle": "Bold",
                 "disclosure": "Bold", "illustration": "Regular"}


def safe_area(platform, size, custom=None):
    bounds = custom if custom is not None else ZONES.get(platform)
    if not bounds or len(bounds) != 4:
        raise ValueError("platform_safe_zone")
    x1, y1, x2, y2 = bounds
    if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
        raise ValueError("platform_safe_zone")
    width, height = size
    return (math.ceil(x1 * width), math.ceil(y1 * height),
            math.floor(x2 * width), math.floor(y2 * height))


def ffmpeg_args(binary, threads):
    if isinstance(threads, bool) or not isinstance(threads, int) or not 1 <= threads <= 4:
        raise ValueError("storyboard_ffmpeg_threads")
    return [binary, "-hide_banner", "-nostdin", "-filter_threads", str(threads),
            "-filter_complex_threads", str(threads)]


def media_input(path, threads):
    return ["-threads", str(threads), "-protocol_whitelist", "file", "-i", str(path)]


@dataclass
class Ink:
    file: Path
    font: str
    size: int
    border: int
    offset: tuple
    box: tuple
    area: tuple
    text: str
    role: str

    def draw(self, x=None, y=None, enable=None, measurement=False):
        x, y = self.offset if x is None else (x, y)
        color = "white" if measurement else INK
        border = "white" if measurement else PAPER
        return (
            f"drawtext=fontfile={compose.filter_path(self.font)}:"
            f"textfile={compose.filter_path(self.file)}:expansion=none:"
            f"fontsize={self.size}:fontcolor={color}:borderw={self.border}:"
            f"bordercolor={border}:line_spacing={max(2, self.size // 5)}:x={x}:y={y}"
            + (f":enable='{enable}'" if enable else "")
        )

    def metrics(self):
        x1, y1, x2, y2 = self.box
        left, top, right, bottom = self.area
        return dict(role=self.role, text=self.text, font_px=self.size, border_px=self.border,
                    ink_box=list(self.box), slot=list(self.area),
                    slot_margin=[x1-left, y1-top, right-x2, bottom-y2])


def ink_fit(binary, threads, font, path, text, role, safe, *, scale, max_lines=None):
    normalized = " ".join(text.split())
    if not normalized or len(normalized) > 600:
        raise ValueError(f"text_overflow:{role}")
    fractions, cap, minimum = SLOTS[role]
    sx, sy, ex, ey = safe
    area = tuple(round(origin + extent * fraction) for origin, extent, fraction in
                 zip((sx, sy, sx, sy), (ex-sx, ey-sy, ex-sx, ey-sy), fractions))
    left, top, right, bottom = area
    top_size, bottom_size = round(cap * scale), math.ceil(minimum * scale)
    stroke = max(1, round(3 * scale))
    padding = max(3, round(6 * scale))
    width, height = right-left - 2*padding, bottom-top - 2*padding
    probe_w, probe_h = 2560, 1200
    probe_x, probe_y = 24, 48
    # Character counts propose line breaks only. The FFmpeg mask gates every result.
    for size in range(top_size, bottom_size-1, -1):
        suggested = max(1, round(width / (size * .62)))
        wraps = dict.fromkeys([suggested, max(1, suggested-4), suggested+5])
        for columns in wraps:
            lines = textwrap.wrap(normalized, columns, break_long_words=False, break_on_hyphens=False)
            if (max_lines and len(lines) > max_lines) or len(lines) > 8:
                continue
            path.write_text("\n".join(lines), encoding="utf-8")
            ink = Ink(path, font, size, stroke, (0, 0), (0, 0, 0, 0), area, normalized, role)
            graph = f"format=yuv444p,{ink.draw(probe_x, probe_y, measurement=True)},bbox=min_val=18"
            report = voice.run(ffmpeg_args(binary, threads) + [
                "-f", "lavfi", "-i", f"color=black:s={probe_w}x{probe_h}",
                "-vf", graph, "-frames:v", "1", "-threads", str(threads), "-f", "null", "-"
            ], threads=threads).stderr
            match = BBOX.search(report)
            if not match:
                continue
            x1, x2, y1, y2 = map(int, match.groups())
            w, h = x2-x1+1, y2-y1+1
            if not (0 < x1 <= x2 < probe_w-1 and 0 < y1 <= y2 < probe_h-1 and w <= width and h <= height):
                continue
            # Drawtext positions the longest line left. Place its full ink box centrally.
            x = (left+right-w)//2
            y = (top+bottom-h)//2
            ink.offset = (probe_x + x-x1, probe_y + y-y1)
            ink.box = (x, y, x+w, y+h)
            return ink
    raise ValueError(f"text_overflow:{role}")


def frame_plan(scenes):
    target = 0
    end = 0
    result = []
    for scene in scenes:
        target += scene["duration"]["target"] * FPS
        start, end = end, round(target)
        bounds = scene["duration"]
        if not math.ceil(bounds["min"] * FPS - 1e-8) <= end-start <= math.floor(bounds["max"]*FPS + 1e-8):
            raise ValueError("duration_frame_bounds")
        result.append((start, end))
    return result


def media_graph(item, size, frames):
    """Place media in its own safe zone before applying text overlays."""
    width, height = size
    crop = item["crop"]
    box = crop["safe_zone"]
    x = math.ceil(box["x"] * width)
    y = math.ceil(box["y"] * height)
    w = (math.floor((box["x"] + box["width"]) * width) - x) // 2 * 2
    h = (math.floor((box["y"] + box["height"]) * height) - y) // 2 * 2
    if min(w, h) < 2:
        raise ValueError("media_safe_zone_pixels")
    motion = item["motion"]
    mode = crop["mode"]
    fit = "decrease" if mode == "contain" else "increase"
    scale = f"scale={w}:{h}:force_original_aspect_ratio={fit}:force_divisible_by=2"
    graph = f"{scale},setsar=1"
    if mode == "contain":
        graph += f",pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color={PAPER}"
    else:
        graph += f",crop={w}:{h}"
    params = motion["params"]
    denominator = max(1, frames-1)
    per_input = 1 if item["kind"] == "clip" else frames
    if motion["type"] in {"zoom", "pan"}:
        if motion["type"] == "zoom":
            first, last = params["from_scale"], params["to_scale"]
            zoom = f"{first}+({last}-{first})*on/{denominator}"
            horizontal, vertical = params["anchor_x"], params["anchor_y"]
        else:
            zoom = "1.12"
            horizontal = f"({params['from_x']}+({params['to_x']}-{params['from_x']})*on/{denominator})"
            vertical = f"({params['from_y']}+({params['to_y']}-{params['from_y']})*on/{denominator})"
        graph += (f",scale={w*2}:{h*2},zoompan=z='{zoom}':"
                  f"x='(iw-iw/zoom)*{horizontal}':y='(ih-ih/zoom)*{vertical}':"
                  f"d={per_input}:s={w}x{h}:fps={FPS}")
    return graph + f",pad={width}:{height}:{x}:{y}:color={PAPER},setsar=1"


def freeze_events(binary, threads, path):
    output = voice.run(ffmpeg_args(binary, threads) + media_input(path, threads) + [
        "-an", "-vf", "freezedetect=n=-60dB:d=0.5", "-threads", str(threads), "-f", "null", "-"
    ], threads=threads).stderr
    return [float(value) for value in re.findall(r"freeze_start: ([\d.]+)", output)]


def editorial_card(safe, role, ordinal, index, count, scale, disclosure, *, show_media):
    left, top, right, bottom = safe
    width, height = right-left, bottom-top

    def box(x, y, w, h, color, thickness="fill"):
        return (f"drawbox=x={left+round(x*width)}:y={top+round(y*height)}:"
                f"w={max(1, round(w*width))}:h={max(1, round(h*height))}:"
                f"color={color}:t={thickness}")

    def label(text, x, y, size, color=GRAY, font=LATO / "Lato-Bold.ttf"):
        return (f"drawtext=fontfile={compose.filter_path(font)}:text={text}:"
                f"fontsize={round(size*scale)}:fontcolor={color}:"
                f"x={left+round(x*width)}:y={top+round(y*height)}")

    heading, glyph = {
        "hook": ("VIDEOFORGE", ""), "product": ("PRODUCT", ""),
        "feature": (f"{ordinal:02d}   FEATURE", ""),
        "tradeoff": ("TRADE-OFF", ""), "cta": ("VIDEOFORGE GUIDE", ""),
    }[role]
    edge = ACCENT if role != "tradeoff" else GRAY
    page = PAPER if role != "tradeoff" else RULE
    filters = [
        box(0, .19, 1, .59, page + ("@0.88" if show_media else "")),
        box(0, .19, 1, .59, RULE if role != "tradeoff" else GRAY, max(1, round(2*scale))),
        box(0, .19, 1, .008, edge),
        box(0, .80, 1, .20, PAPER),
        box(.055, .745, .89, .002, GRAY),
        box(0, .785, 1, .004, RULE),
        box(0, .785, (index+1)/count, .004, edge),
        label(heading, .068, .228, 28),
    ]
    if disclosure is not False:
        panel = box(0, 0, 1, .18, PAPER)
        filters.append(panel + (f":enable='{disclosure}'" if disclosure else ""))
    if ICONS.is_file():
        filters.append(label(glyph, .866, .224, 38, INK, ICONS))
    else:
        filters.append(box(.875, .227, .04, .023, INK))
    return filters


def render_scene(binary, threads, size, scene, frames, layers, destination, snapshot=None, editorial=None):
    width, height = size
    item = scene["media"]
    illustration = item is not None and snapshot is None
    animated_card = snapshot is None and scene.get("role") in {"product", "cta"}
    if illustration or animated_card:
        # Abstract geometric light field, with no product silhouette or identifying marks.
        source = (f"gradients=s={width}x{height}:r={FPS}:n=4:c0={PAPER}:c1={RULE}:"
                  f"c2={ACCENT}:c3={RULE}:type=linear:"
                  f"seed=2:x0=0:y0={height//4}:x1={width}:y1={height*3//4}:speed=0.16")
    else:
        source = f"color={PAPER}:s={width}x{height}:r={FPS}"
    seconds = frames / FPS
    still = False
    if snapshot is None:
        inputs = ["-f", "lavfi", "-i", source]
        base = "setsar=1"
        still = not (illustration or animated_card)
    else:
        motion = item["motion"]
        clip = item["kind"] == "clip"
        offset = motion["params"].get("start_seconds", 0)
        inputs = (["-ss", str(offset)] if clip else []) + media_input(snapshot, threads)
        base = media_graph(item, size, frames)
        if clip:
            base = f"fps={FPS},{base}"
        elif motion["type"] == "none":
            base += f",loop=loop=-1:size=1:start=0,fps={FPS}"
        if not clip:
            params = motion["params"]
            still = motion["type"] == "none" or (
                motion["type"] == "zoom" and params["from_scale"] == params["to_scale"]
            ) or (motion["type"] == "pan" and all(
                params[f"from_{axis}"] == params[f"to_{axis}"] for axis in ("x", "y")
            ))
    # Soften the background through the cut. Text stays at full opacity, including frame 0.
    fade = min(.16, seconds / 5)
    graph = (f"{base},format=yuv420p,fade=t=in:d={fade}:color={PAPER},"
             f"fade=t=out:st={seconds-fade:.8f}:d={fade}:color={PAPER}")
    if editorial is not None:
        disclosure = next((enabled for layer, enabled in layers if layer.role == "disclosure"), False)
        graph += "," + ",".join(editorial_card(*editorial, scale=width/1080, disclosure=disclosure,
                                               show_media=snapshot is not None))
    if illustration:
        # Small registration marks drift in the ambient field with the gradient.
        font = compose.filter_path(LATO / "Lato-Regular.ttf")
        left, top, right, bottom = editorial[0] if editorial else safe_area("shorts", size)
        gutter = right-left
        font_px = max(1, round(gutter*.035))
        for vertical, phase in ((.36, 0), (.73, 1.8)):
            margin = round(gutter*.015)
            drift = gutter*.01
            y = top + round(vertical*(bottom-top))
            graph += (f",drawtext=fontfile={font}:text=+:fontsize={font_px}:"
                      f"fontcolor={INK}@0.30:"
                      f"x='clip({right-margin}-text_w+{drift}*sin(t*.65+{phase}),{left},{right}-text_w)':"
                      f"y='clip({y}+h*.017*cos(t*.65+{phase}),{top},{bottom}-text_h)'")
    for ink, enabled in layers:
        graph += "," + ink.draw(enable=enabled)
    report = voice.run(ffmpeg_args(binary, threads) + inputs + [
        "-vf", graph, "-map", "0:v:0", "-frames:v", str(frames), "-an",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
        "-threads", str(threads), "-progress", "pipe:1", "-nostats", str(destination)
    ], threads=threads)
    encoded = re.findall(r"^frame=(\d+)$", report.stdout, re.M)
    if not encoded or int(encoded[-1]) != frames:
        raise ValueError("scene_frames_short")
    # Detect actual source stalls on the image before varying subtitle overlays can mask them.
    if snapshot is not None and item["kind"] == "clip":
        check = voice.run(ffmpeg_args(binary, threads) + inputs + [
            "-map", "0:v:0", "-t", f"{seconds:.8f}", "-vf",
            f"fps={FPS},freezedetect=n=-60dB:d=0.5", "-threads", str(threads), "-f", "null", "-"
        ], threads=threads)
        if "freeze_start:" in check.stderr:
            raise ValueError("unexpected_freeze")
    freezes = freeze_events(binary, threads, destination)
    if freezes and not still:
        raise ValueError("unexpected_freeze")
    return {"encoded_frames": frames, "intentional_static": still, "freeze_starts": freezes}


def decoded_ink(binary, threads, size, video, frame, ink, *, require_contrast=False):
    """Compare dark glyph cores with a reference mask using the same FFmpeg font."""
    x1, y1, x2, y2 = ink.box
    crop = f"format=gray,crop={x2-x1}:{y2-y1}:{x1}:{y1}:exact=1"

    def pixels(inputs, filters):
        command = ["nice", "-n", "10", *ffmpeg_args(binary, threads), *inputs,
                   "-vf", filters, "-frames:v", "1", "-threads", str(threads),
                   "-pix_fmt", "gray", "-f", "rawvideo", "-"]
        return subprocess.run(command, check=True, capture_output=True, timeout=60).stdout

    reference = pixels(["-f", "lavfi", "-i", f"color={PAPER}:s={size[0]}x{size[1]}"],
                       f"{ink.draw()},{crop}")
    if require_contrast:
        # Seek just before the requested constant-rate frame to decode its GOP only.
        seconds = max(0., (frame-.1)/FPS)
        decoded = pixels(["-ss", f"{seconds:.8f}", *media_input(video, threads)], crop)
    else:
        decoded = pixels(media_input(video, threads), f"select='eq(n,{frame})',{crop}")
    if len(reference) != len(decoded) or not reference:
        raise ValueError(f"text_frame_missing:{ink.role}")
    threshold = 48
    count = sum(value <= threshold for value in reference)
    visible = sum(expected <= threshold and measured <= threshold+25
                  for expected, measured in zip(reference, decoded))
    background = sum(value >= 200 for value in reference)
    occluded = sum(expected >= 200 and measured <= threshold+25
                   for expected, measured in zip(reference, decoded))
    if not count or visible/count < .98 or occluded > .02*background:
        raise ValueError(f"text_pixels_missing:{ink.role}")
    contrast = {}
    if require_contrast:
        def luminance(value):
            channel = value/255
            return channel/12.92 if channel <= .04045 else ((channel+.055)/1.055)**2.4

        dark = sorted(pixel for expected, pixel in zip(reference, decoded) if expected <= threshold)
        light = sorted(pixel for expected, pixel in zip(reference, decoded) if expected >= 225)
        if not light:
            raise ValueError(f"text_background_missing:{ink.role}")
        ratio = (luminance(light[len(light)//10])+.05)/(luminance(dark[len(dark)*9//10])+.05)
        if ratio < 4.5:
            raise ValueError(f"text_contrast:{ink.role}")
        contrast.update(text=ink.text, decoded_contrast=ratio)
        occupied = [i//(x2-x1) for i, (expected, pixel) in enumerate(zip(reference, decoded))
                    if expected <= threshold and pixel <= threshold+25]
        contrast["decoded_ink_height"] = max(occupied)-min(occupied)+1
        if ink.text == "Ambiance" and contrast["decoded_ink_height"] < math.ceil(size[1]*28/1920):
            raise ValueError("ambiance_ink_too_small")
    return dict(frame=frame, role=ink.role, reference_pixels=count, visible_pixels=visible, **contrast,
                unexpected_dark_pixels=occluded, background_reference_pixels=background,
                ink_box=list(ink.box))
