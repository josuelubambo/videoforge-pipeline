"""Narration-aligned shot planning, FFmpeg filters and decoded QA."""
from bisect import bisect_left
from collections import Counter
from functools import lru_cache
import math
from pathlib import Path
import re
import tempfile

from . import visual, voice
from .medialib import FFMPEG, require
from .provenance import digest
from .readiness import planned_weight_sum

MIN_SHOT = 1.0
TOLERANCE = .25
TRANSITIONS = {"cut", "fade", "fadeblack", "slideleft", "slideup", "smoothleft", "circleopen"}
MOTIONS = {"none", "push_in", "pull_out", "pan_left", "pan_right", "pan_up", "pan_down"}

def plan_shots(scenes, windows, words, *, align_internal_cues=False):
    """Accept contiguous scene windows in seconds, as pairs or start/end mappings.

    Nominal intervals partition the narration. An outgoing shot extends over an
    incoming transition, so the FFmpeg stream lengths include the overlap.
    """
    require(len(scenes) == len(windows) and scenes, "montage_windows")
    if isinstance(windows, dict):
        windows = [windows[scene["scene_id"]] for scene in scenes]
    require(all(scene["shots"] for scene in scenes), "empty_scene_shots")
    windows = [(w["start"], w["end"]) if isinstance(w, dict) else tuple(w) for w in windows]
    require(all(math.isfinite(a) and math.isfinite(b) and a < b for a, b in windows)
            and abs(windows[0][0]) < 1e-8
            and all(abs(a[1]-b[0]) < 1e-8 for a, b in zip(windows, windows[1:])),
            "montage_windows")
    words = list(words)
    words = [words[i] for _, i in sorted((word["start"], i) for i, word in enumerate(words))]
    union = []
    for word in words:
        start, end = word["start"], word["end"]
        if union and start < union[-1][1]:
            union[-1] = (union[-1][0], max(end, union[-1][1]))
        else:
            union.append((start, end))

    def safe(time):
        index = bisect_left(union, (time,)) - 1
        return index < 0 or union[index][1] <= time + 1e-8

    gaps = [(0., union[0][0])] if union else [(0., windows[-1][1])]
    gaps += [(a[1], b[0]) for a, b in zip(union, union[1:])]
    if union:
        gaps.append((union[-1][1], windows[-1][1]))

    def normalized(word):
        return re.sub(r"\W", "", word.casefold())

    def options(target, cue, lower, upper, *, preceding=False):
        low = max(lower, target-TOLERANCE)
        high = min(upper, target-1e-8 if preceding else target+TOLERANCE)
        if low > high:
            return []
        candidates = []
        for a, b in gaps:
            if a >= b or (preceding and not math.isclose(b, target, abs_tol=1e-8)):
                continue
            first = math.ceil(max(a, low)*visual.FPS-1e-8)
            last = math.floor(min(b, high)*visual.FPS+1e-8)
            candidates.extend(frame/visual.FPS for frame in range(first, last+1))
        cue_times = [w["start"] for w in words
                     if cue and normalized(w.get("word", "")) == normalized(cue) and abs(w["start"]-target) <= TOLERANCE]
        ranking = sorted((min((abs(t-c) for c in cue_times), default=0), abs(t-target), t)
                         for t in set(candidates))
        return [time for _, _, time in ranking]

    result = []
    for index, (scene, (original_start, original_end)) in enumerate(zip(scenes, windows)):
        start = result[-1]["end"] if result else original_start
        end = original_end
        if index < len(scenes)-1:
            next_shot = scenes[index+1]["shots"][0]
            choices = options(end, next_shot.get("cue"), start+MIN_SHOT,
                              windows[index+1][1]-MIN_SHOT)
            require(choices, "scene_cut_no_word_gap")
            end = choices[0]
        require(end-start >= MIN_SHOT-1e-8, "scene_too_short")
        shots = scene["shots"]
        weight_sum = planned_weight_sum(shots)
        require(weight_sum is not None, "shot_weights")
        weight_sum = float(weight_sum)

        def cut_target(number, weight):
            nominal = original_start + (original_end-original_start)*weight
            cue = shots[number].get("cue")
            if not align_internal_cues or not cue:
                return nominal, False
            matches = sorted((abs(word["start"]-nominal), word["start"]) for word in words
                             if start < word["start"] < end
                             and normalized(word.get("word", "")) == normalized(cue))
            require(matches, f'cue_not_aligned:{shots[number]["shot_id"]}:{cue}')
            return matches[0][1], True

        @lru_cache(maxsize=None)
        def schedule(number, previous, accumulated_weight):
            if number == len(shots):
                return ()
            remaining = len(shots)-number
            target, preceding = cut_target(number, accumulated_weight)
            for choice in options(target, shots[number].get("cue"), previous+MIN_SHOT,
                                  end-remaining*MIN_SHOT, preceding=preceding):
                tail = schedule(number+1, choice, accumulated_weight + shots[number]["weight"] / weight_sum)
                if tail is not None:
                    return (choice, *tail)
            return None

        schedule_cuts = schedule(1, start, shots[0]["weight"] / weight_sum)
        if align_internal_cues and schedule_cuts is None:
            cues = [shot.get("cue") for shot in shots[1:] if shot.get("cue")]
            timing = [(word["word"], word["start"], word["end"]) for word in words
                      if start <= word["start"] <= end and word.get("word")]
            raise ValueError(f'internal_cue_schedule:{scene["scene_id"]}:{start}-{end}:{cues}:{timing}')
        current = shots[0]
        cut = start
        requested = original_start
        nominal = original_start
        aligned = False
        merged = []
        weight = 0.
        for position, following in enumerate([*shots[1:], None]):
            weight += current["weight"] if not merged else 0
            if following is None:
                boundary = end
            else:
                target, preceding = cut_target(position+1, weight)
                choices = ([schedule_cuts[position]] if schedule_cuts is not None else
                           options(target, following.get("cue"), cut+MIN_SHOT, end-MIN_SHOT))
                if not choices:
                    merged.append(following["shot_id"])
                    weight += following["weight"]
                    continue
                boundary = choices[0]
            require(safe(cut), "cut_mid_word")
            snap = {"target": requested, "word_gap": cut if cut else None, "offset": cut-requested}
            if aligned:
                snap.update(cue=current["cue"], cue_start=requested, weighted_target=nominal)
            if merged:
                snap["merged_shots"] = merged
            transition = current["transition"]
            require(transition["type"] in TRANSITIONS and 0 <= transition["duration"] <= .5,
                    "invalid_transition")
            result.append({
                **{field: current[field] for field in
                   ("shot_id", "media_sha256", "kind", "depicts", "asin", "source_in", "source_out",
                    "motion", "focus", "audio_segment", "badge")},
                "scene_id": scene["scene_id"], "start": cut, "end": boundary,
                "duration": boundary-cut, "cut_snap": snap, "transition": dict(transition),
                "rights": {"status": "admissible" if current["kind"] == "graphic" else "refused",
                           "code": None if current["kind"] == "graphic" else "media_unresolved",
                           "provider": None, "license": None, "rights_path": None},
            })
            if following is not None:
                cut, requested, current, merged = boundary, target, following, []
                nominal = original_start + (original_end-original_start)*weight
                aligned = preceding
    for previous, following in zip(result, result[1:]):
        transition = following["transition"]
        overlap = round(transition["duration"]*visual.FPS)/visual.FPS if transition["type"] != "cut" else 0
        previous["end"] += overlap
        previous["duration"] += overlap
    return result


