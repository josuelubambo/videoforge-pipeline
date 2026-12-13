"""Private storyboard montage integration."""
from dataclasses import replace
from functools import lru_cache
import json
import math
from pathlib import Path
import shutil
import subprocess

from . import commercial, medialib, montage, provenance, storyboard, visual, voice, voice_selection

ROOT = Path(__file__).resolve().parents[2]


LAYOUT = {
    "version": 4,
    "progress_colour_space": "RGB",
    "align_internal_cues": True,
    "coverage": {"sample_columns": 120, "paper_tolerance": 9, "min_row_share": .50, "progress_guard": 2},
    "clip_upscale": 1.8,
    "clip_clock": "source_sample_endpoints",
    "padding": 6,
    "font_scale": {"product": .60, "cta": .60, "disclosure": .68},
    "band": {"disclosure": .10, "product": .12, "cta": .15, "illustration": .045, "subtitle": .06},
    "position": {"disclosure": 0, "product": .13, "cta": .13, "illustration": .15, "subtitle": 1},
}


def layout_identity():
    return dict(LAYOUT, paper=visual.PAPER, ink=visual.INK, accent=visual.ACCENT, slots=visual.SLOTS)


def intersection(a, b):
    return max(0, min(a[2], b[2])-max(a[0], b[0])) * max(0, min(a[3], b[3])-max(a[1], b[1]))


def focus_overlap(box, focus):
    return intersection(box, focus)/max(1, (focus[2]-focus[0])*(focus[3]-focus[1]))


def select_voice(document):
    selection = voice_selection.load_owner_selection(ROOT / "essais/voix/selection-proprietaire.json")
    document["voice"] = voice_selection.apply_owner_selection(document["voice"], selection)
    return selection


@lru_cache(maxsize=1)
def shot_schema():
    from jsonschema import Draft202012Validator
    contract = (ROOT / "schemas/MONTAGE-CONTRAT.md").read_text()
    schema = json.loads(contract.split("## Schéma JSON Draft 2020-12 · C · Plan", 1)[1]
                        .split("```json\n", 1)[1].split("```", 1)[0])
    return Draft202012Validator(schema)


def inputs(document, platform, binary, threads, *, library=None):
    library = library or medialib.MediaLibrary(ffmpeg=binary, threads=threads)
    asin = document["product"]["asin"]
    specs = [shot for scene in document["scenes"] for shot in scene["shots"]]
    validation = shot_schema()
    for scene in document["scenes"]:
        for shot in scene["shots"]:
            medialib.require(validation.is_valid(shot), "shot_schema")
            medialib.require(shot["audio_segment"] == scene["narration"]["segment_id"],
                             "shot_audio_segment")
    medialib.require(len({shot["shot_id"] for shot in specs}) == len(specs), "duplicate_shot_id")
    resolved, identities, entries = {}, {}, []
    for shot in montage.resolve_shots(specs, library, asin, platform=platform):
        if shot["kind"] == "graphic":
            continue
        sha = shot["media_sha256"]
        row = library.records()[sha]
        live, fingerprint = medialib.live_rights(row, sha, library, asin)
        shot["rights"].update(license=live["license"]["name"], provider=live["source"]["provider"])
        shot["attribution"] = (live["license"]["attribution_text"]
                               if live["license"]["attribution_required"] else None)
        shot["rights"]["sha256"] = fingerprint
        shot["provenance"] = dict(source_type=live["source"]["provider"],
                                  source_url=live["source"]["page_url"],
                                  license=live["license"]["name"], scope_video=True,
                                  evidence=shot["rights"]["rights_path"])
        identities[sha] = fingerprint
        resolved[shot["shot_id"]] = shot
    for row in library.records().values():
        if row.get("asin") == asin and row.get("depicts") == "exact_product":
            sha = row["sha256"]
            try:
                library.resolve(sha, asin=asin, platform=platform)
                _, identities[sha] = medialib.live_rights(row, sha, library, asin)
            except (medialib.MediaRefusal, OSError):
                continue
        entries.append(row)
    return resolved, entries, identities, asin


