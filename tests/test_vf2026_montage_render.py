import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests.test_vf2026_medialib import FFMPEG, fixture, generate
from tests.test_vf2026_montage import shot
from twpipe.videoforge import medialib, montage_render, storyboard, storyboard_render, visual


@unittest.skipUnless(FFMPEG and os.environ.get("VIDEOFORGE_LIMITED_RUN"), "limited local FFmpeg")
class MontageRenderTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        refusals = self.root / "refusals.json"
        refusals.write_text("[]")
        self.library = medialib.MediaLibrary(self.root / "library", refusals=refusals,
                                             ffmpeg=FFMPEG, threads=2)
        self.photo = self.root / "test.jpg"
        generate("testsrc2=s=1920x1080", self.photo, "-frames:v", "1")
        self.rights = self.photo.with_name("rights.json")
        self.row = fixture(self.photo, "photo")
        self.rights.write_text(json.dumps(self.row))
        self.spec = shot("test-shot", "photo", weight=1, motion="push_in")
        self.spec.update(media_sha256=self.row["sha256"], focus=dict(x=.5, y=.5, w=.24, h=.3))
        scene = dict(scene_id="test-scene", shots=[self.spec], role="product", approved_text="Test",
                     narration={"segment_id": "n1"}, subtitles={"style": "none"})
        self.document = dict(purpose="technical_demo", product={"asin": "B000000001"}, scenes=[scene])

    def sources(self):
        return montage_render.inputs(self.document, "shorts", FFMPEG, 2, library=self.library)

    def test_montage_encodes_tiny_storyboard(self):
        self.library.import_media(self.photo)
        audio = self.root / "audio.wav"
        generate("sine=duration=2", audio)
        output = self.root / "video.mp4"
        size = (270, 480)
        shots, (_, checks), overlaps, stage = montage_render.encode(
            self.document, [(0, 60)], [], [{"end": .5}, {"end": 1}], self.sources(),
            audio, output, self.root, size, visual.safe_area("shorts", size),
            "shorts", FFMPEG, 2, None)
        info = medialib.probe(output, "clip", ffmpeg=FFMPEG, threads=2)
        self.assertEqual((info["width"], info["height"], info["fps"]), (270, 480, 30))
        self.assertEqual(shots[0]["rights"]["status"], "admissible")
        self.assertEqual(overlaps[0]["overlap_ratio"], 0)
        self.assertEqual(len(stage), 4)
        for frame, ink in checks:
            visual.decoded_ink(FFMPEG, 2, size, output, frame, ink)

    def test_refused_media_stops_before_encoding(self):
        self.row["verification"]["status"] = "refused"
        self.rights.write_text(json.dumps(self.row))
        self.library.import_media(self.photo)
        with self.assertRaisesRegex(medialib.MediaRefusal, "verification_not_admissible"):
            self.sources()

    def test_rights_change_invalidates_cache_identity(self):
        self.library.import_media(self.photo)
        initial = storyboard_render.json_digest(self.sources()[2])
        self.row["license"]["quote"] = "Updated evidence"
        self.rights.write_text(json.dumps(self.row))
        self.assertNotEqual(initial, storyboard_render.json_digest(self.sources()[2]))

    def test_enabled_montage_keeps_v1_path(self):
        root = montage_render.ROOT
        self.enterContext(patch.object(storyboard_render, "EXPERIMENTS", self.root))
        output = self.root / "v1-test"
        pilot = root / "tests/fixtures/pilots/pilote-1-simple.json"
        context = {"guide_text": (root / "tests/fixtures/vf2026/guides/acme-timer.txt").read_text()}
        options = dict(execute=False, binary=None, python=None, models=None, threads=2,
                       font=None, quality="preview", platform="shorts")
        with patch.dict(os.environ, {"VIDEOFORGE_MONTAGE_ENABLED": "0"}):
            before = storyboard_render.render(pilot, output, context, **options)
        with patch.dict(os.environ, {"VIDEOFORGE_MONTAGE_ENABLED": "1"}), patch.object(
            montage_render, "select_voice", side_effect=AssertionError("unexpected montage")
        ):
            self.assertEqual(before, storyboard_render.render(
                pilot, output, context, **options))
        self.assertEqual(before["validation"]["decision"], "accept")
