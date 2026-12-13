"""Regression tests supplied in files mode; execution status is UNKNOWN."""
import contextlib
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave
import xml.etree.ElementTree as ET

from twpipe.videoforge import prototype as proto
from twpipe.videoforge.prototype import (
    DISCLOSURE,
    LocalScriptStage,
    SAMPLE_RATE,
    build_video_package,
    main,
)


def article():
    return {
        "slug": "exemple",
        "title": 'Guide <local> & "été"',
        "html": (
            "<h2>Première section</h2>"
            "<p>Une phrase issue de cet article. Une seconde phrase.</p>"
            "<h2>Brouillon</h2><p>PLACEHOLDER: contenu à rédiger.</p>"
            "<h2>Dernière section</h2>"
            "<p>Un autre extrait disponible pour la lecture.</p>"
        ),
    }


class PrototypeTests(unittest.TestCase):
    def test_script_timing_and_placeholder(self):
        result = LocalScriptStage().build(article())
        scenes = result["scenes"]
        self.assertEqual(scenes[0]["script"], article()["title"])
        self.assertEqual(scenes[-1]["script"], DISCLOSURE)
        self.assertEqual(scenes[2]["script"], "")
        self.assertTrue(scenes[2]["skipped"])
        self.assertNotIn("duration_seconds", scenes[2])
        elapsed = 0.0
        for scene in proto._active(result):
            self.assertTrue(scene["script"])
            self.assertEqual(scene["start_seconds"], elapsed)
            self.assertEqual(scene["words"], len(scene["script"].split()))
            self.assertTrue(scene["requires_editorial_review"])
            elapsed = round(elapsed + scene["duration_seconds"], 2)
        self.assertEqual(result["total_seconds"], elapsed)
        self.assertFalse(result["publication"]["enabled"])
        self.assertEqual(result["voice"], {"engine": "none", "silent": True})

    def test_title_and_heading_placeholder(self):
        source = article()
        source["title"] = "pLaCeHoLdEr: lampe"
        with self.assertRaisesRegex(ValueError, "title"):
            LocalScriptStage().build(source)
        result = LocalScriptStage().build({
            "title": "Guide",
            "sections": [
                {"heading": "PLACEHOLDER: titre", "text": "Le pied est en métal."},
                {"heading": "Relu", "text": "Une autre phrase relue."},
            ],
        })
        self.assertTrue(result["scenes"][1]["skipped"])
        self.assertEqual(result["scenes"][1]["script"], "")
        self.assertNotIn("Le pied", str(result))

    def test_urls_and_long_sentence(self):
        result = LocalScriptStage().build({
            "title": "Titre",
            "sections": [
                {"heading": "Liens", "text":
                 "Consulter https://example.invalid/a et www.example.invalid "
                 "puis /go/B000000001 ici."},
                {"heading": "Long", "text": " ".join(["mot"] * 80) + "."},
            ],
        })
        for scene in result["scenes"]:
            for forbidden in ("https://", "www.", "/go/"):
                self.assertNotIn(forbidden, scene["script"])
        text = result["scenes"][2]["script"]
        self.assertEqual(len(text.split()), 45)
        self.assertTrue(text.endswith("…"))

    def test_schemeless_urls_removed_from_every_text_artifact(self):
        tokens = [
            "amzn.to/B0CRMP3RQT", "amzn.com/item", "amazon.com/dp/B0CRMP3RQT",
            "amazon.co.uk", "a.co/abc", "example.org/path",
            "(amazon.fr/dp/abc)", "prefix=amzn.to/abc",
        ]
        text = "Guide H2.0 3.5 mm " + " ".join(tokens)
        source = {
            "title": text,
            "sections": [{"heading": text, "text": text + " reste disponible."}],
        }
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "package"
            build_video_package(source, output, dry_run=False)
            for path in output.iterdir():
                if path.suffix not in {".json", ".svg", ".srt", ".vtt", ".html"}:
                    continue
                data = path.read_text("utf-8")
                for token in tokens:
                    self.assertNotIn(token, data, path.name)
                # La planche de la mention légale ne contient que la mention.
                if path.name not in {"manifest.json", "scene-999.svg"}:
                    self.assertIn("H2.0", data)
                    self.assertIn("3.5 mm", data)

    def test_keeps_only_whole_sentences(self):
        result = LocalScriptStage().build({
            "title": "Titre",
            "sections": [{"heading": "Texte", "text":
                          " ".join(["premier"] * 30) + ". "
                          + " ".join(["second"] * 20) + "."}],
        })
        text = result["scenes"][1]["script"]
        self.assertEqual(len(text.split()), 30)
        self.assertTrue(text.endswith("."))
        self.assertNotIn("second", text)

    def test_empty_draft_rejected(self):
        with self.assertRaises(ValueError):
            LocalScriptStage().build({
                "title": "Brouillon",
                "sections": [{"heading": "Section",
                              "text": "PLACEHOLDER: à écrire."}],
            })

    def test_duration_basis(self):
        script = LocalScriptStage().build({
            "title": "Un titre court",
            "sections": [
                {"heading": "Court", "text": "Quatre mots dans ceci"},
                {"heading": "Exact", "text": "Un deux trois quatre cinq"},
                {"heading": "Long", "text": "Un deux trois quatre cinq six"},
            ],
        })
        active = proto._active(script)
        self.assertEqual(active[0]["duration_basis"], "minimum_2s")
        self.assertEqual(active[1]["duration_basis"], "minimum_2s")
        self.assertEqual(active[1]["duration_seconds"], 2.0)
        self.assertEqual(active[2]["duration_basis"], "estimate_150wpm")
        self.assertEqual(active[2]["duration_seconds"], 2.0)
        self.assertEqual(active[3]["duration_basis"], "estimate_150wpm")
        self.assertEqual(active[3]["duration_seconds"], 2.4)

    def test_subtitle_plain_srt_escaped_vtt_and_controls(self):
        script = LocalScriptStage().build(article())
        script["scenes"][0]["script"] = 'Guide <local> & "été"\x00\x7f\n\nSuite\tici'
        srt = proto._render_subtitles(script).decode("utf-8")
        vtt = proto._render_subtitles(script, True).decode("utf-8")
        self.assertIn('Guide <local> & "été" Suite ici', srt)
        self.assertIn('Guide &lt;local&gt; &amp; "été" Suite ici', vtt)
        self.assertNotIn("&lt;", srt)
        self.assertNotIn("\x00", srt)
        self.assertNotIn("\x7f", srt)
        self.assertEqual(len(srt.strip().split("\n\n")), len(proto._active(script)))
        for block in srt.strip().split("\n\n"):
            self.assertEqual(len(block.splitlines()), 3)

    def test_plan_ids_rejected(self):
        source = proto.plan.build_plan(article())
        for identifier in ("", "scene-000", "scene-999", "scene-01",
                           "scene-001\n", "../scene-001", None):
            altered = {**source, "scenes": [
                {**source["scenes"][0], "id": identifier},
            ]}
            with self.subTest(identifier=identifier):
                with patch.object(proto.plan, "build_plan", return_value=altered):
                    with self.assertRaises(ValueError):
                        LocalScriptStage().build(article())
        duplicated = {**source, "scenes": [
            source["scenes"][0], dict(source["scenes"][0]),
        ]}
        with patch.object(proto.plan, "build_plan", return_value=duplicated):
            with self.assertRaises(ValueError):
                LocalScriptStage().build(article())

    def test_dry_run(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "absent"
            result = build_video_package(article(), output)
            self.assertFalse(output.exists())
            self.assertTrue(result["dry_run"])
            names = result["would_write"]
            self.assertEqual(names, sorted(names))
            for name in (
                "script.json", "manifest.json", "storyboard.html",
                "subtitles.srt", "subtitles.vtt", "voice-track.wav",
                "scene-000.svg", "scene-001.svg", "scene-003.svg",
                "scene-999.svg",
            ):
                self.assertIn(name, names)
            self.assertNotIn("scene-002.svg", names)

    def test_complete_package_without_network(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "package"
            with patch("socket.socket", side_effect=AssertionError("network")):
                result = build_video_package(article(), output, dry_run=False)
            script = json.loads((output / "script.json").read_text("utf-8"))
            active = proto._active(script)
            for path in output.glob("*.svg"):
                raw = path.read_text("utf-8")
                root = ET.fromstring(raw)
                self.assertEqual(root.tag, "{http://www.w3.org/2000/svg}svg")
                for node in root.iter():
                    self.assertTrue(node.tag.startswith(
                        "{http://www.w3.org/2000/svg}"
                    ))
                    for attribute in node.attrib:
                        self.assertNotIn(
                            attribute.rsplit("}", 1)[-1].lower(),
                            {"href", "src"},
                        )
                self.assertIn('xmlns="http://www.w3.org/2000/svg"', raw)
                self.assertIn("PROTOTYPE — visuel provisoire", raw)
            intro = ET.parse(output / "scene-000.svg")
            self.assertIn(article()["title"], "".join(intro.getroot().itertext()))
            with wave.open(str(output / "voice-track.wav"), "rb") as stream:
                self.assertEqual(stream.getnchannels(), 1)
                self.assertEqual(stream.getsampwidth(), 2)
                self.assertEqual(stream.getframerate(), SAMPLE_RATE)
                self.assertLessEqual(
                    abs(stream.getnframes() / SAMPLE_RATE
                        - script["total_seconds"]), 0.01,
                )
                self.assertFalse(any(stream.readframes(stream.getnframes())))
            srt = (output / "subtitles.srt").read_text("utf-8")
            self.assertEqual(len(srt.strip().split("\n\n")), len(active))
            self.assertIn("00:00:00,000 -->", srt)
            vtt = (output / "subtitles.vtt").read_text("utf-8")
            self.assertTrue(vtt.startswith("WEBVTT\n\n"))
            self.assertIn("00:00:00.000 -->", vtt)
            preview = (output / "storyboard.html").read_text("utf-8")
            self.assertIn("&lt;local&gt; &amp; &quot;été&quot;", preview)
            root = ET.fromstring(preview.split("\n", 1)[1])
            expected = {scene["id"] + ".svg" for scene in active}
            sources = []
            for node in root.iter():
                self.assertNotEqual(node.tag, "script")
                for attribute, value in node.attrib.items():
                    if attribute.rsplit("}", 1)[-1].lower() == "src":
                        self.assertEqual(node.tag, "img")
                        self.assertIn(value, expected)
                        self.assertRegex(value, r"^scene-[0-9]{3}\.svg$")
                        sources.append(value)
            self.assertEqual(set(sources), expected)
            body = root.find("body")
            self.assertEqual(float(body.attrib["data-total-seconds"]),
                             script["total_seconds"])
            sections = root.findall(".//section")
            self.assertEqual(len(sections), len(active))
            for section, scene in zip(sections, active):
                self.assertEqual(section.attrib["class"], "scene")
                self.assertEqual(float(section.attrib["data-start"]),
                                 scene["start_seconds"])
                self.assertEqual(float(section.attrib["data-duration"]),
                                 scene["duration_seconds"])
            self.assertIn("animation-fill-mode:both", preview)
            self.assertIn("@keyframes", preview)
            manifest = json.loads((output / "manifest.json").read_text("utf-8"))
            self.assertEqual(manifest, result["manifest"])
            self.assertFalse(manifest["publication"]["enabled"])
            self.assertIsNone(manifest["video_file"])
            self.assertEqual(manifest["render"], "not_rendered")
            self.assertEqual(
                [entry["name"] for entry in manifest["files"]],
                sorted(p.name for p in output.iterdir()
                       if p.name != "manifest.json"),
            )
            for entry in manifest["files"]:
                data = (output / entry["name"]).read_bytes()
                self.assertEqual(entry["sha256"], hashlib.sha256(data).hexdigest())
                self.assertEqual(entry["bytes"], len(data))

    def test_unexpected_entries_prevent_all_writes(self):
        for name, directory in (
            ("video.mp4", False), (".videoforge-orphan", False),
            ("extra", True), ("scene-002.svg", False),
        ):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                output = Path(temporary) / "package"
                output.mkdir()
                entry = output / name
                if directory:
                    entry.mkdir()
                else:
                    entry.write_bytes(b"keep")
                with self.assertRaisesRegex(
                    ValueError, "^Unexpected file in output directory: "
                    + name.replace(".", r"\.") + "$",
                ):
                    build_video_package(article(), output, dry_run=False)
                self.assertEqual([p.name for p in output.iterdir()], [name])
                if not directory:
                    self.assertEqual(entry.read_bytes(), b"keep")

    def test_directory_lock_for_package_and_public_stages(self):
        script = LocalScriptStage().build(article())
        visuals = proto._visual_metadata(script)
        actions = [
            lambda out: build_video_package(article(), out, dry_run=False),
            lambda out: proto.SilentVoiceStage().synthesize(script, out),
            lambda out: proto.StoryboardVisualsStage().build(script, out),
            lambda out: proto.HtmlEditStage().assemble(script, {}, visuals, out),
            lambda out: proto.ManifestExportStage().export({"script": script}, out),
        ]
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            fd = os.open(output, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                for action in actions:
                    with self.assertRaisesRegex(
                        ValueError, "^Output directory is busy$",
                    ):
                        action(output)
                self.assertEqual(list(output.iterdir()), [])
            finally:
                os.close(fd)

    def test_descriptor_survives_output_path_replacement(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "package"
            moved = root / "original"
            outside = root / "outside"
            output.mkdir()
            outside.mkdir()
            original = proto._stored_artifacts
            swapped = False

            def swap(fd, allowed):
                nonlocal swapped
                if not swapped:
                    output.rename(moved)
                    output.symlink_to(outside, target_is_directory=True)
                    swapped = True
                return original(fd, allowed)

            with patch.object(proto, "_stored_artifacts", side_effect=swap):
                build_video_package(article(), output, dry_run=False)
            self.assertEqual(list(outside.iterdir()), [])
            self.assertTrue((moved / "manifest.json").is_file())
            self.assertFalse(any(p.name.startswith(".videoforge-")
                                 for p in moved.iterdir()))

    def test_stage_sequence(self):
        script = LocalScriptStage().build(article())
        with tempfile.TemporaryDirectory() as temporary:
            audio = proto.SilentVoiceStage().synthesize(script, temporary)
            visuals = proto.StoryboardVisualsStage().build(script, temporary)
            proto.HtmlEditStage().assemble(script, audio, visuals, temporary)
            manifest = proto.ManifestExportStage().export(
                {"script": script}, temporary,
            )
            names = {entry["name"] for entry in manifest["files"]}
            self.assertIn("voice-track.wav", names)
            self.assertIn("storyboard.html", names)
            self.assertNotIn("manifest.json", names)

    def test_idempotence_and_conflict_preflight(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "package"
            first = build_video_package(article(), output, dry_run=False)
            before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns)
                      for p in output.iterdir()}
            second = build_video_package(article(), output, dry_run=False)
            self.assertEqual(first, second)
            self.assertEqual(
                before, {p.name: (p.read_bytes(), p.stat().st_mtime_ns)
                         for p in output.iterdir()},
            )
            (output / "voice-track.wav").write_bytes(b"manual change")
            snapshot = {p.name: p.read_bytes() for p in output.iterdir()}
            with self.assertRaisesRegex(
                ValueError, r"Existing artifact differs: voice-track\.wav",
            ):
                build_video_package(article(), output, dry_run=False)
            self.assertEqual(
                snapshot, {p.name: p.read_bytes() for p in output.iterdir()},
            )

    def test_unsafe_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "target"
            target.mkdir()
            link = root / "link"
            link.symlink_to(target, target_is_directory=True)
            for output in (
                link, link / "child", root / "part" / ".." / "output",
                root / ".git" / "output",
            ):
                with self.subTest(output=output), self.assertRaises(ValueError):
                    build_video_package(article(), output, dry_run=False)
            self.assertEqual(list(target.iterdir()), [])
            self.assertFalse((root / "part").exists())

    def test_symlink_artifact_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "package"
            output.mkdir()
            outside = root / "outside"
            outside.write_bytes(b"unchanged")
            (output / "script.json").symlink_to(outside)
            with self.assertRaises(ValueError):
                build_video_package(article(), output, dry_run=False)
            self.assertEqual(outside.read_bytes(), b"unchanged")

    def test_hardlink_artifact_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "package"
            output.mkdir()
            outside = root / "outside"
            outside.write_bytes(b"unchanged")
            os.link(outside, output / "script.json")
            with self.assertRaises(ValueError):
                build_video_package(article(), output, dry_run=False)
            self.assertEqual(outside.read_bytes(), b"unchanged")
            self.assertEqual(len(list(output.iterdir())), 1)

    def test_main(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "article.json"
            source.write_text(json.dumps(article()), encoding="utf-8")
            output = root / "package"
            capture = io.StringIO()
            with contextlib.redirect_stdout(capture):
                main([str(source), str(output)])
            self.assertTrue(json.loads(capture.getvalue())["dry_run"])
            self.assertFalse(output.exists())
            capture = io.StringIO()
            with contextlib.redirect_stdout(capture):
                main([str(source), str(output), "--write"])
            self.assertFalse(json.loads(capture.getvalue())["dry_run"])
            self.assertTrue((output / "manifest.json").is_file())


class PipelineDraftTests(unittest.TestCase):
    def test_unreviewed_pipeline_draft_is_refused(self):
        from twpipe.flow import build_draft
        markup = build_draft(
            "Lamps", [{"asin": "B000000001", "title": "Desk lamp"}],
        )
        with self.assertRaises(ValueError):
            build_video_package(
                {"slug": "lamps", "title": "Lamps", "html": markup}, "inutilise",
            )

    def test_scene_with_placeholder_is_skipped_entirely(self):
        script = LocalScriptStage().build({"title": "Guide", "sections": [
            {"heading": "A", "text": "Real reviewed sentence."},
            {"heading": "B", "text":
             "pLaCeHoLdEr: verify. Desk lamp Check price on Amazon"},
        ]})
        skipped = [scene for scene in script["scenes"] if scene.get("skipped")]
        self.assertEqual([scene["heading"] for scene in skipped], ["B"])
        self.assertNotIn(
            "Check price", " ".join(scene["script"] for scene in script["scenes"]),
        )


class ReviewTwoTests(unittest.TestCase):
    def test_control_character_cannot_hide_placeholder(self):
        from twpipe.videoforge.prototype import LocalScriptStage
        body = [{"heading": "Pied", "text": "Le pied est en métal."}]
        with self.assertRaises(ValueError):
            LocalScriptStage().build({"title": "place\x7fholder lampe", "sections": body})
        script = LocalScriptStage().build({"title": "Lampe", "sections": [
            {"heading": "place\x7fholder titre", "text": "Texte non relu."},
            {"heading": "Pied", "text": "Le pied est en métal."},
        ]})
        self.assertNotIn("placeholder", json.dumps(script).casefold())
        self.assertTrue(script["scenes"][1]["skipped"])
        self.assertEqual(script["scenes"][1]["heading"], "")

    def test_invisible_unicode_cannot_hide_placeholder(self):
        from twpipe.videoforge.prototype import LocalScriptStage
        for hidden in ("place\u200bholder", "place\ufeffholder", "place\u00adholder", "pla\u0301ceholder"):
            script = LocalScriptStage().build({"title": "Lamp", "sections": [
                {"heading": hidden + " title", "text": "Unreviewed text."},
                {"heading": "Base", "text": "The base is metal."},
            ]})
            self.assertTrue(script["scenes"][1]["skipped"], hidden)
            self.assertEqual(script["scenes"][1]["heading"], "", hidden)
            self.assertEqual(script["scenes"][2]["script"], "The base is metal.")


if __name__ == "__main__":
    unittest.main()