def resolve_shots(shots, library, asin, *, platform=None):
    """Resolve every real input against the storyboard ASIN and snapshot its rights."""
    planning = []
    for shot in shots:
        item = dict(shot)
        if item["kind"] != "graphic":
            media = library.resolve(item["media_sha256"], asin=asin, platform=platform)
            rights = media["rights"]
            require((item["kind"], item["depicts"], item["asin"]) ==
                    (rights["kind"], media["depicts"], media["asin"]), "shot_media_mismatch")
            item.update(path=media["path"], probe=media["probe"],
                        badge=(item["badge"] if item["badge"] in {"Ambiance", "Illustration"}
                               else media["badge"]) if media["badge"] else None,
                        rights={"status": "admissible", "code": None,
                                "provider": rights["source"]["provider"],
                                "license": rights["license"]["name"],
                                "rights_path": rights["rights_path"]})
        planning.append(item)
    return planning


def focus_crop(shot, size, factor):
    """Choose the cover crop and project the protected region over the full move."""
    focus = shot["focus"]
    info = shot.get("probe", {})
    width, height = size
    sw, sh = info.get("width", width), info.get("height", height)
    scale = max(width*factor/sw, height*factor/sh)
    covered = [round(v*scale/2)*2 for v in (sw, sh)]
    zoom = {"none": 1, "push_in": 1.08, "pull_out": 1.08}.get(shot["motion"], 1/.94)
    if shot["kind"] != "photo":
        zoom = 1
    origins, protected, pans = [], [], []
    for axis, span, target, extent in zip(("x", "y"), ("w", "h"), size, covered):
        center, fraction = focus[axis], focus[span]
        first = max(0., center-fraction/2)*extent
        last = min(1., center+fraction/2)*extent
        crop = target*factor
        # Round to even source pixels for chroma-subsampled media.
        origin = round(max(0, min(extent-crop, (first+last-crop)/2))/2)*2
        first, last = max(0., first-origin), min(crop, last-origin)
        require(0 <= first <= last <= crop and last-first <= crop/zoom+1e-8
                and origin <= max(0., center-fraction/2)*extent+1
                and origin+crop >= min(1., center+fraction/2)*extent-1, "focus_outside_cover")
        origins.append(origin)
        # Clamp movement inside the range that keeps both focus edges visible.
        spare = crop-crop/zoom
        low, high = max(0., last-crop/zoom), min(spare, first)
        projected = (min(first, (first-high)*zoom), max(last, (last-low)*zoom))
        protected.append(tuple(min(target, max(0., point/factor)) for point in projected))
        pans.append((first, last))
    (left, right), (top, bottom) = protected
    return origins, (left, top, right, bottom), pans



