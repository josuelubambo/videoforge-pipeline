import json
import unittest

from twpipe.flow import build_draft
from twpipe.videoforge import (
    EditStage, ExportStage, ScriptStage, VisualsStage, VoiceStage,
)
from twpipe.videoforge.plan import build_plan


class VideoForgeTests(unittest.TestCase):
    def test_json_plan_from_html(self):
        plan = build_plan({
            "slug": "lamps", "title": "Lamps",
            "html": build_draft("Lamps", []),
        })
        decoded = json.loads(json.dumps(plan, allow_nan=False))
        self.assertEqual(len(decoded["scenes"]), 6)
        self.assertEqual(decoded["scenes"][0]["id"], "scene-001")
        self.assertIn("PLACEHOLDER", decoded["scenes"][0]["script"])
        self.assertFalse(decoded["publication"]["enabled"])
        self.assertEqual(
            decoded["stages"], ["script", "voice", "visuals", "edit", "export"],
        )

    def test_explicit_sections(self):
        plan = build_plan({
            "title": "Guide",
            "sections": [{"heading": "Intro", "text": "An introduction."}],
        })
        self.assertEqual(plan["scenes"][0]["script"], "An introduction.")
        self.assertIsNone(plan["scenes"][0]["duration_seconds"])

    def test_interfaces_are_abstract_and_bodies_raise(self):
        cases = (
            (ScriptStage, "build", ({},)),
            (VoiceStage, "synthesize", ({}, "unused")),
            (VisualsStage, "build", ({}, "unused")),
            (EditStage, "assemble", ({}, {}, {}, "unused")),
            (ExportStage, "export", ({}, "unused")),
        )
        for interface, method, args in cases:
            with self.subTest(interface=interface.__name__):
                with self.assertRaises(TypeError):
                    interface()
                with self.assertRaises(NotImplementedError):
                    getattr(interface, method)(None, *args)


if __name__ == "__main__":
    unittest.main()
