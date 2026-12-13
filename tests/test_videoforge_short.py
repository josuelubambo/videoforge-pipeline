"""Short engine tests; external rendering is explicitly conditional."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import wave

from twpipe.videoforge import compose, provenance, qa, render_journal, short, subs, voice, rotation


def brief():
    return {
        "post_id": "example-1", "asin": "B012345678",
        "product_name": "Travel Cup",
        "source_text": (
            "Travel Cup has a handle and a lid. The handle makes the cup easy "
            "to carry. The lid covers the opening. Keep the cup on your desk."
        ),
        "hook": {"text": "Meet the Travel Cup.", "clip": "hook.mp4"},
        "beats": [
            {"text": "The handle makes the cup easy to carry.", "image": "one.jpg"},
            {"text": "The lid covers the opening.", "image": "two.jpg"},
        ],
        "cta": {"text": "Explore the details through the link in bio."},
        "disclosure": "Disclosure: This demo contains partner links.",
    }


def write_media(root, name, data):
    target = root / name
    target.write_bytes(data)
    Path(str(target) + ".provenance.json").write_text(json.dumps({
        "source": "generated_local", "license": "test fixture",
        "url": None, "author": None, "authorized": True,
        "sha256": provenance.digest(target),
    }))
    return target


class ShortTests(unittest.TestCase):
    # Validation status: tests and independent review remain unexecuted in
    # files mode. Apply with backups, then run unittest discover -s tests.
    def test_quantity_pairs(self):
        short.validate_editorial("fill it in the morning", "")
        short.validate_editorial("40oz", "40 oz")
        short.validate_editorial("two in", "two in")
        for text in ("30 oz", "40 ml"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                short.validate_editorial(text, "40 oz")

    def test_alignment_extra_words_and_claims(self):
        for expected, actual in (
            ("this is good", "this is not good"),
            ("buy now", "do not buy now"),
            ("alpha two bravo", "alpha bravo"),
            ("alpha 40oz bravo", "alpha bravo"),
            ("alpha 40 oz bravo", "alpha 40 bravo"),
            ("alpha two in bravo", "alpha two bravo"),
            ("alpha 40 ml bravo", "alpha 40 bravo"),
        ):
            observations = [
                {"word": word, "start": index, "end": index + .5}
                for index, word in enumerate(actual.split())
            ]
            with self.subTest(expected=expected), self.assertRaisesRegex(
                ValueError, "alignment_",
            ):
                subs.align(expected, observations, minimum=0)

    def test_alignment_ordinary_unit_words(self):
        """Validation UNKNOWN en mode fichiers ; revue indépendante requise.

        Restent à adapter après fourniture de leurs méthodes complètes :
        test_alignment_refuses_missing_word_without_a_gap et
        test_evaluate_short_without_external_tools.
        Le test de rendu réel reste inchangé.
        """
        for word in ("in", "oz"):
            expected = ["fill", "it", word, "the", "morning"]
            with self.subTest(word=word):
                with self.assertRaisesRegex(
                    ValueError, "^alignment_missing_words(:|$)",
                ):
                    subs.validate_mapping(
                        expected, ["fill", "it", "the", "morning"],
                        {0, 1, 3, 4}, {0, 1, 2, 3},
                    )
        with self.assertRaisesRegex(ValueError, "^alignment_missing_words(:|$)"):
            subs.align("fill it in the morning", [
                {"word": word, "start": index, "end": index + .5}
                for index, word in enumerate(("fill", "it", "the", "morning"))
            ], minimum=0)

    def test_silent_synthesis_refused(self):
        attempts = []
        measurements = []

        def runner(argv, *, input=None):
            if "volumedetect" in argv:
                self.assertEqual(argv[0], "/fixture/ffmpeg")
                measurements.append(argv)
                return subprocess.CompletedProcess(
                    argv, 0, stdout="",
                    stderr="mean_volume: -inf dB\nmax_volume: -inf dB\n",
                )
            attempts.append(argv[argv.index("--provider") + 1])
            with wave.open(str(argv[argv.index("--output") + 1]), "wb") as stream:
                stream.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                stream.writeframes(b"\x00\x00" * 24000)

        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "voice.wav"
            with patch.object(voice, "run", side_effect=AssertionError), \
                 self.assertRaisesRegex(ValueError, "Speech levels unavailable"):
                voice.tts_segment(
                    "Speech", "af_heart", output,
                    python="python", models="models", runner=runner,
                    ffmpeg="/fixture/ffmpeg",
                )
            self.assertFalse(output.exists())
            self.assertFalse(output.with_name("voice.kokoro.wav").exists())
            self.assertFalse(output.with_name("voice.piper.wav").exists())
        self.assertEqual(attempts, ["kokoro"])
        self.assertEqual(len(measurements), 1)

    def test_editorial(self):
        short.validate_brief(brief())
        for text in (
            "Only $20.", "Rated 4 stars.", "It has 900 reviews.",
            "It holds 400 ml.", "A miracle cure.", "Save 20%.",
        ):
            with self.subTest(text=text):
                value = brief()
                value["beats"][0]["text"] = text
                with self.assertRaises(ValueError):
                    short.validate_brief(value)
        value = brief()
        value["music"] = None
        with self.assertRaises(ValueError):
            short.validate_brief(value)

    def test_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "one.jpg"
            path.write_bytes(b"image")
            with self.assertRaises(ValueError):
                provenance.inspect_media(path.name, base=root)
            write_media(root, "one.jpg", b"image")
            record = provenance.inspect_media(path.name, base=root)
            self.assertEqual(record["sha256"], provenance.digest(path))
            path.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                provenance.inspect_media(path.name, base=root)

    def test_provenance_nofollow(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            media = root / "media"
            media.mkdir()
            path = write_media(media, "one.jpg", b"image")
            alias = root / "alias"
            alias.symlink_to(media, target_is_directory=True)
            with self.assertRaises((OSError, ValueError)):
                provenance.inspect_media("alias/one.jpg", base=root)
            with self.assertRaises((OSError, ValueError)):
                provenance.digest(alias / "one.jpg")
            link = media / "linked.jpg"
            link.symlink_to(path)
            with self.assertRaises((OSError, ValueError)):
                provenance.digest(link)
            with self.assertRaises((OSError, ValueError)):
                provenance.inspect_media("linked.jpg", base=media)
            sidecar = Path(str(path) + ".provenance.json")
            saved = media / "saved-provenance.json"
            sidecar.rename(saved)
            sidecar.symlink_to(saved)
            with self.assertRaises((OSError, ValueError)):
                provenance.inspect_media("one.jpg", base=media)
            with self.assertRaises(ValueError):
                provenance.inspect_media(path, base=media)
            with self.assertRaises(ValueError):
                provenance.inspect_media("../one.jpg", base=media)

    def test_commands(self):
        value = brief()
        media = [{"file": f"/tmp/{name}"} for name in (
            "hook.mp4", "one.jpg", "two.jpg",
        )]
        records = [{"duration_seconds": x} for x in (4, 7, 7, 3)]
        command = compose.argv("ffmpeg", media, records, "/tmp/work", value)
        graph = command[command.index("-filter_complex") + 1]
        for expression in ("zoompan", "gblur", "ass=", "xfade"):
            self.assertIn(expression, graph)
        self.assertEqual(command[:3], ["nice", "-n", "10"])
        self.assertIn("-threads", command)
        self.assertIn("-protocol_whitelist", command)
        self.assertIn("file", command)
        audio = voice.assemble_argv("ffmpeg", ["a.wav", "b.wav"], None)
        self.assertIn("loudnorm", audio[audio.index("-filter_complex") + 1])
        self.assertNotIn("shell=True", " ".join(command))

    def test_alignment_and_ass(self):
        words = "one two three four five six seven eight".split()
        observed = [{"word": word, "start": i * 0.4, "end": i * 0.4 + 0.3}
                    for i, word in enumerate(words)]
        aligned, coverage = subs.align(" ".join(words), observed)
        self.assertEqual(coverage, 1)
        output = subs.ass(aligned)
        self.assertIn("PlayResY: 1920", output)
        self.assertIn("ONE", output)
        self.assertIn("\\c&H0000FFFF&", output)
        self.assertIn("PlayResX: 1080", output)
        style_section = output.split("[V4+ Styles]\n", 1)[1].split(
            "[Events]", 1,
        )[0]
        fields = next(line for line in style_section.splitlines()
                      if line.startswith("Format: "))[8:].split(",")
        values = next(line for line in style_section.splitlines()
                      if line.startswith("Style: Default,"))[7:].split(",")
        style = dict(zip((field.strip() for field in fields), values))
        self.assertEqual(style["Outline"], "6")
        self.assertEqual(style["Alignment"], "2")
        self.assertEqual(style["MarginV"], "400")
        self.assertEqual(style["MarginL"], "80")
        self.assertEqual(style["MarginR"], "80")
        self.assertEqual(style["Fontsize"], "84")
        events = [line.split(",", 9) for line in output.splitlines()
                  if line.startswith("Dialogue:")]
        self.assertEqual(len(events), len(words))

        def seconds(value):
            hours, minutes, secs = value.split(":")
            return int(hours) * 3600 + int(minutes) * 60 + float(secs)

        highlighted = []
        previous_end = 0
        groups = []
        for event in events:
            start, end = map(seconds, event[1:3])
            self.assertGreaterEqual(start, previous_end)
            self.assertGreater(end, start)
            previous_end = end
            displayed = re.sub(r"\{[^}]*\}", "", event[9]).split()
            self.assertGreaterEqual(len(displayed), 1)
            self.assertLessEqual(len(" ".join(displayed)), 16)
            self.assertLessEqual(len(displayed), 4)
            if not groups or groups[-1] != displayed:
                groups.append(displayed)
            current = re.findall(
                r"\{\\c&H0000FFFF&\}([^{} ]+)", event[9],
            )
            self.assertEqual(len(current), 1)
            highlighted.extend(current)
        self.assertEqual(highlighted, [word.upper() for word in words])
        self.assertEqual(
            [word for group in groups for word in group],
            [word.upper() for word in words],
        )
        with self.assertRaises(ValueError):
            subs.align("entirely different text", observed)

    def test_audio_parsers(self):
        measured = qa.parse_ebur128("""