def fit_focus(shot, size):
    """Keep the requested focus by adding narrow margins if cover would clip it."""
    factor = 3 if shot["kind"] == "photo" else 1
    width, height = size
    probe = shot["probe"]
    portrait = probe["width"] * height < probe["height"] * width
    axis = 0 if portrait else 1
    candidate = list(size)
    while min(candidate) >= 2:
        try:
            crop = focus_crop(shot, candidate, factor)
        except ValueError as error:
            if str(error) != "focus_outside_cover":
                raise
            candidate[axis] -= 2
        else:
            return tuple(candidate), crop
    raise ValueError("focus_outside_cover")


def clip_window(shot):
    first = 0 if shot["source_in"] is None else shot["source_in"]
    limit = shot["probe"]["duration"]
    last = limit if shot["source_out"] is None else shot["source_out"]
    require(0 <= first < last <= limit+.001, "clip_source_window")
    return first, last


def clip_frame_count(shot, *, ffmpeg=FFMPEG, threads=4):
    first, last = clip_window(shot)
    report = voice.run(visual.ffmpeg_args(ffmpeg, threads) + visual.media_input(shot["path"], threads) + [
        "-vf", f"trim=start={first}:end={last}", "-an", "-fps_mode", "passthrough",
        "-threads", str(threads), "-progress", "pipe:1", "-nostats", "-f", "null", "-"
    ], threads=threads).stdout
    counts = re.findall(r"^frame=(\d+)$", report, re.M)
    require(counts and int(counts[-1]) >= 2, "clip_source_too_short")
    return int(counts[-1])


