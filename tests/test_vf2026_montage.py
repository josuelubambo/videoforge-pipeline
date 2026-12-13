import os
from pathlib import Path
import tempfile
import unittest

from twpipe.videoforge import medialib, montage, visual, voice
from tests.test_vf2026_medialib import FFMPEG, generate


def shot(identifier, kind="graphic", weight=1/3, transition="cut", duration=0, motion="none"):
    return dict(shot_id=identifier, media_sha256=None if kind == "graphic" else identifier*64,
                kind=kind, depicts="graphic" if kind == "graphic" else "ambiance", asin=None,
                source_in=0 if kind == "clip" else None, source_out=2 if kind == "clip" else None,
                weight=weight, motion=motion, focus=dict(x=.5, y=.5, w=.6, h=.5),
                transition=dict(type=transition, duration=duration), audio_segment="n1", cue=None,
                badge=None if kind == "graphic" else "Ambiance")


class PlanTests(unittest.TestCase):
    def test_snap_prefer_cue_and_account_for_overlap(self):
        scene = dict(scene_id="s1", shots=[shot("a"), shot("b", transition="fade", duration=.2),
                                           shot("c")])
        scene["shots"][1]["cue"] = "Steak"
        words = [dict(word="An", start=.2, end=1.24), dict(word="steak", start=1.45, end=2.41),
                 dict(word="probe", start=2.71, end=3.7)]
        shots = montage.plan_shots([scene], [(0, 3.9)], words)
        self.assertEqual(len(shots), 3)
        self.assertGreater(shots[1]["start"], 1.35)
        for s in shots[1:]:
            t = s["start"]
            self.assertFalse(any(w["start"] < t < w["end"] for w in words))
            self.assertLessEqual(abs(s["cut_snap"]["offset"]), .25)
        self.assertTrue(all(s["duration"] >= 1 for s in shots))
        self.assertAlmostEqual(sum(s["duration"] for s in shots)-.2, 3.9)

    def test_full_frame_uses_the_silence_immediately_before_an_internal_cue(self):
        scene = dict(scene_id="s1", shots=[shot("a", weight=.35), shot("b", weight=.65)])
        scene["shots"][1]["cue"] = "Instant"
        words = [dict(word="Alpha", start=1.1, end=1.35),
                 dict(word="Grillers", start=1.6, end=1.98),
                 dict(word="Instant", start=2.10, end=2.30)]
        first, second = montage.plan_shots([scene], [(0, 3.4)], words, align_internal_cues=True)
        self.assertLess(second["start"], 2.10)
        self.assertGreaterEqual(second["start"], 1.98)
        self.assertEqual(first["end"], second["start"])
        self.assertEqual(second["cut_snap"]["cue"], "Instant")
        self.assertAlmostEqual(second["cut_snap"]["weighted_target"], 1.19)

    def test_backtracks_to_keep_a_feasible_plan(self):
        scene = dict(scene_id="s1", shots=[shot("a", weight=.4),
                                           shot("b", weight=.9/3.5),
                                           shot("c", weight=1-.4-.9/3.5)])
        words = [dict(start=a, end=b) for a, b in ((.1, 1.19), (1.23, 1.39),
                                                   (1.43, 2.25), (2.35, 3.4))]
        shots = montage.plan_shots([scene], [(0, 3.5)], words)
        self.assertEqual([s["shot_id"] for s in shots], ["a", "b", "c"])
        self.assertAlmostEqual(shots[1]["start"], 1.2)

    def test_merge_short_plan_and_unsnappable_boundary(self):
        scene = dict(scene_id="s1", shots=[shot("a", weight=.1), shot("b", weight=.9)])
        result = montage.plan_shots([scene], [(0, 2)], [])
        self.assertEqual(result[0]["cut_snap"]["merged_shots"], ["b"])
        self.assertEqual(result[0]["end"], 2)
        scene["shots"] = [shot("a", weight=1)]
        with self.assertRaisesRegex(ValueError, "scene_cut_no_word_gap"):
            montage.plan_shots([scene, {**scene, "scene_id": "s2"}], [(0, 2), (2, 4)],
                               [dict(start=1.6, end=2.4)])


@unittest.skipUnless(FFMPEG and os.environ.get("VIDEOFORGE_LIMITED_RUN"), "limited local FFmpeg")
class DecodeTests(unittest.TestCase):
    def test_three_shot_timeline_contact_sheet_and_motion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clip, photo = root/"a.mp4", root/"b.png"
            generate("testsrc2=s=270x480:r=30:d=2.2", clip, "-c:v", "libx264")
            generate("gradients=s=600x1000:c0=white:c1=black:x0=100:y0=80:x1=510:y1=910:seed=42",
                     photo, "-vf", "drawbox=x=117:y=180:w=155:h=660:color=black:t=fill:"
                     "replace=1,drawbox=x=300:y=210:w=170:h=620:color=white:t=fill:replace=1",
                     "-frames:v", "1")
            scene = dict(scene_id="s1", shots=[shot("a", "clip"), shot("b", "photo", transition="fadeblack",
                                                                  duration=.2, motion="push_in"),
                                               shot("c")])
            shots = montage.plan_shots([scene], [(0, 3.9)], [])
            for entry, path in zip(shots, (clip, photo)):
                entry.update(path=path, probe=medialib.probe(path, entry["kind"],
                                                              ffmpeg=FFMPEG, threads=2),
                             rights={"status": "admissible"})
            shots[0]["disclosure"] = "Disclosure: This demo contains partner links."
            shots[0]["text"] = "A compact test title"
            report = []
            args, graph = montage.build_graph(shots, (270, 480), directory=root,
                                              ffmpeg=FFMPEG, threads=2, overlap_report=report)
            self.assertIn("xfade=transition=fadeblack", graph)
            self.assertIn("enable='gte(n,39)*lt(n,78)'", graph)
            video = root/"test.mp4"
            voice.run(visual.ffmpeg_args(FFMPEG, 2) + args + [
                "-filter_complex", graph, "-map", "[video]", "-an", "-c:v", "libx264",
                "-threads", "2", video], threads=2)
            info = medialib.probe(video, "clip", ffmpeg=FFMPEG, threads=2)
            self.assertEqual((info["width"], info["height"]), (270, 480))
            self.assertAlmostEqual(info["duration"], 3.9, delta=1/30)
            sheet = montage.contact_sheet(video, shots, root/"contact.png", ffmpeg=FFMPEG, threads=2)
            self.assertEqual([f["shot_id"] for f in sheet["frames"]], ["a", "b", "c"])
            grid = medialib.probe(sheet["path"], "photo", ffmpeg=FFMPEG, threads=2)
            self.assertEqual((grid["width"], grid["height"]), (672, 240))
            motion = montage.shot_motion(video, shots, ffmpeg=FFMPEG, threads=2)
            self.assertEqual([m["static"] for m in motion], [False, False, True], motion)

            manifest = montage.montage_manifest(shots, motion=motion, text_overlap=report,
                                               truncation={"title": False, "cta": False},
                                               sheet=sheet, commercial={"status": "BLOCKED"})
            self.assertEqual(manifest["counts"]["distinct_media"], 2)
            self.assertNotIn("path", manifest["shots"][0])
