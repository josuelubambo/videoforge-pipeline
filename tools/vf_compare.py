"""Measure and compare VIDEOFORGE MP4 files.

Stdlib plus the local FFmpeg binary. Reads each video's sibling manifest.json
for voice rows, a disclosure flag, and title-fit metrics when those keys exist.
Disclosure on frame 0 is decided from the manifest flag and from subtitles.ass.
This tool does not OCR pixels. The contact sheet is the decoded-frame record.

Example:
  python3 tools/vf_compare.py --out output/compare \\
    /path/to/pilot-renders
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


FFMPEG_DEFAULT = os.environ.get("TWPIPE_FFMPEG") or shutil.which("ffmpeg") or "ffmpeg"
DISCLOSURE = "Disclosure: This demo contains partner links."
TITLE_KEYS = {
    "title_fit",
    "text_overflow",
    "name_fontsize",
    "fontsize",
    "title_metrics",
    "glyph_box",
    "card_fit",
    "fit_fontsize",
}
DISCLOSURE_FLAG_KEYS = {
    "disclosure_on_frame0",
    "disclosure_frame0",
    "disclosure_first_frame",
}
FREEZE_FILTER = "freezedetect=n=-60dB:d=1"
BLACK_FILTER = "blackdetect=d=0.1:pix_th=0.10"
LOUD_FILTER = "ebur128=peak=true"


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Measure and compare MP4 shorts.")
    parser.add_argument("inputs", nargs="+", help="MP4 files or directories of pilot folders")
    parser.add_argument("--out", required=True, help="Directory for JSON, Markdown, and the contact sheet")
    parser.add_argument("--ffmpeg", default=FFMPEG_DEFAULT)
    parser.add_argument("--tsv", default="", help="Optional mesures-videos.tsv to place beside the new measures")
    return parser.parse_args(argv)


def discover(inputs):
    found = []
    for raw in inputs:
        path = Path(raw)
        if path.is_dir():
            if (path / "video.mp4").is_file():
                found.append(path / "video.mp4")
            else:
                for child in sorted(path.iterdir()):
                    video = child / "video.mp4"
                    if child.is_dir() and video.is_file():
                        found.append(video)
        elif path.is_file():
            found.append(path)
    return found


def run_ffmpeg(ffmpeg, args, timeout):
    completed = subprocess.run(
        [ffmpeg, *args],
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return completed.returncode, completed.stdout, completed.stderr


def probe_banner(ffmpeg, video):
    code, _stdout, stderr = run_ffmpeg(
        ffmpeg,
        ["-hide_banner", "-i", str(video)],
        timeout=30,
    )
    duration = re.search(
        r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)",
        stderr,
    )
    size = re.search(r"([0-9]{3,5})x([0-9]{3,5})", stderr)
    fps = re.search(r"([0-9]+(?:\.[0-9]+)?)\s+fps", stderr)
    seconds = None
    if duration:
        hours, minutes, sec = duration.groups()
        seconds = int(hours) * 3600 + int(minutes) * 60 + float(sec)
    return {
        "ffmpeg_probe_code": code,
        "duration_s": seconds,
        "width": int(size.group(1)) if size else None,
        "height": int(size.group(2)) if size else None,
        "fps": float(fps.group(1)) if fps else None,
    }


def last_float(pattern, text):
    found = re.findall(pattern, text)
    if not found:
        return None
    return float(found[-1])


def measure_signals(ffmpeg, video):
    code, _stdout, stderr = run_ffmpeg(
        ffmpeg,
        [
            "-hide_banner",
            "-nostats",
            "-i",
            str(video),
            "-vf",
            FREEZE_FILTER + "," + BLACK_FILTER,
            "-af",
            LOUD_FILTER,
            "-f",
            "null",
            "-",
        ],
        timeout=180,
    )
    return {
        "ffmpeg_measure_code": code,
        "integrated_lufs": last_float(r"I:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*LUFS", stderr),
        "lra_lu": last_float(r"LRA:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*LU\b", stderr),
        "true_peak_dbfs": last_float(r"Peak:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*dBFS", stderr),
        "freeze_count": len(re.findall(r"freeze_start:", stderr)),
        "black_count": len(re.findall(r"black_start:", stderr)),
        "freeze_filter": FREEZE_FILTER,
        "black_filter": BLACK_FILTER,
        "loudness_filter": LOUD_FILTER,
        "log_tail": "\n".join(stderr.splitlines()[-25:]),
    }


def walk_keys(value, wanted, found):
    if isinstance(value, dict):
        for key, item in value.items():
            if key in wanted:
                found.append({"key": key, "value": item})
            walk_keys(item, wanted, found)
    elif isinstance(value, list):
        for item in value:
            walk_keys(item, wanted, found)


def load_json(path):
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def ass_time_to_seconds(stamp):
    match = re.fullmatch(r"(\d+):(\d+):(\d+(?:\.\d+)?)", stamp.strip())
    if not match:
        return None
    hours, minutes, sec = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(sec)


def disclosure_from_ass(path):
    if not path.is_file():
        return {
            "ass_present": False,
            "sentence_in_ass": False,
            "earliest_start_s": None,
            "on_frame0": False,
        }
    text = path.read_text(encoding="utf-8", errors="replace")
    earliest = None
    sentence_found = False
    window = []
    for line in text.splitlines():
        if not line.startswith("Dialogue:"):
            continue
        parts = line.split(",", 9)
        if len(parts) < 10:
            continue
        start = ass_time_to_seconds(parts[1])
        plain = re.sub(r"\{[^}]*\}", "", parts[9]).replace("\\N", " ").strip()
        window.append(plain)
        if DISCLOSURE in plain or DISCLOSURE in " ".join(window):
            sentence_found = True
            if start is not None and (earliest is None or start < earliest):
                earliest = start
    on_frame0 = earliest is not None and earliest <= 0.05
    return {
        "ass_present": True,
        "sentence_in_ass": sentence_found or DISCLOSURE in re.sub(r"\{[^}]*\}", "", text),
        "earliest_start_s": earliest,
        "on_frame0": on_frame0,
    }


def disclosure_from_manifest(manifest):
    if not isinstance(manifest, dict):
        return {"flag": None, "matches": []}
    matches = []
    walk_keys(manifest, DISCLOSURE_FLAG_KEYS, matches)
    flag = None
    for item in matches:
        if isinstance(item["value"], bool):
            flag = item["value"]
            break
    return {"flag": flag, "matches": matches}


def title_fit(manifest):
    if not isinstance(manifest, dict):
        return None
    matches = []
    walk_keys(manifest, TITLE_KEYS, matches)
    if not matches:
        return None
    return matches


def voice_report(manifest):
    voices = []
    if isinstance(manifest, dict) and isinstance(manifest.get("voices"), list):
        voices = manifest["voices"]
    ids = []
    engines = []
    for row in voices:
        if not isinstance(row, dict):
            continue
        voice_id = row.get("effective_voice") or row.get("voice")
        if voice_id and voice_id not in ids:
            ids.append(voice_id)
        engine = row.get("engine")
        if engine and engine not in engines:
            engines.append(engine)
    return {
        "voice_rows": len(voices),
        "distinct_voice_ids": ids,
        "distinct_voice_count": len(ids),
        "engines": engines,
    }


def load_tsv(path):
    if not path:
        return {}
    file = Path(path)
    if not file.is_file():
        return {}
    rows = {}
    lines = file.read_text(encoding="utf-8").splitlines()
    if not lines:
        return {}
    header = lines[0].split("\t")
    for line in lines[1:]:
        if not line.strip():
            continue
        cells = line.split("\t")
        record = dict(zip(header, cells))
        rows[cells[0]] = record
    return rows


def reference_for(video, table):
    suffix = None
    parts = video.parts
    if len(parts) >= 2:
        suffix = parts[-2] + "/" + parts[-1]
    for key, row in table.items():
        if suffix and key.endswith(suffix):
            return {"path": key, "row": row}
    return None


def extract_frame(ffmpeg, video, seconds, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    code, _stdout, stderr = run_ffmpeg(
        ffmpeg,
        [
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(video),
            "-ss",
            f"{seconds:.3f}",
            "-frames:v",
            "1",
            str(dest),
        ],
        timeout=60,
    )
    return code == 0 and dest.is_file(), stderr.strip()


def build_sheet(ffmpeg, frames, dest):
    if len(frames) < 1:
        return False, "no frames"
    args = ["-hide_banner", "-loglevel", "error", "-y"]
    for frame in frames:
        args.extend(["-i", str(frame)])
    filters = []
    labels = []
    for index in range(len(frames)):
        label = f"s{index}"
        filters.append(f"[{index}:v]scale=120:214,setsar=1[{label}]")
        labels.append(f"[{label}]")
    filters.append("".join(labels) + f"hstack=inputs={len(frames)}[out]")
    args.extend(
        [
            "-filter_complex",
            ";".join(filters),
            "-map",
            "[out]",
            str(dest),
        ]
    )
    code, _stdout, stderr = run_ffmpeg(ffmpeg, args, timeout=60)
    return code == 0 and dest.is_file(), stderr.strip()


def measure_one(ffmpeg, video, tsv_rows, frame_dir):
    folder = video.parent
    manifest = load_json(folder / "manifest.json")
    banner = probe_banner(ffmpeg, video)
    signals = measure_signals(ffmpeg, video)
    ass = disclosure_from_ass(folder / "subtitles.ass")
    manifest_disclosure = disclosure_from_manifest(manifest)
    if manifest_disclosure["flag"] is not None:
        on_frame0 = bool(manifest_disclosure["flag"])
        method = "manifest_flag"
    else:
        on_frame0 = bool(ass["on_frame0"])
        method = "subtitles_ass"
    slug = folder.name
    frame0 = frame_dir / f"{slug}-t0.png"
    mid = frame_dir / f"{slug}-mid.png"
    ok0, err0 = extract_frame(ffmpeg, video, 0, frame0)
    mid_s = (banner["duration_s"] or 0) / 2
    okm, errm = extract_frame(ffmpeg, video, mid_s, mid)
    voices = voice_report(manifest)
    fit = title_fit(manifest)
    return {
        "id": slug,
        "video": str(video),
        "duration_s": banner["duration_s"],
        "width": banner["width"],
        "height": banner["height"],
        "fps": banner["fps"],
        "integrated_lufs": signals["integrated_lufs"],
        "lra_lu": signals["lra_lu"],
        "true_peak_dbfs": signals["true_peak_dbfs"],
        "freeze_count": signals["freeze_count"],
        "black_count": signals["black_count"],
        "filters": {
            "freeze": signals["freeze_filter"],
            "black": signals["black_filter"],
            "loudness": signals["loudness_filter"],
        },
        "voices": voices,
        "disclosure_frame0": {
            "present": on_frame0,
            "method": method,
            "manifest_flag": manifest_disclosure["flag"],
            "ass": ass,
            "frame0_png": str(frame0) if ok0 else None,
            "frame0_error": err0 if not ok0 else "",
        },
        "title_fit": fit,
        "reference_tsv": reference_for(video, tsv_rows),
        "frames": {
            "t0": str(frame0) if ok0 else None,
            "mid": str(mid) if okm else None,
            "mid_error": errm if not okm else "",
        },
        "errors": {
            "probe_code": banner["ffmpeg_probe_code"],
            "measure_code": signals["ffmpeg_measure_code"],
            "log_tail": signals["log_tail"],
        },
    }


def markdown_table(rows):
    header = (
        "| id | durée s | résolution | i/s | LUFS I | LRA | crête dBFS | gels | noirs | "
        "voix (lignes) | voix distinctes | divulgation image 0 | ajustement titres |"
    )
    sep = "|" + " --- |" * 13
    lines = [
        "# Comparaison VIDEOFORGE",
        "",
        "Sonie EBU R128 (`ebur128=peak=true`). Gels : `freezedetect` n=-60dB, d=1 s. "
        "Noirs : `blackdetect` d=0,1 s, pix_th=0,10. "
        "La divulgation à l'image 0 vient du drapeau de manifeste, sinon des sous-titres ASS. "
        "Pas d'OCR. `title_fit` reste nul quand le manifeste ne fournit pas de métrique d'ajustement.",
        "",
        header,
        sep,
    ]
    for row in rows:
        voices = row["voices"]
        distinct = ", ".join(voices["distinct_voice_ids"]) or "—"
        fit = "oui" if row["title_fit"] else "non fourni"
        disclosure = "oui" if row["disclosure_frame0"]["present"] else "non"
        resolution = f"{row['width']}x{row['height']}"
        lines.append(
            "| {id} | {duration} | {resolution} | {fps} | {lufs} | {lra} | {peak} | "
            "{freeze} | {black} | {rows} | {distinct} | {disclosure} | {fit} |".format(
                id=row["id"],
                duration=fmt(row["duration_s"]),
                resolution=resolution,
                fps=fmt(row["fps"]),
                lufs=fmt(row["integrated_lufs"]),
                lra=fmt(row["lra_lu"]),
                peak=fmt(row["true_peak_dbfs"]),
                freeze=row["freeze_count"],
                black=row["black_count"],
                rows=voices["voice_rows"],
                distinct=distinct,
                disclosure=disclosure,
                fit=fit,
            )
        )
    lines.append("")
    return "\n".join(lines)


def fmt(value):
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.2f}"
    return str(value)


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    ffmpeg = args.ffmpeg
    if not Path(ffmpeg).is_file():
        print(f"ffmpeg introuvable: {ffmpeg}", file=sys.stderr)
        return 1
    videos = discover(args.inputs)
    if not videos:
        print("aucune video.mp4", file=sys.stderr)
        return 1
    out = Path(args.out)
    frame_dir = out / "frames"
    out.mkdir(parents=True, exist_ok=True)
    tsv_rows = load_tsv(args.tsv)
    rows = [measure_one(ffmpeg, video, tsv_rows, frame_dir) for video in videos]
    frame0s = [Path(row["frames"]["t0"]) for row in rows if row["frames"]["t0"]]
    sheet = out / "planche-t0.png"
    sheet_ok, sheet_err = build_sheet(ffmpeg, frame0s, sheet)
    mids = [Path(row["frames"]["mid"]) for row in rows if row["frames"]["mid"]]
    sheet_mid = out / "planche-mid.png"
    mid_ok, mid_err = build_sheet(ffmpeg, mids, sheet_mid)
    payload = {
        "ffmpeg": ffmpeg,
        "disclosure_sentence": DISCLOSURE,
        "contact_sheets": {
            "t0": str(sheet) if sheet_ok else None,
            "t0_error": sheet_err if not sheet_ok else "",
            "mid": str(sheet_mid) if mid_ok else None,
            "mid_error": mid_err if not mid_ok else "",
        },
        "videos": rows,
    }
    (out / "compare.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (out / "compare.md").write_text(markdown_table(rows), encoding="utf-8")
    print(out / "compare.md")
    print(out / "compare.json")
    if sheet_ok:
        print(sheet)
    failed = [
        row["id"]
        for row in rows
        if row["duration_s"] is None or row["errors"]["measure_code"] not in (0, None)
    ]
    return 1 if failed or not sheet_ok else 0


if __name__ == "__main__":
    raise SystemExit(main())