def shot_filter(shot, size, frames, fps):
    width, height = size
    focus_layout = None
    if shot["kind"] != "graphic":
        if shot.get("full_frame"):
            focus_layout = focus_crop(shot, size, 3 if shot["kind"] == "photo" else 1)
        else:
            (width, height), focus_layout = fit_focus(shot, size)
    pad = (f",pad={size[0]}:{size[1]}:(ow-iw)/2:(oh-ih)/2:color={visual.PAPER}"
           if (width, height) != size else "")
    duration = frames/fps
    motion = shot["motion"]
    require(motion in MOTIONS, "invalid_motion")
    focus = shot["focus"]
    require(all(0 <= focus[k] <= 1 for k in ("x", "y", "w", "h")), "invalid_focus")
    base = f"scale={width}:{height}:force_original_aspect_ratio=increase:force_divisible_by=2"
    if shot["kind"] == "photo":
        base = (f"scale={width*3}:{height*3}:force_original_aspect_ratio=increase:"
                "force_divisible_by=2")
    crop_w, crop_h = (width*3, height*3) if shot["kind"] == "photo" else (width, height)
    if shot["kind"] != "graphic":
        (origin_x, origin_y), _, pans = focus_layout
        crop = f"crop={crop_w}:{crop_h}:{origin_x}:{origin_y}"
    if shot["kind"] == "clip":
        first, last = clip_window(shot)
        if shot.get("full_frame"):
            # Place the first and last decoded source frames on the first and
            # last output samples. EOF then follows the last real sample.
            samples = shot["source_frames"]
            return (f"trim=start={first}:end={last},settb=AVTB,"
                    f"setpts=N*{frames-1}/({fps}*{samples-1}*TB),"
                    f"fps={fps}:start_time=0:round=near:eof_action=pass,{base},{crop}")
        require(last-first >= duration-1/fps-1e-8, "clip_source_too_short")
        return (f"trim=start={first}:end={last},setpts=PTS-STARTPTS,fps={fps},"
                f"{base},{crop},tpad=stop_mode=clone:stop_duration={2/fps}{pad}")
    if shot["kind"] == "graphic":
        safe = visual.safe_area("default", size)
        return ",".join(visual.editorial_card(safe, shot.get("role", "feature"), 1, 0, 1,
                                             width/1080, False, show_media=False))
    progress = f"on/{max(1, frames-1)}"
    zoom = {"none": "1", "push_in": f"1+.08*{progress}", "pull_out": f"1.08-.08*{progress}"}
    z = zoom.get(motion, "1.0638298")  # 6% of the source crop is available to pan.
    vertical = {"pan_up": progress, "pan_down": f"1-{progress}"}.get(motion, "0.5")
    horizontal = {"pan_left": progress, "pan_right": f"1-{progress}"}.get(motion, "0.5")
    (left, right), (top, bottom) = pans
    zx = f"clip((iw-iw/zoom)*({horizontal}),max(0,{right}-iw/zoom),{left})"
    zy = f"clip((ih-ih/zoom)*({vertical}),max(0,{bottom}-ih/zoom),{top})"
    return (f"{base},{crop},zoompan=z='{z}':x='{zx}':y='{zy}':"
            f"d={frames}:s={width}x{height}:fps={fps}{pad}")