Summary:
  Integrated loudness:
    I: -14.2 LUFS
  True peak:
    Peak: -1.6 dBFS
""")
        self.assertEqual(measured["integrated_lufs"], -14.2)
        self.assertEqual(measured["true_peak_dbtp"], -1.6)
        self.assertEqual(qa.parse_silencedetect(
            "silence_start: 21.5\nsilence_end: 22.0", 22,
        ), 0.5)
        self.assertIsNone(qa.parse_ebur128("")["integrated_lufs"])

    def test_explicit_piper_segment(self):
        measurements = []

        def runner(argv, *, input=None):
            if "volumedetect" in argv:
                self.assertEqual(argv[0], "/fixture/ffmpeg")
                measurements.append(argv)
                return subprocess.CompletedProcess(
                    argv, 0, stdout="",
                    stderr="mean_volume: -12.0 dB\nmax_volume: -6.0 dB\n",
                )
            engine = argv[argv.index("--provider") + 1]
            if engine == "kokoro":
                raise subprocess.CalledProcessError(1, argv)
            path = argv[argv.index("--output") + 1]
            with wave.open(str(path), "wb") as stream:
                stream.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                stream.writeframes(b"\x00\x20\x00\xe0" * 12000)

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(voice, "run", side_effect=AssertionError):
            result = voice.tts_segment(
                "Real speech adapter test", "en_US-libritts-high:0", Path(tmp) / "voice.wav",
                provider="piper",
                python="python", models="models", runner=runner,
                ffmpeg="/fixture/ffmpeg",
            )
            self.assertEqual(result["engine"], "piper")
            self.assertEqual(result["effective_voice"], "en_US-libritts-high:0")
            self.assertEqual(result["levels"]["mean_volume"], -12)
            self.assertEqual(len(measurements), 1)

    def test_historical_simulation_rejects_tampered_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("hook.mp4", "one.jpg", "two.jpg"):
                write_media(root, name, name.encode())
            source = root / "brief.json"
            source.write_text(json.dumps(brief()))
            output = root / "out"
            output.mkdir()
            video = output / "video.mp4"
            video.write_bytes(b"synthetic cached video")
            with patch.dict(os.environ, {"VIDEOFORGE_STORYBOARD_ENABLED": "0"}):
                plan = short.render_short(source, output)
                manifest = dict(input_sha256=plan["input_sha256"], qa={"ok": True},
                                published=False, publishable=False, purpose="technical_demo",
                                commercial_status="BLOCKED", video_sha256=provenance.digest(video))
                for fields in (
                    {"purpose": "commercial", "commercial_status": "PASS", "publishable": True},
                    {"commercial_status": "PASS"}, {"publishable": True},
                    {"published": True}, {"purpose": "commercial"},
                    {"montage": {"commercial": {"status": "PASS"}}},
                ):
                    with self.subTest(fields=fields):
                        short.atomic_json(output / "manifest.json", {**manifest, **fields})
                        with self.assertRaisesRegex(ValueError, "^render_journal_mismatch$"):
                            short.render_short(source, output)

    def test_dry_run_and_idempotence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            value = brief()
            for name in ("hook.mp4", "one.jpg", "two.jpg"):
                write_media(root, name, name.encode())
            source = root / "brief.json"
            source.write_text(json.dumps(value))
            output = root / "output"
            plan = short.render_short(source, output)
            self.assertTrue(plan["dry_run"])
            self.assertFalse(output.exists())
            output.mkdir()
            (output / "video.mp4").write_bytes(b"approved")
            short.atomic_json(output / "manifest.json", {
                "input_sha256": plan["input_sha256"], "published": False,
                "purpose": "technical_demo", "commercial_status": "BLOCKED", "publishable": False,
                "qa": {"ok": True},
                "video_sha256": provenance.digest(output / "video.mp4"),
                "files": {},
            })
            before = (output / "manifest.json").read_bytes()
            video_before = (output / "video.mp4").read_bytes()
            with patch.object(voice, "synthesize", side_effect=AssertionError):
                with self.assertRaisesRegex(ValueError, "^render_journal_mismatch$"):
                    short.render_short(source, output)
            self.assertEqual(before, (output / "manifest.json").read_bytes())
            self.assertEqual(video_before, (output / "video.mp4").read_bytes())
            value["hook"]["text"] = "See the Travel Cup."
            source.write_text(json.dumps(value))
            with self.assertRaisesRegex(ValueError, "brief_different"):
                short.render_short(source, output)

    def test_overlong_narration_is_refused_before_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("hook.mp4", "one.jpg", "two.jpg"):
                write_media(root, name, name.encode())
            source = root / "brief.json"
            source.write_text(json.dumps(brief()))
            output = root / "out"
            records = [{"duration_seconds": 7} for _ in range(4)]
            with patch.object(short, "executable", return_value="tool"), \
                 patch.object(voice, "synthesize", side_effect=lambda *args, **options:
                              voice.assemble(records, [], root, ffmpeg="tool", threads=1)), \
                 patch.object(subprocess, "run") as video_probe, \
                 patch.object(voice, "run") as ffmpeg:
                with self.assertRaisesRegex(
                    voice.NarrationDurationError,
                    r"^narration_too_long: required=28\.950s available=24\.000s$",
                ):
                    short.render_short(
                        source, output, execute=True, technical_demo=True, models=root,
                    )
            video_probe.assert_not_called()
            ffmpeg.assert_not_called()
            self.assertFalse((output / "video.mp4").exists())
            report = json.loads((output / "qa-failed.json").read_text())
            self.assertEqual(report["code"], "narration_too_long")
            self.assertAlmostEqual(report["required_seconds"], 28.95)
            self.assertEqual(report["available_seconds"], 24)

    def test_failed_qa_has_no_final_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            value = brief()
            for name in ("hook.mp4", "one.jpg", "two.jpg"):
                write_media(root, name, name.encode())
            source = root / "brief.json"
            source.write_text(json.dumps(value))
            records = [{"duration_seconds": n} for n in (4, 7, 7, 3)]
            text = " ".join(s["text"] for s in [
                value["hook"], *value["beats"], value["cta"],
            ])
            observations = [
                {"word": w, "start": i * .3, "end": i * .3 + .2}
                for i, w in enumerate(subs.tokens(text))
            ]
            with patch.object(short, "executable", return_value="tool"), \
                 patch.object(voice, "synthesize", return_value=(records, 21.95)), \
                 patch.object(subprocess, "run") as process, \
                 patch.object(subs, "transcribe", return_value=observations), \
                 patch.object(
                     voice, "run",
                     side_effect=lambda argv: Path(argv[-1]).write_bytes(b"rejected"),
                 ), \
                 patch.object(qa, "evaluate_short", return_value={"ok": False}):
                process.return_value.stderr = "Duration: 00:00:10.00"
                result = short.render_short(
                    source, root / "out", execute=True, technical_demo=True, models=root,
                )
            self.assertFalse(result["qa"]["ok"])
            self.assertFalse((root / "out/video.mp4").exists())
            self.assertFalse((root / "out/manifest.json").exists())
            self.assertTrue((root / "out/qa-failed.json").exists())
            self.assertEqual(
                (root / "out/video.rejected.mp4").read_bytes(), b"rejected",
            )

    def test_editorial_review_examples(self):
        forbidden = (
            "half price", "twenty dollars", "20 bucks", "$ 20", "4.5/5",
            "EUR", "FCFA", "free shipping", "percent off", "rated", "avis",
        )
        for field in ("hook", "beat", "cta", "disclosure"):
            for text in forbidden:
                value = brief()
                value["source_text"] += " 20 twenty half 4.5 5"
                if field == "disclosure":
                    value[field] = text
                elif field == "beat":
                    value["beats"][0]["text"] = text
                else:
                    value[field]["text"] = text
                with self.subTest(field=field, text=text), self.assertRaises(ValueError):
                    short.validate_brief(value)
        for source, text in (("20", "2026"), ("2026", "20"), ("twenty", "two")):
            for field in ("hook", "cta"):
                value = brief()
                value["source_text"] += " " + source
                value[field]["text"] = text
                with self.subTest(source=source, text=text, field=field):
                    with self.assertRaisesRegex(ValueError, "Number absent"):
                        short.validate_brief(value)

    def test_filter_path_refusals(self):
        for character in (":", "'", "\\", ",", "[", "]", ";"):
            with self.subTest(character=character), self.assertRaisesRegex(
                ValueError, "Unsupported character",
            ):
                compose.filter_path("/tmp/a" + character + "b")

    def test_subprocess_limits(self):
        with patch.object(subprocess, "run") as process:
            voice.run(["python", "helper"], timeout=180, threads=3)
        args, kwargs = process.call_args
        self.assertEqual(args[0][:3], ["nice", "-n", "10"])
        self.assertEqual(kwargs["timeout"], 180)
        self.assertEqual(kwargs["env"]["OMP_NUM_THREADS"], "3")
        self.assertEqual(kwargs["env"]["CT2_INTRA_THREADS"], "3")
        for threads in (0, 9, True):
            with self.assertRaises(ValueError):
                voice.run(["tool"], threads=threads)

    def test_editorial_segments_and_structure(self):
        for segment in ("hook", "cta"):
            for text in ("Only $20.", "Rated 4 stars.", "900 reviews.",
                         "A miracle cure.", "Save 20%."):
                with self.subTest(segment=segment, text=text):
                    value = brief()
                    value[segment]["text"] = text
                    with self.assertRaises(ValueError):
                        short.validate_brief(value)
        value = brief()
        value["product_name"] = "Unknown Product"
        with self.assertRaises(ValueError):
            short.validate_brief(value)
        for count in (0, 1, 5):
            value = brief()
            value["beats"] = [copy.deepcopy(value["beats"][0])
                              for _ in range(count)]
            with self.subTest(count=count), self.assertRaises(ValueError):
                short.validate_brief(value)
        value = brief()
        value["beats"][0]["text"] = "Unrelated purple lantern dances quietly."
        # Since V2a-t an ungrounded beat is an error, no longer a warning.
        with self.assertRaisesRegex(ValueError, "Beat not grounded in source"):
            short.validate_brief(value)

    def test_alignment_threshold_and_empty_observations(self):
        words = [
            "alpha", "bravo", "charlie", "delta", "echo", "foxtrot",
            "golf", "hotel", "india", "juliet", "kilo", "lima", "mike",
            "november", "oscar", "papa", "quebec", "romeo", "sierra", "tango",
        ]
        for matched, accepted in ((17, True), (16, False)):
            # Omit internal words: their timing windows are bounded by
            # measured neighbours, without extrapolating beyond the audio.
            omitted = {1, 3, 5, 7} if matched == 16 else {1, 3, 5}
            observed = [
                {"word": word, "start": i * 0.4, "end": i * 0.4 + 0.3}
                for i, word in enumerate(words) if i not in omitted
            ]
            with self.assertRaisesRegex(ValueError, "^alignment_missing_words"):
                subs.align(" ".join(words), observed)
        with self.assertRaisesRegex(ValueError, "^alignment_missing_words"):
            subs.align("alpha bravo", [], minimum=0)
        trailing_observations = [
            {"word": word, "start": i * 0.4, "end": i * 0.4 + 0.3}
            for i, word in enumerate(words[:17])
        ]
        with self.assertRaisesRegex(ValueError, "^alignment_missing_words"):
            subs.align(" ".join(words), trailing_observations)

    def test_alignment_normalizes_overlapping_timestamps(self):
        aligned, coverage = subs.align("alpha bravo", [
            {"word": "alpha", "start": 0, "end": 0.5},
            {"word": "bravo", "start": 0.495, "end": 0.9},
        ])
        self.assertEqual(coverage, 1)
        self.assertEqual(aligned[1]["start"], 0.5)
        self.assertEqual(aligned[1]["end"], 0.9)

    def test_alignment_normalizes_zero_and_reversed_durations(self):
        for end in (0.5, 0.4):
            with self.subTest(end=end):
                aligned, coverage = subs.align("alpha", [
                    {"word": "alpha", "start": 0.5, "end": end},
                ])
                self.assertEqual(coverage, 1)
                self.assertAlmostEqual(
                    aligned[0]["end"] - aligned[0]["start"], 0.02,
                )

    def test_alignment_sorts_observations(self):
        aligned, coverage = subs.align("alpha bravo", [
            {"word": "bravo", "start": 1, "end": 1.5},
            {"word": "alpha", "start": 0, "end": 0.5},
        ])
        self.assertEqual(coverage, 1)
        self.assertEqual([word["start"] for word in aligned], [0, 1])

    def test_alignment_ignores_unusable_observations(self):
        invalid = [
            {"word": "alpha", "start": float("nan"), "end": 1},
            {"word": "alpha", "start": 0, "end": float("inf")},
            {"word": "   ", "start": 0, "end": 1},
            {"word": "...", "start": 0, "end": 1},
            {"word": None, "start": 0, "end": 1},
            {"word": "alpha", "start": "invalid", "end": 1},
            {},
        ]
        aligned, coverage = subs.align("alpha", [
            *invalid, {"word": "alpha", "start": 0, "end": 1},
        ])
        self.assertEqual(coverage, 1)
        self.assertEqual(aligned, [{"word": "alpha", "start": 0, "end": 1}])
        with self.assertRaisesRegex(ValueError, "No measured ASR timestamps"):
            subs.align("alpha", invalid, minimum=0)

    def test_alignment_splits_multitoken_observations(self):
        aligned, coverage = subs.align("H2.0 40oz", [
            {"word": "H2.0", "start": 0, "end": 1},
            {"word": "40oz", "start": 1, "end": 1.5},
        ])
        self.assertEqual(coverage, 1)
        self.assertEqual([word["word"] for word in aligned], ["H2.0", "40oz"])
        self.assertEqual(
            [(word["start"], word["end"]) for word in aligned],
            [(0, 1), (1, 1.5)],
        )

    def test_alignment_refuses_missing_word_without_a_gap(self):
        with self.assertRaisesRegex(ValueError, "^alignment_missing_words(:|$)"):
            subs.align("alpha missing bravo", [
                {"word": "alpha", "start": 0, "end": 0.5},
                {"word": "bravo", "start": 0.495, "end": 1},
            ], minimum=0)

    def test_empty_and_zero_duration_tts_refused(self):
        for failure in ("empty", "zero_duration"):
            def runner(argv, *, input=None):
                self.assertEqual(argv[argv.index("--provider") + 1], "kokoro")
                path = Path(argv[argv.index("--output") + 1])
                if failure == "empty":
                    path.write_bytes(b"")
                else:
                    with wave.open(str(path), "wb") as stream:
                        stream.setparams((1, 2, 24000, 0, "NONE", "not compressed"))

            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as tmp:
                output = Path(tmp) / "voice.wav"
                with self.assertRaises((ValueError, EOFError)):
                    voice.tts_segment("Speech", "af_heart", output, python="python",
                                      models="models", runner=runner)
                self.assertFalse(output.exists())
                self.assertFalse(output.with_suffix(".kokoro.wav").exists())

    def test_two_pass_normalization(self):
        measurements = {
            "input_i": "-18", "input_tp": "-4", "input_lra": "2",
            "input_thresh": "-28", "target_offset": "0.1",
        }
        commands = []

        def runner(argv, *, input=None):
            commands.append(argv)
            if argv[-1] == "-":
                return subprocess.CompletedProcess(
                    argv, 0, stdout="", stderr=json.dumps(measurements),
                )
            with wave.open(str(argv[-1]), "wb") as stream:
                stream.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
                stream.writeframes(b"\x01\x00" * (48000 * 22))
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

        records = [{"duration_seconds": n} for n in (4, 7, 7, 3)]
        pending = iter(records)
        generated = []

        def synthesize_segment(text, selected_voice, output, **options):
            record = dict(next(pending), engine=options["provider"],
                          voice=selected_voice, speed=options["speed"])
            output = Path(output)
            self.assertEqual(output.parent.name, "voices")
            self.assertTrue(output.parent.is_dir())
            generated.append(output)
            with wave.open(str(output), "wb") as stream:
                stream.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                stream.writeframes(
                    b"\x00\x20\x00\xe0" *
                    (12000 * record["duration_seconds"])
                )
            return record

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(voice, "tts_segment", side_effect=synthesize_segment), \
             patch.object(voice, "catalog", return_value={
                 "total": 54, "american_english": ["af_heart"], "kokoro": "0.6.1",
             }), \
             patch.object(rotation, "digest", return_value="a" * 64), \
             patch.dict(os.environ, {"VIDEOFORGE_VOICE_HISTORY": str(Path(tmp) / "voice.jsonl")}), \
             patch.object(voice, "run", side_effect=runner):
            actual, total = voice.synthesize(
                brief(), Path(tmp), ffmpeg="ffmpeg",
                python="python", models="models",
            )
            self.assertEqual(len(generated), 4)
            self.assertFalse((Path(tmp) / "voices").exists())
            for index, record in enumerate(actual):
                self.assertEqual(record["file"], f"voice-{index}.wav")
                self.assertTrue((Path(tmp) / record["file"]).is_file())
        self.assertEqual(len(commands), 2)
        self.assertEqual(total, 22)
        self.assertEqual(actual[-1]["duration_seconds"], 3)
        for command in commands:
            graph = command[command.index("-filter_complex") + 1]
            self.assertIn("loudnorm=I=-14:TP=-2.0:LRA=11", graph)
        first = commands[0][commands[0].index("-filter_complex") + 1]
        second = commands[1][commands[1].index("-filter_complex") + 1]
        self.assertNotIn("measured_I=", first)
        self.assertNotIn("alimiter=", first)
        self.assertIn("alimiter=limit=0.794328234724:level=disabled", second)
        for parameter in (
            "measured_I=-18.0", "measured_TP=-4.0",
            "measured_LRA=2.0", "measured_thresh=-28.0",
            "offset=0.1", "linear=true",
        ):
            self.assertIn(parameter, second)
        self.assertEqual(commands[1][commands[1].index("-ar") + 1], "48000")
        self.assertEqual(commands[1][commands[1].index("-ac") + 1], "1")

    def test_evaluate_short_without_external_tools(self):
        value = brief()
        records = [{"duration_seconds": n} for n in (4, 7, 7, 3)]
        observations = []
        offset = 0.0
        for segment, record in zip(
            [value["hook"], *value["beats"], value["cta"]], records,
        ):
            vocabulary = subs.tokens(segment["text"])
            step = record["duration_seconds"] / len(vocabulary)
            observations.extend({
                "word": word, "start": offset + i * step,
                "end": offset + (i + 1) * step,
            } for i, word in enumerate(vocabulary))
            offset += record["duration_seconds"] + .15
        text = " ".join(segment["text"] for segment in [
            value["hook"], *value["beats"], value["cta"],
        ])
        aligned, _ = subs.align(text, observations)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "subtitles.ass"
            path.write_text(subs.ass(subs.segment_words(aligned, value, records)))
            groups = qa.ass_groups(path)
            coverage, cta, synchronization = qa.timestamp_checks(value, observations, groups)
            self.assertEqual(coverage, 1)
            self.assertAlmostEqual(cta, 3)
            self.assertLessEqual(synchronization["median_seconds"], .011)
            self.assertEqual(synchronization["matched_fraction"], 1)
            self.assertEqual(synchronization["mode"], "reread")
            self.assertEqual(synchronization["tolerated_differences"], [])
            shifted = [{**group, "start": group["start"] + .5} for group in groups]
            self.assertGreater(
                qa.timestamp_checks(value, observations, shifted)[2]["median_seconds"], .15,
            )
            missing_cta = observations[:-len(subs.tokens(value["cta"]["text"]))]
            coverage, cta, synchronization = qa.timestamp_checks(
                value, missing_cta, groups,
            )
            self.assertLess(coverage, 1)
            self.assertIsNone(cta)
            self.assertEqual(synchronization["status"], "fail")
            self.assertTrue(synchronization["value"].startswith("alignment_missing_words"))
            self.assertIsNone(synchronization["median_seconds"])
            self.assertEqual(synchronization["matched_fraction"], 0)
            self.assertFalse(qa.burned_subtitle_check(
                Path(tmp) / "video.mp4", "ffmpeg", None, groups, 4,
            )[0])

    def legacy_evaluate_short_fixture(self):
        value = brief()
        text = " ".join(segment["text"] for segment in [
            value["hook"], *value["beats"], value["cta"],
        ])
        observations = [
            {"word": word, "start": i * .3, "end": i * .3 + .2}
            for i, word in enumerate(subs.tokens(text))
        ]
        subtitles, _ = subs.align(text, observations)
        probe = (
            "Duration: 00:00:22.00\n"
            "Stream #0:0: Video: h264, yuv420p, 1080x1920, 30 fps\n"
            "Stream #0:1: Audio: aac, 48000 Hz, mono\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("hook.mp4", "one.jpg", "two.jpg"):
                write_media(root, name, name.encode())
            media = provenance.collect(value, root)
            records = [{"duration_seconds": n} for n in (4, 7, 7, 3)]
            visual_words = []
            offset = 0.0
            for segment, record in zip(
                [value["hook"], *value["beats"], value["cta"]], records,
            ):
                vocabulary = segment["text"].split()
                step = record["duration_seconds"] / len(vocabulary)
                visual_words.extend({
                    "word": word, "start": offset + i * step,
                    "end": offset + (i + 1) * step,
                } for i, word in enumerate(vocabulary))
                offset += record["duration_seconds"] + 0.15
            (root / "subtitles.ass").write_text(subs.ass(
                subs.segment_words(visual_words, value, records),
            ), encoding="utf-8")
            for integrated, peak, expected in (
                (-15, -1, True), (-13, -1, True),
                (-15.01, -1, False), (-12.99, -1, False),
                (-14, -.99, False),
            ):
                analysis = (
                    "Summary:\nIntegrated loudness:\n"
                    f"I: {integrated} LUFS\nTrue peak:\nPeak: {peak} dBFS\n"
                    "silence_start: 21.5\nsilence_end: 22.0\n"
                )
                images = iter((bytes(range(64)), bytes(reversed(range(64)))))

                def process(argv, **kwargs):
                    self.assertIsInstance(argv, list)
                    self.assertIs(kwargs["shell"], False)
                    if "-vf" in argv:
                        return subprocess.CompletedProcess(
                            argv, 0, stdout=next(images), stderr=b"",
                        )
                    return subprocess.CompletedProcess(
                        argv, 1, stdout="", stderr=probe,
                    )

                with self.subTest(integrated=integrated, peak=peak), \
                     patch.object(subprocess, "run", side_effect=process), \
                     patch.object(voice, "run", return_value=
                                  subprocess.CompletedProcess(
                                      [], 0, stdout="", stderr=analysis,
                                  )), \
                     patch.object(subs, "transcribe", return_value=observations):
                    result = qa.evaluate_short(
                        root / "rendering.mp4", ffmpeg="ffmpeg", brief=value,
                        media=media, voice_records=records, subtitles=subtitles,
                        python="python", models=root,
                    )
                checks = result["checks"]
                failures = {
                    name: item["value"] for name, item in checks.items()
                    if item["status"] == "fail"
                }
                self.assertEqual(
                    result["ok"], expected,
                    f"Contrôles en fail : {failures}",
                )
                for name in (
                    "duration", "dimensions", "fps", "final_silence",
                    "cta_duration", "intelligibility", "synchronization",
                    "distinct_images", "provenance", "no_music", "editorial",
                ):
                    self.assertEqual(checks[name]["status"], "ok", failures)
                self.assertEqual(checks["streams"]["status"], "ok")
                self.assertTrue(checks["streams"]["value"]["has_audio"])
                self.assertTrue(checks["streams"]["value"]["has_video"])
                self.assertEqual(checks["provenance"]["status"], "ok")
                self.assertEqual(
                    checks["provenance"]["value"],
                    short.relative_report(media, media, value),
                )
                self.assertNotIn(str(root), json.dumps(result))
                self.assertEqual(checks["intelligibility"]["value"], 1)
                self.assertEqual(checks["synchronization"]["value"], 0)
                self.assertEqual(checks["cta_duration"]["value"], 3)

    def test_successful_manifest_and_cached_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            value = brief()
            for name in ("hook.mp4", "one.jpg", "two.jpg"):
                write_media(root, name, name.encode())
            source = root / "brief.json"
            source.write_text(json.dumps(value))
            text = " ".join(segment["text"] for segment in [
                value["hook"], *value["beats"], value["cta"],
            ])
            observations = [
                {"word": word, "start": i * .3, "end": i * .3 + .2}
                for i, word in enumerate(subs.tokens(text))
            ]
            records = [{"duration_seconds": n} for n in (4, 7, 7, 3)]

            def render(argv, **kwargs):
                Path(argv[-1]).write_bytes(b"encoded fixture")

            with patch.object(short, "executable", return_value="tool"), \
                 patch.object(voice, "synthesize", return_value=(records, 21.95)), \
                 patch.object(subprocess, "run", return_value=
                              subprocess.CompletedProcess(
                                  [], 1, stdout="",
                                  stderr="Duration: 00:00:10.00",
                              )), \
                 patch.object(subs, "transcribe", return_value=observations), \
                 patch.object(voice, "run", side_effect=render), \
                 patch.object(render_journal, "JOURNAL", root / "journal.jsonl"), \
                 patch.object(qa, "evaluate_short", return_value={"ok": True}):
                result = short.render_short(
                    source, root / "out", execute=True, technical_demo=True, models=root,
                )
            manifest_path = root / "out/manifest.json"
            video_path = root / "out/video.mp4"
            manifest_before = manifest_path.read_bytes()
            video_before = video_path.read_bytes()
            manifest = json.loads(manifest_before)
            self.assertIs(manifest["published"], False)
            self.assertEqual(manifest["purpose"], "technical_demo")
            self.assertEqual(manifest["commercial_status"], "BLOCKED")
            self.assertIs(manifest["publishable"], False)
            self.assertIs(result["manifest"]["published"], False)
            self.assertEqual(manifest["video_sha256"], provenance.digest(video_path))
            collected = provenance.collect(value, root)
            self.assertEqual(
                manifest["inputs"],
                short.relative_report(collected, collected, value),
            )
            self.assertNotIn(str(root), json.dumps(manifest))
            with patch.object(voice, "synthesize", side_effect=AssertionError):
                with self.assertRaisesRegex(ValueError, "^render_journal_mismatch$"):
                    short.render_short(source, root / "out", execute=True, technical_demo=True)
            self.assertEqual(manifest_before, manifest_path.read_bytes())
            self.assertEqual(video_before, video_path.read_bytes())

    def test_cta_text_is_not_interpolated_into_filter(self):
        value = brief()
        value["cta"]["text"] = "Owner's text: 100% {example}; [label]"
        media = [{"file": name} for name in ("hook.mp4", "one.jpg", "two.jpg")]
        records = [{"duration_seconds": n} for n in (4, 7, 7, 3)]
        command = compose.argv("ffmpeg", media, records, "/tmp/work", value)
        graph = command[command.index("-filter_complex") + 1]
        self.assertNotIn(value["cta"]["text"], graph)
        self.assertEqual(graph.count("drawtext=textfile="), 5)
        self.assertEqual(graph.count("expansion=none"), 5)
        self.assertIn("fontsize=96", graph)
        self.assertIn("fontsize=40", graph)
        self.assertIn("text_align=C", graph)
        self.assertIn("fontcolor=0xE8492B", graph)
        self.assertIn("y=260", graph)
        self.assertIn("fontsize=88:borderw=6", graph)
        self.assertIn("fontfile=", graph)
        self.assertNotIn("DejaVu Sans Mono", graph)
        self.assertIn("enable='lt(t,4)'", graph)

    def test_visual_segments_gaps_and_cta(self):
        value = brief()
        value["hook"]["text"] = "H2.0 40 oz owner's cup"
        value["beats"][0]["text"] = "A separate segment"
        value["beats"][1]["text"] = "Last pink"
        value["cta"]["text"] = "Read the full guide. Link in bio."
        records = [{"duration_seconds": n} for n in (4, 7, 7, 3)]
        words = []
        offset = 0.0
        for segment, record in zip(
            [value["hook"], *value["beats"], value["cta"]], records,
        ):
            vocabulary = segment["text"].split()
            step = record["duration_seconds"] / len(vocabulary)
            for i, word in enumerate(vocabulary):
                words.append({
                    "word": word, "start": offset + i * step,
                    "end": offset + i * step + min(0.1, step),
                })
            offset += record["duration_seconds"] + 0.15
        tagged = subs.segment_words(words, value, records)
        output = subs.ass(tagged)
        self.assertIn("H2.0", output)
        self.assertIn("OWNER'S", output)
        self.assertNotIn("READ", output)
        self.assertNotIn("PINK {\\c&H00FFFFFF&}READ", output)
        assets = compose.text_assets(value)
        self.assertLessEqual(len(assets["cta.txt"].splitlines()), 3)
        self.assertEqual(
            " ".join(assets["hook.txt"].splitlines()),
            value["hook"]["text"].upper(),
        )
        self.assertLessEqual(len(assets["hook.txt"].splitlines()), 3)
        self.assertTrue(all(
            len(line) <= 16 for line in assets["hook.txt"].splitlines()
        ))
        self.assertEqual(assets["brand.txt"] + assets["brand_wave.txt"], "VIDEOFORGE")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "subtitles.ass"
            path.write_text(output, encoding="utf-8")
            checks = qa.subtitle_checks(path, value, records)
            self.assertTrue(all(ok for ok, _ in checks.values()), checks)
            # A missing group must be detected from actual ASS intervals.
            lines = output.splitlines()
            damaged = [
                line for line in lines
                if not (line.startswith("Dialogue:") and
                        "segment_1" in line)
            ]
            path.write_text("\n".join(damaged), encoding="utf-8")
            self.assertFalse(qa.subtitle_checks(
                path, value, records,
            )["subtitle_gaps"][0])
            path.write_text(
                output.replace(",80,80,400,1", ",80,80,640,1"),
                encoding="utf-8",
            )
            self.assertFalse(qa.subtitle_checks(
                path, value, records,
            )["subtitle_position"][0])
            path.write_text(
                output + "Dialogue: 0,0:00:18.45,0:00:19.00,"
                "Default,segment_3,0,0,0,,READ\n",
                encoding="utf-8",
            )
            self.assertFalse(qa.subtitle_checks(
                path, value, records,
            )["cta_without_subtitles"][0])
            path.write_text(
                output.replace("H2.0", "H2.0 READ"),
                encoding="utf-8",
            )
            self.assertFalse(qa.subtitle_checks(
                path, value, records,
            )["subtitle_segments"][0])

    def test_card_capacity_validation(self):
        for field, width, maximum in (
            ("hook", 16, 3), ("cta", 18, 3), ("disclosure", 38, 4),
        ):
            for text in ("X" * (width + 1),
                         " ".join(["X" * width] * (maximum + 1))):
                value = brief()
                if field == "disclosure":
                    value[field] = text
                else:
                    value[field]["text"] = text
                with self.subTest(field=field, text=text):
                    with self.assertRaisesRegex(
                        ValueError, f"{field}: maximum {maximum} lines of {width}",
                    ):
                        short.validate_brief(value)
        value = brief()
        value["cta"]["text"] = "A" * 18 + " " + "B" * 18 + " " + "C" * 18
        short.validate_brief(value)
        self.assertEqual(len(compose.text_assets(value)["cta.txt"].splitlines()), 3)

    def test_dry_run_rejects_card_overflow_before_media(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "brief.json"
            value = brief()
            value["hook"]["text"] = "X" * 17
            source.write_text(json.dumps(value))
            with patch.object(provenance, "collect") as collect:
                with self.assertRaisesRegex(ValueError, "hook: maximum"):
                    short.render_short(source, Path(tmp) / "out")
                collect.assert_not_called()

    def test_font_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            font = Path(tmp) / "selected-bold.ttf"
            font.write_bytes(b"font selection fixture")
            with patch.dict(os.environ, {"TWPIPE_FONT": str(font)}):
                self.assertEqual(compose.resolve_font(), str(font))
                with self.assertRaisesRegex(ValueError, "Font file unavailable"):
                    compose.resolve_font(str(Path(tmp) / "missing.ttf"))
            media = [{"file": name} for name in ("hook.mp4", "one.jpg", "two.jpg")]
            records = [{"duration_seconds": n} for n in (4, 7, 7, 3)]
            command = compose.argv(
                "ffmpeg", media, records, tmp, brief(), font=font,
            )
            graph = command[command.index("-filter_complex") + 1]
            self.assertEqual(
                graph.count("fontfile=" + compose.filter_path(font)), 5,
            )

    def test_subtitle_width_and_scaled_long_word(self):
        with self.assertRaisesRegex(ValueError, "exceeds 16"):
            subs.ass([{
                "word": "SUPERCALIFRAGILISTIC", "start": 0, "end": 1,
            }])

    def test_subtitle_width_strict_groups(self):
        value = brief()
        value["beats"][0]["text"] = (
            "A MORE ERGONOMIC HANDLE AND COMPATIBILITY"
        )
        records = [{"duration_seconds": n} for n in (4, 7, 7, 3)]
        words = []
        offset = 0.0
        for segment, record in zip(
            [value["hook"], *value["beats"], value["cta"]], records,
        ):
            vocabulary = segment["text"].split()
            step = record["duration_seconds"] / len(vocabulary)
            words.extend({
                "word": word, "start": offset + i * step,
                "end": offset + (i + 1) * step,
            } for i, word in enumerate(vocabulary))
            offset += record["duration_seconds"] + 0.15
        output = subs.ass(subs.segment_words(words, value, records))
        self.assertIn("WrapStyle: 2", output)
        self.assertNotIn("\\fscx", output)
        self.assertNotIn("A MORE ERGONOMIC HANDLE AND", output)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "subtitles.ass"
            path.write_text(output, encoding="utf-8")
            checks = qa.subtitle_checks(path, value, records)
            self.assertTrue(all(ok for ok, _ in checks.values()), checks)
            self.assertEqual(
                checks["subtitle_width"], (True, 16),
            )
            for damaged in (
                output.replace("COMPATIBILITY", "SUPERCALIFRAGILISTIC"),
                output.replace("WrapStyle: 2", "WrapStyle: 0"),
                output.replace("COMPATIBILITY", "{\\fscx20}COMPATIBILITY"),
            ):
                path.write_text(damaged, encoding="utf-8")
                self.assertFalse(qa.subtitle_checks(
                    path, value, records,
                )["subtitle_width"][0])

    def test_preserved_display_punctuation(self):
        aligned, coverage = subs.align("H2.0 40 oz owner's", [
            {"word": "H2", "start": 0, "end": .2},
            {"word": "0", "start": .2, "end": .4},
            {"word": "40", "start": .4, "end": .6},
            {"word": "oz", "start": .6, "end": .8},
            {"word": "owner's", "start": .8, "end": 1},
        ])
        self.assertEqual(coverage, 1)
        self.assertEqual(
            [word["word"] for word in aligned],
            ["H2.0", "40", "oz", "owner's"],
        )

    def test_disclosure_contrast(self):
        def luminance(rgb):
            channels = [value / 255 for value in rgb]
            linear = [
                value / 12.92 if value <= .04045
                else ((value + .055) / 1.055) ** 2.4
                for value in channels
            ]
            return sum(a * b for a, b in zip(linear, (.2126, .7152, .0722)))
        contrast = (1.0 + .05) / (luminance((0x16, 0x18, 0x1D)) + .05)
        self.assertGreaterEqual(contrast, 4.5)

    def test_no_shell_true_in_sources(self):
        import ast
        root = Path(__file__).resolve().parents[1]
        sources = [
            *(root / "twpipe/videoforge").rglob("*.py"),
            *(root / "tools").glob("vf_*.py"),
        ]
        self.assertTrue(sources)
        for path in sources:
            with self.subTest(path=path.name):
                tree = ast.parse(path.read_text(encoding="utf-8"))
                for node in ast.walk(tree):
                    if isinstance(node, ast.keyword) and node.arg == "shell":
                        self.assertIsInstance(node.value, ast.Constant)
                        self.assertIs(node.value.value, False)

    def test_audio_correction_copies_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "rendering.mp4"
            video.write_bytes(b"original")
            commands = []

            def runner(argv):
                commands.append(argv)
                Path(argv[-1]).write_bytes(b"corrected")

            with patch.object(voice, "run", side_effect=runner):
                voice.correct_encoded_audio(
                    video, ffmpeg="ffmpeg", integrated=-14.0, peak=-0.4,
                )
            command = commands[0]
            self.assertEqual(command[command.index("-c:v") + 1], "copy")
            self.assertEqual(command[command.index("-b:a") + 1], "192k")
            self.assertIn("volume=-1.60000000dB", command[command.index("-af") + 1])
            self.assertEqual(video.read_bytes(), b"corrected")

    def test_real_render(self):
        required = ("TWPIPE_FFMPEG", "TWPIPE_TTS_PYTHON", "TWPIPE_TTS_MODELS")
        if not all(os.environ.get(name) for name in required):
            self.skipTest("Local FFmpeg, TTS Python and models required")
        ffmpeg = os.environ["TWPIPE_FFMPEG"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "media").mkdir()
            commands = [
                ["-f", "lavfi", "-i", "testsrc2=s=1080x1920:r=30",
                 "-t", "8", "-c:v", "libx264", str(root / "media/hook.mp4")],
                ["-f", "lavfi", "-i", "testsrc2=s=640x480",
                 "-frames:v", "1", str(root / "media/p1.png")],
                ["-f", "lavfi", "-i", "color=c=blue:s=640x480",
                 "-frames:v", "1", str(root / "media/p2.png")],
                ["-f", "lavfi", "-i", "testsrc=s=640x480",
                 "-frames:v", "1", str(root / "media/p3.png")],
            ]
            for command in commands:
                subprocess.run(
                    [ffmpeg, "-hide_banner", "-nostdin", "-y", "-filter_threads", "2",
                     "-threads", "2", *command[:-1], "-threads", "2", command[-1]],
                    shell=False, check=True, capture_output=True, timeout=180,
                )
            for name in (
                "media/hook.mp4", "media/p1.png", "media/p2.png", "media/p3.png",
            ):
                path = root / name
                Path(str(path) + ".provenance.json").write_text(json.dumps({
                    "source": "generated_local", "license": "generated test",
                    "url": None, "author": None, "authorized": True,
                    "sha256": provenance.digest(path),
                }))
            value = {
                "post_id": "silver-river-canary-0001",
                "asin": "B000000001",
                "product_name": "Silver River Water Tumbler",
                "source_text": (
                    "The Silver River Water Tumbler is worth a look. "
                    "The 40 oz capacity means you can fill it in the morning and "
                    "still have ice water at your desk well into the evening. "
                    "The update adds a more ergonomic handle and a narrower base "
                    "for better cup holder compatibility. "
                    "The Peony color is a soft blush pink. "
                    "The finish is smooth and easy to wipe clean. "
                    "Is the Silver River worth the hype? "
                    "Read the full guide."
                ),
                "hook": {
                    "text": "Is the Silver River worth the hype?",
                    "voice": "af_heart",
                    "clip": "media/hook.mp4",
                },
                "beats": [
                    {
                        "text": (
                            "The 40 oz capacity means you can fill it in the "
                            "morning and still have ice water at your desk "
                            "well into the evening."
                        ),
                        "voice": "af_heart",
                        "image": "media/p1.png",
                    },
                    {
                        "text": (
                            "The update adds a more ergonomic handle and a "
                            "narrower base for better cup holder compatibility."
                        ),
                        "voice": "af_heart",
                        "image": "media/p2.png",
                    },
                    {
                        "text": (
                            "The Peony color is a soft blush pink. "
                            "The finish is smooth and easy to wipe clean."
                        ),
                        "voice": "af_heart",
                        "image": "media/p3.png",
                    },
                ],
                "cta": {
                    "text": "Read the full guide. Link in bio.",
                    "voice": "af_heart",
                },
                "disclosure": (
                    "Disclosure: This demo contains partner links."
                ),
            }
            source = root / "brief.json"
            source.write_text(json.dumps(value))
            output = root / "out"
            journal = render_journal.JOURNAL
            original_journal = journal.read_bytes() if journal.exists() else None
            temporary_journal = root / "journal.jsonl"
            with patch.object(render_journal, "JOURNAL", temporary_journal):
                result = short.render_short(source, output, execute=True, technical_demo=True)
            self.assertEqual(
                journal.read_bytes() if journal.exists() else None, original_journal,
            )
            self.assertEqual(len(temporary_journal.read_bytes().splitlines()), 1)
            self.assertTrue(result["qa"]["ok"], result)
            self.assertTrue((output / "video.mp4").is_file())
            self.assertTrue((output / "manifest.json").is_file())
            manifest = result["manifest"]
            self.assertEqual(manifest["tempo"], 1.0)
            self.assertEqual(manifest["tempo_reason"], "natural")
            for segment in manifest["voices"]:
                self.assertEqual(segment["ffmpeg_tempo"], 1.0)
                self.assertEqual(segment["natural_duration_seconds"], segment["duration_seconds"])
            self.assertEqual(manifest["voice"]["listening_state"], "pending_human")
            self.assertEqual(manifest["voice"]["status"], manifest["voices"][0]["status"])
            self.assertEqual(manifest["voice"]["selection_reason"], "technical_unvalidated")
            self.assertEqual(manifest["voice"]["engine"], "kokoro")
            self.assertEqual({segment["effective_voice"] for segment in manifest["voices"]},
                             {"af_heart"})
            self.assertRegex(manifest["voice"]["model_sha256"], r"^[0-9a-f]{64}$")
            before = (output / "video.mp4").read_bytes()
            with self.assertRaisesRegex(ValueError, "^render_journal_mismatch$"):
                short.render_short(source, output, execute=True, technical_demo=True)
            self.assertEqual(before, (output / "video.mp4").read_bytes())


if __name__ == "__main__":
    unittest.main()