def encode(document, timeline, words, records, sources, audio, video, work, size, safe,
           platform, binary, threads, font):
    resolved, entries, _, asin = sources
    scenes = document["scenes"]
    fps = visual.FPS
    shots = montage.plan_shots(scenes, [(a/fps, b/fps) for a, b in timeline], words,
                               align_internal_cues=LAYOUT["align_internal_cues"])
    scene_index = {scene["scene_id"]: scene for scene in scenes}
    width, height = size
    left, top, right, bottom = safe
    padding = max(2, round(width*LAYOUT["padding"]/1080))
    disclosure_end = math.ceil(records[1]["end"]*fps)
    missing = not any(row.get("asin") == asin and row.get("depicts") == "exact_product"
                      and row["admission"]["status"] == "admissible" for row in entries)
    overlays, checks, layout = [], [], []
    inks, protected, occupied, shot_windows = {}, [], [], []
    bar = (left, bottom-2, right, bottom)

    for index, shot in enumerate(shots):
        scene = scene_index[shot["scene_id"]]
        if original := resolved.get(shot["shot_id"]):
            shot.update({field: original[field] for field in
                         ("rights", "probe", "badge", "attribution", "provenance")})
            snapshot = work / f'{shot["media_sha256"]}{original["path"].suffix}'
            if not snapshot.exists():
                shutil.copyfile(original["path"], snapshot)
            medialib.require(provenance.digest(snapshot) == shot["media_sha256"], "sha256_mismatch")
            shot["path"] = snapshot
        shot["role"] = scene["role"]
        shot["full_frame"] = True
        if shot["kind"] != "graphic":
            probe = shot["probe"]
            upscale = max(1080/probe["width"], 1920/probe["height"])
            medialib.require(shot["kind"] != "clip" or upscale <= LAYOUT["clip_upscale"],
                             f'clip_upscale:{shot["shot_id"]}:{upscale:.3f}')
            shot["upscale"] = upscale
            if shot["kind"] == "clip":
                shot["source_frames"] = montage.clip_frame_count(shot, ffmpeg=binary, threads=threads)
            _, bounds, _ = montage.focus_crop(shot, size, 3 if shot["kind"] == "photo" else 1)
            shot["projected_focus"] = bounds
        else:
            bounds = (0, 0, 0, 0)
        start = round(shot["start"]*fps)
        end = round(shot["end"]*fps)
        # Outgoing dressing remains in place for the blend. The incoming
        # labels start with the first fully visible frame of the new media.
        first_clear = round(shots[index-1]["end"]*fps) if index else start
        shot_windows.append((first_clear, end))
        protected.append((start, end, bounds))

    def layer(text, role, start, stop, scene_id, *, checkpoints="first"):
        if start >= stop:
            return
        cache_id = (text, role)
        if cache_id not in inks:
            path = work / f"ink-{len(inks)}.txt"
            slot = visual.SLOTS[role][0]
            band = height*LAYOUT["band"][role]
            virtual_height = band/(slot[3]-slot[1])
            inks[cache_id] = visual.ink_fit(
                binary, threads, font or visual.LATO / f"Lato-{visual.DISPLAY_FONTS[role]}.ttf",
                path, text, role, (left, -slot[1]*virtual_height, right, (1-slot[1])*virtual_height),
                scale=width/1080*LAYOUT["font_scale"].get(role, 1), max_lines=2)
        reference = inks[cache_id]
        x1, y1, x2, y2 = reference.box
        w, h = x2-x1+2*padding, y2-y1+2*padding
        active = []
        for a, b, focus in protected:
            if a >= stop or b <= start:
                continue
            first, last = max(a, start), min(b, stop)
            existing = [(max(lo, first), min(hi, last), focus_overlap(box, focus))
                        for lo, hi, box in occupied if lo < last and hi > first]
            baseline = max((sum(ratio for lo, hi, ratio in existing if lo <= frame < hi)
                            for frame, _, _ in existing), default=0.)
            active.append((focus, baseline+focus_overlap(bar, focus)))
        collisions = [box for a, b, box in occupied if a < stop and b > start]
        placements = []
        step = max(2, round(height/240))
        preferred = top + (bottom-top)*LAYOUT["position"][role]
        for y in range(top, bottom-h-2+1, step):
            for x in dict.fromkeys(((left+right-w)//2, left, right-w)):
                plate = (x, y, x+w, y+h)
                if x < left or x+w > right or any(intersection(plate, box) for box in collisions):
                    continue
                overlap = max((baseline+focus_overlap(plate, focus) for focus, baseline in active), default=0)
                if overlap <= .10:
                    placements.append((overlap, abs(y+h/2-preferred), abs(x+w/2-(left+right)/2), plate))
        medialib.require(placements, f"text_over_focus:{role}:{scene_id}:{w}x{h}:{active}:{collisions}")
        _, _, _, plate = min(placements)
        x, y = plate[:2]
        dx, dy = x+padding-x1, y+padding-y1
        ink = replace(reference, box=(x1+dx, y1+dy, x2+dx, y2+dy),
                      offset=(reference.offset[0]+dx, reference.offset[1]+dy), area=plate)
        enabling = f"gte(n,{start})*lt(n,{stop})"
        overlays.extend((f"drawbox=x={x}:y={y}:w={w}:h={h}:color={visual.PAPER}:t=fill:enable='{enabling}'",
                         ink.draw(enable=enabling)))
        occupied.append((start, stop, plate))
        if checkpoints == "all":
            checks.extend((frame, ink) for frame in sorted({start, (start+stop)//2, stop-1}))
        elif checkpoints == "first":
            checks.append((start, ink))
        layout.append(dict(ink.metrics(), scene_id=scene_id, enabled=enabling, plate=list(plate),
                           safe_margin=[ink.box[0]-left, ink.box[1]-top,
                                        right-ink.box[2], bottom-ink.box[3]]))

    for shot, (start, stop) in zip(shots, shot_windows):
        scene = scene_index[shot["scene_id"]]
        role = scene["role"]
        if start < disclosure_end or role == "cta":
            last = stop if role == "cta" else min(stop, disclosure_end)
            layer(storyboard.DISCLOSURE, "disclosure", start, last, shot["scene_id"])
        if role in {"product", "cta"}:
            layer(scene["approved_text"], role, start, stop, shot["scene_id"], checkpoints="all")
            if missing:
                layer("Média produit requis", "illustration", start, stop, shot["scene_id"],
                      checkpoints="all")
        if shot["badge"]:
            layer(shot["badge"], "illustration", start, stop, shot["scene_id"], checkpoints="all")

    sampled = set()
    for index, word in enumerate(words):
        first = math.ceil(word["start"]*fps-1e-8)
        last = math.ceil(word["end"]*fps-1e-8)
        if index+1 < len(words):
            last = min(last, math.ceil(words[index+1]["start"]*fps-1e-8))
        for shot, (start, stop) in zip(shots, shot_windows):
            scene_id = shot["scene_id"]
            if (first < stop and last > start and
                    scene_index[scene_id]["subtitles"]["style"] != "none"):
                sample = shot["shot_id"] not in sampled and last > first
                layer(word["word"], "subtitle", max(first, start), min(last, stop),
                      scene_id, checkpoints="first" if sample else "none")
                if sample:
                    sampled.add(shot["shot_id"])
    total = timeline[-1][1]
    occupied.append((0, total, bar))
    overlaps = []
    for shot, (start, stop, bounds) in zip(shots, protected):
        intervals = [(max(first, start), min(last, stop), focus_overlap(box, bounds))
                     for first, last, box in occupied if first < stop and last > start]
        overlap = max((sum(ratio for a, b, ratio in intervals if a <= frame < b)
                       for frame, _, _ in intervals), default=0.)
        medialib.require(overlap <= .10, f'text_over_focus:{shot["shot_id"]}:{overlap:.3f}')
        overlaps.append(dict(shot_id=shot["shot_id"], overlap_ratio=overlap))

    for shot in shots:
        shot["layout_boxes"] = occupied
        shot["progress_band"] = bar[1], bar[3]
    args, graph = montage.build_graph(shots, size, directory=work, ffmpeg=binary,
                                      threads=threads, platform=platform, decorate=False)
    bar_width = (right-left)//2*2
    progress_channels = zip("rgb", bytes.fromhex(visual.ACCENT[2:]), bytes.fromhex(visual.PAPER[2:]))
    fill = ":".join(f"{channel}='if(lte(X,W*(N+1)/{total}),{accent},{paper})'"
                    for channel, accent, paper in progress_channels)
    graph += (";[video]" + (",".join(overlays) or "null") + "[plate]"
              + f";color=c={visual.PAPER}:s={bar_width}x2:r={fps}:d={total/fps},"
                f"format=gbrp,geq={fill},format=yuv444p[progress];"
                f"[plate][progress]overlay=x={left}:y={bottom-2}:shortest=1[dressed]")
    voice.run(visual.ffmpeg_args(binary, threads) + args + visual.media_input(audio, threads) + [
        "-filter_complex", graph, "-map", "[dressed]", "-map", f"{len(shots)}:a:0",
        "-frames:v", str(timeline[-1][1]), "-c:v", "libx264", "-preset", "veryfast",
        "-crf", "19", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
        "-pix_fmt", "yuv420p", "-threads", str(threads), str(video),
    ], threads=threads)
    return shots, (layout, checks), overlaps, (0, 0, *size)


def decoded_coverage(video, shots, size, binary, threads):
    """Measure the largest continuous full-width band with a majority of media pixels."""
    width, height = size
    # Evaluate every row on a 120-column RGB sample to limit decode output size.
    columns = LAYOUT["coverage"]["sample_columns"]
    frames = [math.floor(sum(montage.exclusive_window(shots, i))*visual.FPS/2)
              for i in range(len(shots))]
    select = "+".join(f"eq(n,{frame})" for frame in frames)
    raw = subprocess.run(visual.ffmpeg_args(binary, threads) + visual.media_input(video, threads) + [
        "-vf", f"select='{select}',format=rgb24,scale={columns}:{height}:flags=neighbor",
        "-an", "-fps_mode", "passthrough", "-threads", str(threads), "-f", "rawvideo", "-",
    ], capture_output=True, check=True, timeout=120).stdout
    stride = columns*3
    medialib.require(len(raw) == stride*height*len(shots), "coverage_frames_missing")
    paper = bytes.fromhex(visual.PAPER[2:])
    result = []
    for index, (shot, frame) in enumerate(zip(shots, frames)):
        start = index*stride*height
        longest = run = origin = top = 0
        masked = [(x1*columns//width, y1, math.ceil(x2*columns/width), y2)
                  for a, b, (x1, y1, x2, y2) in shot.get("layout_boxes", ()) if a <= frame < b]
        covered = []
        for y in range(height):
            row = raw[start+y*stride:start+(y+1)*stride]
            excluded = [(a, b) for a, y1, b, y2 in masked if y1 <= y < y2]
            samples = [x for x in range(columns) if not any(a <= x < b for a, b in excluded)]
            media = sum(any(abs(channel-reference) > LAYOUT["coverage"]["paper_tolerance"] for channel, reference in
                            zip(row[x*3:x*3+3], paper)) for x in samples)
            covered.append(bool(samples) and media >= len(samples)*LAYOUT["coverage"]["min_row_share"])

        # The 2 px progress rule and its chroma edge span almost the whole
        # sampled width. Classify these rows only from their two neighbors.
        if band := shot.get("progress_band"):
            guard = LAYOUT["coverage"]["progress_guard"]
            first, last = band[0]-guard, band[1]+guard
            if 0 < first < last < height and covered[first-1] and covered[last]:
                covered[first:last] = [True]*(last-first)
        for y, present in enumerate(covered):
            if present:
                if not run:
                    origin = y
                run += 1
                if run > longest:
                    longest, top = run, origin
            else:
                run = 0
        result.append(dict(shot_id=shot["shot_id"], frame=frame, top=top,
                           height=longest, fraction=longest/height))
    return result


def inspect(shots, overlaps, checks, video, words, sources, binary, threads, stage):
    _, entries, _, asin = sources
    sheet = montage.contact_sheet(video, shots, video.with_name("contact.png"), ffmpeg=binary, threads=threads)
    sheet["path"] = "contact.png"
    motion = montage.shot_motion(video, shots, ffmpeg=binary, threads=threads, area=stage)
    result = montage.montage_manifest(
        shots, motion=motion, text_overlap=overlaps, sheet=sheet, commercial=None,
        truncation={name: not any(row["role"] == role for row in checks)
                    for name, role in (("title", "product"), ("cta", "cta"))},
    )
    result["attributions"] = list(dict.fromkeys(s["attribution"] for s in shots if s.get("attribution")))
    for cut in result["qa"]["cuts"]:
        cut["mid_word"] = any(w["start"] < cut["time"] < w["end"]-1e-8 for w in words)
    technical = result["qa"]
    technical["full_frame"] = decoded_coverage(video, shots, stage[2:], binary, threads)
    for row, shot in zip(result["shots"], shots):
        row.update(upscale=shot.get("upscale"), projected_focus=shot.get("projected_focus"))
        if "source_frames" in shot:
            row["source_frames"] = shot["source_frames"]
    technical["ok"] = (
        all(row["fraction"] >= .85 for row in technical["full_frame"])
        and not any("merged_shots" in s["cut_snap"] for s in shots)
        and
        not any(technical["truncation"].values())
        and not technical["unauthorized_media"]
        and not any(row["mid_word"] or row["offset_to_word_gap"] > .25 + 1e-8
                    for row in technical["cuts"])
        and not any(row["static"] and shot["duration"] > 1.2
                    for shot, row in zip(shots, motion))
    )
    if not technical["ok"]:
        details = dict(
            insufficient_coverage=[row for row in technical["full_frame"] if row["fraction"] < .85],
            merged=[s["cut_snap"] for s in shots if "merged_shots" in s["cut_snap"]],
            cuts=[row for row in technical["cuts"]
                  if row["mid_word"] or row["offset_to_word_gap"] > .25 + 1e-8],
            static=[row for shot, row in zip(shots, motion) if row["static"] and shot["duration"] > 1.2],
            truncation=technical["truncation"], unauthorized=technical["unauthorized_media"],
        )
        raise medialib.MediaRefusal(f"montage_decoded_qa:{json.dumps(details, ensure_ascii=False)}")
    result["commercial"] = commercial.commercial_status({"montage": result}, entries, asin)
    return result