def dressing(shot, size, directory, *, ffmpeg=FFMPEG, threads=4, platform="default"):
    """Return measured text filters and the ink overlap with the useful region."""
    width, height = size
    left, top, right, bottom = visual.safe_area(platform, size)
    focus = shot["focus"]
    fx, fy, fw, fh = (focus[field] for field in ("x", "y", "w", "h"))
    if shot["kind"] == "graphic":
        bounds = ((fx-fw/2)*width, (fy-fh/2)*height, (fx+fw/2)*width, (fy+fh/2)*height)
    else:
        fitted, (_, bounds, _) = fit_focus(shot, size)
        dx, dy = ((width-fitted[0])//2, (height-fitted[1])//2)
        bounds = tuple(value + offset for value, offset in zip(bounds, (dx, dy, dx, dy)))
    focus_area = max(1, (bounds[2]-bounds[0])*(bounds[3]-bounds[1]))
    band = round((bottom-top)*.18)
    labels = [(role, text) for role, text in (
        ("disclosure", shot.get("disclosure")), ("illustration", shot.get("badge")),
        ("subtitle", shot.get("text")),
    ) if text]
    slots = [top, bottom-band, top+band]
    if fy < .5:
        slots = [bottom-band, top, bottom-2*band]
    filters, max_overlap = [], 0.
    for index, (role, text) in enumerate(labels):
        y = slots[index]
        start, stop = visual.SLOTS[role][0][1::2]
        fitted_h = band/(stop-start)
        fitted_top = y-start*fitted_h
        ink = visual.ink_fit(ffmpeg, threads, str(visual.LATO / "Lato-Bold.ttf"),
                             Path(directory)/f"dressing-{index}.txt", text, role,
                             (left, fitted_top, right, fitted_top+fitted_h),
                             scale=width/1080, max_lines=2)
        a, b, c, d = ink.box
        overlap = max(0, min(c, bounds[2])-max(a, bounds[0])) * max(0, min(d, bounds[3])-max(b, bounds[1]))
        max_overlap = max(max_overlap, overlap/focus_area)
        filters.append((role, ink))
    require(max_overlap <= .1, "text_over_focus")
    return filters, max_overlap


def build_graph(shots, size, *, fps=visual.FPS, directory=None, ffmpeg=FFMPEG, threads=4,
                platform="default", overlap_report=None, decorate=True):
    """Return (input arguments, filter graph) with final output labeled [video]."""
    require(bool(shots), "empty_montage")
    require(fps == visual.FPS, "montage_frame_rate")
    args, graph, badges = [], [], []
    width, height = size
    for index, shot in enumerate(shots):
        frames = round(shot["end"]*fps)-round(shot["start"]*fps)
        require(frames >= fps, "shot_too_short")
        if shot["kind"] == "graphic":
            args += ["-f", "lavfi", "-i", f"color=c={visual.PAPER}:s={width}x{height}:r={fps}:d={frames/fps}"]
        else:
            require(shot["rights"]["status"] == "admissible", "unauthorized_media")
            require(shot["depicts"] != "ambiance" or shot["badge"] in {"Ambiance", "Illustration"},
                    "ambiance_badge_required")
            args += visual.media_input(shot["path"], threads)
        filters = [shot_filter(shot, size, frames, fps)]
        overlap = 0.0
        if decorate and any(shot.get(field) for field in ("badge", "disclosure", "text")):
            require(directory is not None, "dressing_directory_required")
            work = Path(directory)/f"shot-{index}"
            work.mkdir(parents=True, exist_ok=True)
            overlays, overlap = dressing(shot, size, work, ffmpeg=ffmpeg, threads=threads, platform=platform)
            for role, ink in overlays:
                if role != "illustration":
                    filters.append(ink.draw())
                    continue
                first, last = shot["start"], shot["end"]
                if index+1 < len(shots) and shots[index+1].get("badge"):
                    last = shots[index+1]["start"]
                start_frame, stop_frame = round(first*fps), round(last*fps)
                badges.append(ink.draw(enable=f"gte(n,{start_frame})*lt(n,{stop_frame})"))
        if overlap_report is not None:
            overlap_report.append({"shot_id": shot["shot_id"], "overlap_ratio": overlap})
        filters += [f"trim=end_frame={frames}", "setsar=1", "format=yuv444p",
                    f"settb=1/{fps}", "setpts=N"]
        graph.append(f"[{index}:v]" + ",".join(filters) + f"[s{index}]")
    previous = "s0"
    for index, shot in enumerate(shots[1:], 1):
        transition = shot["transition"]
        require(transition["type"] in TRANSITIONS, "invalid_transition")
        overlap = round(shots[index-1]["end"]*fps)-round(shot["start"]*fps)
        require(overlap >= 0 and (transition["type"] != "cut" or overlap == 0), "montage_overlap")
        if overlap:
            offset = round(shot["start"]*fps)/fps
            effect = f"xfade=transition={transition['type']}:duration={overlap/fps}:offset={offset}"
        else:
            effect = "concat=n=2:v=1:a=0"
        label = f"m{index}"
        graph.append(f"[{previous}][s{index}]{effect},settb=1/{fps},setpts=N[{label}]")
        previous = label
    total = round(shots[-1]["end"]*fps)
    if not decorate:
        graph.append(f"[{previous}]trim=end_frame={total},format=yuv420p[video]")
        return args, ";".join(graph)
    left, _, right, bottom = visual.safe_area(platform, size)
    track_width = (right-left)//2*2
    track = ",".join([f"trim=end_frame={total}", *badges])
    graph.append(f"[{previous}]{track}[track]")
    graph.append(f"color=c={visual.RULE}:s={track_width}x2:r={fps}:d={total/fps},format=yuv444p,"
                 f"geq=lum='if(lte(X,W*(N+1)/{total}),93,225)':"
                 f"cb='if(lte(X,W*(N+1)/{total}),99,128)':"
                 f"cr='if(lte(X,W*(N+1)/{total}),204,128)'[bar]")
    graph.append(f"[track][bar]overlay=x={left}:y={bottom-2}:format=yuv444:shortest=1,"
                 "format=yuv420p[video]")
    return args, ";".join(graph)


def image_grid(cells, out, *, ffmpeg=FFMPEG, threads=4, columns=4):
    require(bool(cells), "empty_contact_sheet")
    out = Path(out)
    columns = min(columns, len(cells))
    width, height = 224, 240
    args, graph, positions = [], [], []
    with tempfile.TemporaryDirectory(prefix=".sheet-", dir=out.parent) as temporary:
        for index, (path, time, label) in enumerate(cells):
            if path is None:
                args += ["-f", "lavfi", "-i", f"color=c=0x242424:s={width}x{height}"]
            else:
                if time is not None:
                    args += ["-ss", str(time)]
                args += visual.media_input(path, threads)
            row, column = divmod(index, columns)
            positions.append(f"{column*width}_{row*height}")
            caption = Path(temporary)/f"{index}.txt"
            caption.write_text(label, encoding="utf-8")
            graph.append(
                f"[{index}:v]setpts=PTS-STARTPTS,scale={width}:{height-24}:force_original_aspect_ratio=decrease:"
                f"force_divisible_by=2,pad={width}:{height}:(ow-iw)/2:({height-24}-ih)/2:"
                f"color=0x242424,setsar=1,drawtext=fontfile={visual.LATO / 'Lato-Bold.ttf'}:"
                f"textfile={visual.compose.filter_path(caption)}:expansion=none:"
                f"fontsize=12:fontcolor=white:x=(w-tw)/2:y=h-18,format=yuv444p[c{index}]")
        if len(cells) == 1:
            graph.append("[c0]null[sheet]")
        else:
            graph.append("".join(f"[c{i}]" for i in range(len(cells))) +
                         f"xstack=inputs={len(cells)}:layout={'|'.join(positions)}:fill=black[sheet]")
        target = Path(temporary)/out.name
        voice.run(visual.ffmpeg_args(ffmpeg, threads) + args +
                  ["-filter_complex", ";".join(graph), "-map", "[sheet]", "-frames:v", "1",
                   "-threads", str(threads), target], threads=threads)
        target.replace(out)
    return {"path": str(out), "sha256": digest(out)}


def exclusive_window(shots, index):
    shot = shots[index]
    start = shots[index-1]["end"] if index else shot["start"]
    end = shots[index+1]["start"] if index+1 < len(shots) else shot["end"]
    return start, end


def contact_sheet(video, shots, out, *, ffmpeg=FFMPEG, threads=4):
    frames = []
    for index, shot in enumerate(shots):
        start, end = exclusive_window(shots, index)
        frames.append({"shot_id": shot["shot_id"], "time": (start+end)/2})
    grid = image_grid([(video, r["time"], f"{r['shot_id']}  {r['time']:.3f}s") for r in frames],
                      out, ffmpeg=ffmpeg, threads=threads)
    return {**grid, "frames": frames}


def shot_motion(video, shots, *, ffmpeg=FFMPEG, threads=4, area=None):
    measurements = []
    crop = "" if area is None else "crop={2}:{3}:{0}:{1},".format(*area)
    for index, shot in enumerate(shots):
        start, end = exclusive_window(shots, index)
        report = voice.run(visual.ffmpeg_args(ffmpeg, threads) + ["-ss", str(start)] +
                           visual.media_input(video, threads) + [
            "-t", str(end-start), "-vf", f"{crop}scale=135:240,format=yuv444p,"
            f"trim=duration={end-start},tblend=all_mode=difference,signalstats,"
            "metadata=mode=print:file=-", "-an", "-threads", str(threads), "-f", "null", "-"
        ], threads=threads).stdout
        values = [float(v) for v in re.findall(r"lavfi.signalstats.YAVG=([\d.]+)", report)]
        require(bool(values), "motion_measurement_empty")
        mean = sum(values)/len(values)
        measurements.append({"shot_id": shot["shot_id"], "mean_frame_diff": mean,
                             "static": mean <= .1})
    return measurements


def montage_manifest(shots, *, motion, text_overlap, truncation, sheet, commercial):
    """Assemble contract D using decoded QA and the caller's commercial verdict."""
    require(shots and shots[-1]["end"] > 0, "empty_montage")
    require([m["shot_id"] for m in motion] == [s["shot_id"] for s in shots]
            and [m["shot_id"] for m in text_overlap] == [s["shot_id"] for s in shots],
            "montage_qa_incomplete")
    kinds = Counter(shot["kind"] for shot in shots)
    uses = Counter()
    screen_time = Counter()
    depicted = Counter()
    total = shots[-1]["end"]
    for index, shot in enumerate(shots):
        # Partition the screen timeline at the midpoint of each blend.
        left = shot["start"] if not index else (shot["start"] + shots[index-1]["end"])/2
        right = shot["end"] if index+1 == len(shots) else (shot["end"] + shots[index+1]["start"])/2
        depicted[shot["depicts"]] += right-left
        if sha := shot["media_sha256"]:
            uses[sha] += 1
            screen_time[sha] += right-left
    fields = ("shot_id", "scene_id", "media_sha256", "kind", "depicts", "asin", "start", "end",
              "duration", "source_in", "source_out", "motion", "transition", "focus",
              "audio_segment", "cut_snap", "rights", "badge")
    exact = [shot for shot in shots if shot["depicts"] == "exact_product"]
    return {
        "shots": [{field: shot[field] for field in fields} for shot in shots],
        "counts": dict(shots=len(shots), clips=kinds["clip"], photos=kinds["photo"],
                       graphics=kinds["graphic"], distinct_media=len(uses)),
        "qa": {
            "motion": motion, "text_over_focus": text_overlap,
            "repetition": dict(max_uses_same_media=max(uses.values(), default=0),
                               max_share_same_media=max(screen_time.values(), default=0)/total),
            "dressing_only_share": depicted["graphic"]/total,
            "exact_product_share": depicted["exact_product"]/total,
            "exact_product_shots": len(exact),
            "exact_product_clips": sum(s["kind"] == "clip" for s in exact),
            "cuts": [dict(time=s["start"], offset_to_word_gap=abs(s["cut_snap"]["offset"]),
                          mid_word=False) for s in shots[1:]],
            "truncation": truncation,
            "unauthorized_media": sorted({s["media_sha256"] for s in shots if s["media_sha256"]
                                          and s["rights"]["status"] != "admissible"}),
        },
        "contact_sheet": sheet, "commercial": commercial,
    }
