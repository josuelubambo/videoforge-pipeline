"""Geometry, real FFmpeg glyph verification and freeze detection."""
import os
from pathlib import Path
import tempfile
import unittest

from twpipe.videoforge import compose, visual, voice

FFMPEG = os.environ.get("TWPIPE_FFMPEG")
ROOT = Path(__file__).resolve().parents[1]


class GeometryTests(unittest.TestCase):
    def test_platform_safe_zone_is_configurable(self):
        self.assertEqual(visual.safe_area("shorts", (540, 960)), (33, 87, 469, 796))
        self.assertEqual(visual.safe_area("custom", (540, 960), [.1, .1, .9, .9]),
                         (54, 96, 486, 864))
        with self.assertRaisesRegex(ValueError, "platform_safe_zone"):
            visual.safe_area("bad", (540, 960), [0, 0, 1.01, 1])

    def test_contain_cover_pan_zoom_are_bounded(self):
        media = {"kind": "photo", "crop": {"mode": "contain", "safe_zone": {
            "x": .1, "y": .1, "width": .8, "height": .8}},
            "motion": {"type": "zoom", "params": {
                "from_scale": 1, "to_scale": 1.1, "anchor_x": .5, "anchor_y": .5}}}
        graph = visual.media_graph(media, (540, 960), 30)
        self.assertIn("force_original_aspect_ratio=decrease", graph)
        self.assertIn("zoompan", graph)
        self.assertIn("on/29", graph)
        self.assertIn("pad=540:960:54:96", graph)
        media["crop"]["mode"] = "cover"
        media["motion"] = {"type": "pan", "params": {
            "from_x": 0, "to_x": 1, "from_y": 0, "to_y": 0}}
        graph = visual.media_graph(media, (540, 960), 30)
        self.assertIn("force_original_aspect_ratio=increase", graph)
        self.assertIn("crop=432:768", graph)


@unittest.skipUnless(FFMPEG and os.environ.get("VIDEOFORGE_LIMITED_RUN"), "local limited FFmpeg required")
class DecodeTests(unittest.TestCase):
    def test_full_1306_name_survives_and_an_occluded_name_fails(self):
        size = (1080, 1920)
        safe = visual.safe_area("shorts", size)
        title = "Acme Precision Precision Timer Digital – Instant Read Food Thermometer"
        with tempfile.TemporaryDirectory() as path:
            directory = Path(path)
            ink = visual.ink_fit(FFMPEG, 4, compose.resolve_font(), directory / "card.txt",
                                 title, "product", safe, scale=1)
            self.assertEqual(ink.text, title)
            self.assertGreaterEqual(ink.size, 36)
            self.assertTrue(all(margin > 0 for margin in ink.metrics()["slot_margin"]))
            valid = directory / "valid.mp4"
            report = visual.render_scene(FFMPEG, 4, size, {"media": None}, 30,
                                         [(ink, None)], valid)
            self.assertTrue(report["intentional_static"])
            self.assertTrue(report["freeze_starts"])
            measured = visual.decoded_ink(FFMPEG, 4, size, valid, 4, ink)
            self.assertGreaterEqual(measured["visible_pixels"]/measured["reference_pixels"], .98)
            # A stripe can hide the ink or mimic a filled-in glyph mask.
            x1, _, x2, y2 = ink.box
            for color in ("0xF7F3EC", "black"):
                broken = directory / f"occluded-{color}.mp4"
                voice.run(visual.ffmpeg_args(FFMPEG, 4) + visual.media_input(valid, 4) + [
                    "-vf", f"drawbox=x={x1}:y={y2-42}:w={x2-x1}:h=20:color={color}:t=fill",
                    "-c:v", "libx264", "-threads", "4", str(broken)
                ])
                with self.assertRaisesRegex(ValueError, "text_pixels_missing:product"):
                    visual.decoded_ink(FFMPEG, 4, size, broken, 4, ink)

    def test_product_and_cta_move_behind_fixed_ink(self):
        size = (540, 960)
        safe = visual.safe_area("shorts", size)
        with tempfile.TemporaryDirectory() as path:
            directory = Path(path)
            for role, title in (("product", "Acme Precision"), ("cta", "Full guide in bio.")):
                with self.subTest(role=role):
                    ink = visual.ink_fit(FFMPEG, 4, compose.resolve_font(),
                                         directory / f"{role}.txt", title, role, safe, scale=.5)
                    video = directory / f"{role}.mp4"
                    report = visual.render_scene(
                        FFMPEG, 4, size, {"media": None, "role": role}, 66,
                        [(ink, None)], video, editorial=(safe, role, 0, 0, 1),
                    )
                    self.assertFalse(report["intentional_static"])
                    self.assertEqual(report["freeze_starts"], [])
                    for frame in (0, 30, 65):
                        visual.decoded_ink(FFMPEG, 4, size, video, frame, ink)

    def test_minimum_size_refuses_overflow(self):
        with tempfile.TemporaryDirectory() as path:
            with self.assertRaisesRegex(ValueError, "text_overflow:hook"):
                visual.ink_fit(FFMPEG, 4, compose.resolve_font(), Path(path) / "card.txt",
                               "W"*90, "hook", (33, 87, 469, 796), scale=.5)

    def test_real_zoom_and_cover_with_authorized_snapshot(self):
        size = (540, 960)
        with tempfile.TemporaryDirectory() as path:
            directory = Path(path)
            asset = directory / "pattern.png"
            voice.run(visual.ffmpeg_args(FFMPEG, 4) + [
                "-f", "lavfi", "-i", "testsrc2=s=320x200", "-frames:v", "1",
                "-threads", "4", str(asset)
            ])
            item = {"kind": "photo", "crop": {"mode": "cover", "safe_zone": {
                "x": .1, "y": .1, "width": .8, "height": .8}},
                "motion": {"type": "zoom", "params": {
                    "from_scale": 1, "to_scale": 1.3, "anchor_x": .5, "anchor_y": .5}}}
            result = visual.render_scene(FFMPEG, 4, size, {"media": item}, 30, [],
                                         directory / "zoom.mp4", snapshot=asset)
            self.assertEqual(result, {"encoded_frames": 30, "intentional_static": False,
                                      "freeze_starts": []})
