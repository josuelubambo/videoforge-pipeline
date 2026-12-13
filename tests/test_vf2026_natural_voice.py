"""Regression coverage for the private C01 narration path."""
from array import array
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import random
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import wave

from tools import vf_narration
from twpipe.swarm import social
from twpipe.videoforge import storyboard_render as render, subs, voice, voice_check

FFMPEG = os.environ.get("TWPIPE_FFMPEG", "/usr/bin/ffmpeg")
FIXTURE = Path("tests/fixtures/pilots/pilote-1-montage.json")
MODEL = "a" * 64


def sine(amplitude, *, long_gap=False, cut=False, fade=True):
    rate = 16000
    for index in range(2 * rate):
        if not cut and (index < rate / 10 or index >= 1.9 * rate):
            yield 0
        elif long_gap and .6 * rate <= index < 1.4 * rate:
            yield 0
        else:
            # Give the normal file edges a 20 ms fade; cut=True reaches the file edge.
            gain = 1 if cut or not fade else min(1, (index - 1600) / 320, (30400 - index) / 320)
            yield min(32767, max(-32768, round(gain * amplitude * math.sin(index * math.tau * 440 / rate))))


def pcm(path, samples, rate=16000):
    with wave.open(str(path), "wb") as output:
        output.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        output.writeframes(array("h", samples).tobytes())


class NaturalNarrationTests(unittest.TestCase):
    def test_tempo_ceiling_and_global_plan(self):
        scenes = [dict(duration=dict(min=1, max=20)) for _ in range(2)]
        frames = [(0, 60), (60, 720)]
        for tempo in (1.09, 1.30):
            with self.subTest(tempo=tempo), self.assertRaisesRegex(ValueError, "tempo_out_of_range"):
                render.fit_windows(scenes, frames, [], tempo=tempo)
        for duration, expected in ((7., 1.), (8.3, 1.04)):
            records = [dict(duration_seconds=duration) for _ in range(3)]
            tempo, timeline = render.narration_plan(scenes, frames, records, [0, 0, 0], True)
            self.assertEqual((tempo, timeline), (expected, frames))
        with self.assertRaisesRegex(ValueError, r"narration_too_long: required=.*available=24"):
            render.narration_plan(scenes, frames, [dict(duration_seconds=10)] * 3, [0, 0, 0], True)
        with self.assertRaisesRegex(ValueError, "narration_too_long"):
            render.fit_windows(scenes, frames, [dict(duration_seconds=10)] * 3, tempo=1.08)

    def test_selected_tempo_has_a_reason_in_narration_report(self):
        document = render.storyboard.load_storyboard(FIXTURE)
        tts_record = dict(duration_seconds=3.04, engine="kokoro", voice="af_bella", speed=1.0)
        loudness = dict(output_i=-14, output_tp=-2, output_lra=2, output_thresh=-24, target_offset=0)
        with tempfile.TemporaryDirectory() as tmp, patch.object(voice, "catalog", return_value={
            "kokoro": "0.6.1",
        }), patch.object(render.provenance, "digest", return_value=MODEL), patch.object(
            voice, "tts_segment", side_effect=lambda *args, **kwargs: tts_record.copy(),
        ), patch.object(render, "assembly", return_value=Path(tmp) / "speech.wav") as assemble, patch.object(
            render, "ffmpeg_audio", return_value=SimpleNamespace(stderr=json.dumps(loudness)),
        ):
            _, _, _, _, report = render.narration(
                document, render.visual.frame_plan(document["scenes"]), Path(tmp),
                binary=FFMPEG, python="", models="", threads=1,
                owner={"params": {"speed": 1.0}}, trial=vf_narration.profile(None, document),
            )
        self.assertEqual(report["tempo"], 1.04)
        self.assertEqual(report["tempo_reason"], "fit_narration_windows")
        self.assertEqual(assemble.call_args.args[7], 1.04)

    def test_pending_pronunciation_rejected_on_render_path(self):
        document = render.storyboard.load_storyboard(FIXTURE)
        with patch.object(voice, "catalog", return_value={"kokoro": "0.6.1"}), patch.object(
            render.provenance, "digest", return_value=MODEL,
        ), patch.dict(os.environ, {"VIDEOFORGE_BRAND_LEXICON": ""}):
            with self.assertRaisesRegex(ValueError, "^brand_pronunciation_unqualified$"):
                render.narration(document, [], Path("."), binary="", python="", models="",
                                 threads=1, owner={"params": {"speed": 1.0}})

    def test_voice_identity_checks_all_fields(self):
        expected = ("kokoro", "af_bella", MODEL, 1.0)
        base = dict(zip(("engine", "voice", "model_sha256", "speed"), expected))
        voice.require_one_voice([base, base], expected)
        for field in base:
            mixed = {**base, field: None}
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "voice_mix_detected"):
                voice.require_one_voice([base, mixed], expected)

    def test_fallback_restarts_and_keeps_rotation_speed(self):
        document = render.storyboard.load_storyboard(FIXTURE)
        document["purpose"] = "technical_demo"
        calls = []

        def segment(text, speaker, path, **options):
            calls.append((text, speaker, options["speed"]))
            if text == document["disclosure"]["text"] and options["provider"] == "kokoro":
                raise ValueError("fixture failure")
            return dict(duration_seconds=1, engine=options["provider"], voice=speaker,
                        speed=options["speed"])

        with tempfile.TemporaryDirectory() as tmp, patch.object(voice, "catalog", return_value={
            "kokoro": "0.6.1", "piper": "1.0", "american_english": ["af_heart", "af_bella"],
        }), patch.object(voice.rotation, "select", return_value=("af_heart", "af_bella", "fixture")), patch.object(
            render.provenance, "digest", return_value=MODEL,
        ), patch.object(voice.rotation, "history", return_value=[]), patch.object(
            voice.rotation, "append",
        ) as rotation_write, patch.object(voice, "tts_segment", side_effect=segment), patch.object(
            render, "assembly", side_effect=ValueError("assembly reached"),
        ) as assembly:
            with self.assertRaisesRegex(ValueError, "assembly reached"):
                render.narration(document, render.visual.frame_plan(document["scenes"]), Path(tmp),
                                 binary="", python="", models="", threads=1)
        self.assertEqual([speaker for _, speaker, _ in calls],
                         ["af_heart"] * 2 + ["af_bella"] * 2 + ["en_US-libritts-high:0"] * 8)
        self.assertEqual(calls[0][0], calls[2][0])
        self.assertEqual(calls[0][0], calls[4][0])
        self.assertEqual({speed for _, _, speed in calls}, {voice.ROTATION_SPEED})
        self.assertEqual({item["engine"] for item in assembly.call_args.args[4]}, {"piper"})
        rotation_write.assert_not_called()

    def test_trial_cannot_enter_render_cache_or_outbox(self):
        trial = dict(purpose="voice_trial", publishable=False, published=False, qa={"ok": True})
        self.assertFalse(render.private_cache(trial))
        with self.assertRaisesRegex(social.Rejection, "statut_commercial_interdit"):
            social.verify_commercial_manifest(trial)
        claimed = dict(trial, commercial_status="PASS", platform="shorts",
                       product={"asin": "B000000001"},
                       product_media_ready={"status": "PRODUCT_MEDIA_READY", "ready": True,
                                            "asin": "B000000001", "reasons": []})
        with self.assertRaisesRegex(social.Rejection, "product_media_ready_invalide"):
            social.verify_commercial_manifest(claimed)
        with tempfile.TemporaryDirectory() as tmp, patch.object(vf_narration, "ROOT", Path(tmp)):
            for path in ("essais/renders/trial.wav", "essais/outbox/trial.wav", "outbox/trial.wav"):
                with self.subTest(path=path), self.assertRaisesRegex(ValueError, "voice_trial_output_forbidden"):
                    vf_narration.generate(Path(tmp) / "brief.json", Path(tmp) / path, None,
                                          binary=FFMPEG, python="", models="", threads=1)

    def test_trial_refuses_segment_identifiers_that_escape_work_directory(self):
        document = render.storyboard.load_storyboard(FIXTURE)
        document["disclosure"]["narration"]["segment_id"] = "../../renders/forbidden"
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            self.enterContext(patch.object(vf_narration, "ROOT", workspace))
            self.enterContext(patch.object(render, "ROOT", workspace))
            root = workspace / "essais"
            root.mkdir()
            brief = root / "storyboard.json"
            brief.write_text(json.dumps(document))
            with self.assertRaisesRegex(ValueError, "^voice_trial_segment_id$"):
                vf_narration.generate(brief, root / "trial.wav", None, binary=FFMPEG,
                                      python="", models="", threads=1)
            self.assertEqual(list(root.iterdir()), [brief])

    def test_voice_filter_graph_uses_one_tempo_and_no_effect(self):
        records = [{}, {}]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sample = root / "speech.wav"
            pcm(sample, sine(6000))
            with patch.object(render, "ffmpeg_audio", wraps=render.ffmpeg_audio) as ffmpeg:
                render.assembly(FFMPEG, 1, root, [sample, sample], records, [(0, 120)],
                                [.08, 0], 1.04, True)
            graphs = " ".join(call.args[-1] for call in ffmpeg.call_args_list)
        self.assertEqual(graphs.count("atempo=1.04000000"), 2)
        self.assertEqual({item["ffmpeg_tempo"] for item in records}, {1.04})
        for forbidden in ("asetrate", "rubberband", "aecho", "chorus", "flanger", "vibrato", "tremolo"):
            self.assertNotIn(forbidden, graphs)

    def test_word_gap_requires_measured_pcm_silence(self):
        edges = [dict(word="first", start=.2, end=1), dict(word="second", start=1, end=1.8)]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "signal.wav"
            pcm(path, sine(10000))
            self.assertEqual(render.measured_word_gaps(path, edges), (edges, []))
            pcm(path, sine(10000, long_gap=True))
            refined, gaps = render.measured_word_gaps(path, edges)
        self.assertEqual(len(gaps), 1)
        self.assertAlmostEqual(refined[0]["end"], .605, places=3)
        self.assertAlmostEqual(refined[1]["start"], 1.395, places=3)
        self.assertEqual(edges[0]["end"], 1)

    def test_internal_speech_cuts_away_from_declared_boundaries(self):
        self.check_boundary_signal(
            (0 if 13000 <= index < 19400 else value
             for index, value in enumerate(sine(10000, fade=False))),
            end=.91, start=1.09, crossing=dict(word="Precision", start=.4, end=1.1),
            expected_crossings=[.91, 1.0, 1.09], expected_cuts=[.1, .8125, 1.2125, 1.9],
            disclosure_start=1.4,
        )

    def test_speech_level_step_can_still_end_in_a_hard_cut(self):
        rate = 16000
        # Approximately −35 dBFS, then −41 dBFS right up to the cut.
        strong = [580] * 160
        weak = [290] * 40
        silence = [0] * 320
        signal = strong + weak + silence + weak + strong
        cuts = voice_check.abrupt_edges(signal, 1, rate, 32768, 80, 184)
        self.assertEqual(cuts, [200 / rate, 520 / rate])

    def test_verif1_exact_pcm_cut_in_both_directions(self):
        # The internal cut is identical to VERIF1. Apply fades only at the
        # file ends to verify that the internal edges alone produce FAIL.
        self.check_boundary_signal(
            (0 if 13000 <= index < 19400 else value
             for index, value in enumerate(sine(10000))),
            end=.91, start=1.09, crossing=dict(word="Precision", start=.4, end=1.1),
            expected_crossings=[.91, 1.0, 1.09], expected_cuts=[.8125, 19401 / 16000],
            disclosure_start=1.4,
        )

    def test_verif2_two_steps_then_hard_cut_in_both_directions(self):
        signal = []
        stop, resume = 13000, 19400
        for index in range(32000):
            if index < 1600 or stop <= index < resume or index >= 30400:
                signal.append(0)
                continue
            gain = min(1, (index - 1600) / 320, (30400 - index) / 320)
            if index >= resume:
                gain = min(gain, (index - resume) / 320)
            if stop - 80 <= index < stop - 40:
                gain *= .55
            elif stop - 40 <= index < stop:
                gain *= .30
            phase = (index - stop + 1) * math.tau * 440 / 16000
            signal.append(round(11000 * gain * math.cos(phase)))
        self.assertEqual(signal[stop - 1:stop + 1], [3300, 0])
        for samples, cut in ((signal, stop), (signal[::-1], len(signal) - stop)):
            with self.subTest(cut=cut):
                self.check_boundary_signal(
                    samples, end=.91, start=1.09,
                    crossing=dict(word="Precision", start=.4, end=1.1),
                    expected_crossings=[.91, 1.0, 1.09], expected_cuts=[cut / 16000],
                    disclosure_start=1.4,
                )

    def test_verif3_one_intermediate_sample_in_both_directions(self):
        stop, resume = 13000, 19400
        signal = [round(value * max(0, min(1, (index - resume) / 320)))
                  if index >= stop else value
                  for index, value in enumerate(sine(11000))]
        signal[stop - 2:stop] = [3251, 100]
        self.assertEqual(signal[stop - 2:stop + 1], [3251, 100, 0])
        for samples, edge in ((signal, stop), (signal[::-1], len(signal) - stop)):
            with self.subTest(edge=edge):
                self.check_boundary_signal(
                    samples, end=.91, start=1.09,
                    crossing=dict(word="Precision", start=.4, end=1.1),
                    expected_crossings=[.91, 1.0, 1.09], expected_cuts=[edge / 16000],
                )

    def test_verif4_exact_pcm_ceiling_in_both_directions(self):
        self.check_pcm_ceiling(27750, 97, Fraction(14336))

    def test_pcm_ceiling_across_sample_rates_and_distances(self):
        for rate, distances in (
            (16000, (3, 64, 127)),
            (22050, (1, 88, 176)),
            (24000, (1, 67, 191)),
            (27750, (2, 97, 221)),
            (44100, (2, 176, 352)),
            (48000, (9, 134, 259)),
        ):
            for distance in distances:
                with self.subTest(rate=rate, distance=distance):
                    quiet = Fraction(32768, 1000)
                    full_scale_frames = Fraction(8, 1000) * rate
                    ceiling = quiet + (32768 - quiet) * distance / full_scale_frames
                    self.check_pcm_ceiling(rate, distance, ceiling)

    def check_pcm_ceiling(self, rate, distance, ceiling):
        # An integer ceiling is tested exactly. A fractional ceiling, as at
        # 22.05 and 44.1 kHz, is bracketed by the two adjacent PCM16 values.
        text = "Acme Precision. " + render.storyboard.DISCLOSURE
        metrics = SimpleNamespace(stderr="Summary:\n I: -14.3 LUFS\n Peak: -2.0 dBFS\n")
        with tempfile.TemporaryDirectory() as tmp, patch.object(voice, "run", return_value=metrics):
            audio = Path(tmp) / "envelope.wav"
            for above in (False, True):
                signal = [0] * (rate // 100) + [40] * (rate // 50)
                signal[-distance - 1] = math.floor(ceiling) + above
                stop = len(signal)
                signal += [0] * (rate // 100)
                duration = len(signal) / rate
                manifest = dict(tempo=1, narration=[
                    dict(segment_id="synthetic", text=text, start=0, end=duration, ffmpeg_tempo=1),
                ])
                transcript = subs.Transcription(
                    [dict(word=word, start=0, end=duration) for word in text.split()], "fixture",
                )
                for direction, samples, edge in (
                    ("stop", signal, stop), ("resume", signal[::-1], len(signal) - stop),
                ):
                    with self.subTest(direction=direction, above=above), patch.object(
                        subs, "transcribe", return_value=transcript,
                    ):
                        pcm(audio, samples, rate)
                        result = voice_check.measure(audio, manifest, binary="", python="", models="fixture")
                        self.assertEqual(result["status"], "FAIL" if above else "PASS")
                        self.assertEqual(result["failures"], ["speech_cut_at_boundary"] if above else [])
                        self.assertEqual(result["speech_cut_points"], [edge / rate] if above else [])

    def test_generated_edges_at_the_pcm_envelope(self):
        rng = random.Random(20261119)
        rate, stop, resume = 16000, 13000, 19400
        floor = 32768 / 1000
        # PCM16 specification at 16 kHz: 128 frames to full scale.
        limits = [max(184, math.floor(floor + (32768 - floor) * distance / 128))
                  for distance in range(128)]
        base = [round(value * max(0, min(1, max(stop - index, index - resume) / 320)))
                for index, value in enumerate(sine(11000))]
        metrics = SimpleNamespace(stderr="Summary:\n I: -14.3 LUFS\n Peak: -2.0 dBFS\n")
        with patch.object(voice, "run", return_value=metrics):
            for shape in ("plateaus", "intermediate", "ramp", "noise"):
                for case in range(96):
                    length = rng.randint(8, 128)
                    probe = rng.randrange(length)
                    if shape == "plateaus":
                        pattern = []
                        while len(pattern) < length:
                            pattern.extend([rng.randint(34, 32767)] * rng.randint(1, 16))
                    elif shape == "intermediate":
                        count = rng.randint(1, length - 1)
                        pattern = [rng.randint(34, 183) for _ in range(count)]
                        pattern += [rng.randint(185, 32767)] * (length - count)
                        probe = count
                    elif shape == "ramp":
                        peak = rng.randint(1000, 32767)
                        pattern = [round(34 + (peak - 34) * d / (length - 1)) for d in range(length)]
                    else:
                        pattern = [rng.randint(34, 32767) for _ in range(length)]
                    # Clamp the background, then place the probe exactly one PCM
                    # count apart on either side of the decision boundary.
                    passage = [min(value, limit) for value, limit in zip(pattern[:length], limits)]
                    fails = case % 2 == 0
                    passage[probe] = limits[probe] + fails
                    signed = [value * rng.choice((-1, 1)) for value in passage]
                    signal = base.copy()
                    signal[stop - length:stop] = signed[::-1]
                    for samples, edge in ((signal, stop), (signal[::-1], len(signal) - stop)):
                        with self.subTest(shape=shape, case=case, edge=edge):
                            self.check_boundary_signal(
                                samples, end=.91, start=1.09,
                                crossing=dict(word="Precision", start=.4, end=1.1),
                                expected_crossings=[.91, 1.0, 1.09],
                                expected_cuts=[edge / rate] if fails else [],
                            )

    def test_hard_cut_near_file_edge_in_both_directions(self):
        rate = 16000
        onset = [0] * 80 + [200] * 40 + [400] * 40 + [800] * 20
        for signal in (onset, onset[::-1]):
            with self.subTest(edge=signal[0]):
                self.assertEqual(voice_check.abrupt_edges(signal, 1, rate, 32768, 80, 184),
                                 [80 / rate if signal[0] == 0 else 100 / rate])

    def test_natural_fade_and_asr_overlap_on_silence(self):
        # 11000 keeps the faded fixture within the sonie tolerance (10000 gives −15.1 LUFS).
        # Use the real end/start of the C01 pause and the observed "As" timestamps.
        self.check_boundary_signal(
            (round(value * max(0, min(1, max(13000 - index, index - 19400) / 320)))
             for index, value in enumerate(sine(11000))),
            end=.910125, start=1.130125, crossing=dict(word="Disclosure:", start=1.08, end=1.26),
            expected_crossings=[1.130125], expected_cuts=[],
        )

    def test_active_boundary_without_asr_overlap(self):
        self.check_boundary_signal(
            sine(10000), end=1.0, start=1.0,
            crossing=dict(word="Precision", start=.4, end=.8),
            expected_crossings=[], expected_cuts=[1.0],
        )

    def test_active_segment_join_away_from_pause_midpoint(self):
        self.check_boundary_signal(
            sine(10000), end=.91, start=1.09,
            crossing=dict(word="Precision", start=.4, end=.8),
            expected_crossings=[], expected_cuts=[.91, 1.0, 1.09],
        )

    def check_boundary_signal(self, signal, *, end, start, crossing,
                              expected_crossings, expected_cuts, disclosure_start=1.55):
        disclosure = render.storyboard.DISCLOSURE
        manifest = dict(tempo=1, narration=[
            dict(text="Acme Precision", segment_id="product", start=.1, end=end, ffmpeg_tempo=1),
            dict(text=disclosure, segment_id="disclosure", start=start, end=1.9, ffmpeg_tempo=1),
        ])
        transcript = [
            dict(word="Acme", start=.1, end=.3),
            dict(word="Precision", start=.4, end=.8),
            *[dict(word=word, start=disclosure_start, end=1.8) for word in disclosure.split()],
        ]
        transcript[2 if crossing["word"] == "Disclosure:" else 1] = crossing
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            subs, "transcribe", return_value=subs.Transcription(transcript, "fixture"),
        ):
            audio = Path(tmp) / "signal.wav"
            pcm(audio, signal)
            result = voice_check.measure(audio, manifest, binary=FFMPEG, python="", models="fixture")
        self.assertEqual(result["asr_boundary_crossings"], expected_crossings)
        self.assertEqual(len(result["speech_cut_points"]), len(expected_cuts))
        for measured, expected in zip(result["speech_cut_points"], expected_cuts):
            self.assertLessEqual(abs(measured - expected), 1 / 16000 + 1e-12)
        self.assertEqual("speech_cut_at_boundary" in result["failures"], bool(expected_cuts))
        self.assertEqual(result["status"], "FAIL" if expected_cuts else "PASS", result)

    def test_audio_thresholds_and_asr_unavailable(self):
        text = "Acme Precision. " + render.storyboard.DISCLOSURE
        manifest = dict(tempo=1, narration=[
            dict(text=text, segment_id="one", start=0, end=2, ffmpeg_tempo=1),
        ])
        observed = subs.Transcription(
            [dict(word=word, start=.1, end=1.8) for word in text.split()], "fixture",
        )
        with tempfile.TemporaryDirectory() as tmp:
            audio = Path(tmp) / "signal.wav"
            for name, amplitude, options, tempo, expected in (
                ("clean", 10000, {}, 1, None),
                ("clipped", 60000, {}, 1, "clipping"),
                ("loud", 28000, {}, 1, "integrated_lufs"),
                ("quiet", 500, {}, 1, "integrated_lufs"),
                ("accelerated", 10000, {}, 1.30, "tempo"),
                ("silence", 10000, {"long_gap": True}, 1, "internal_silence"),
                ("cut", 10000, {"cut": True}, 1, "possible_cut"),
            ):
                with self.subTest(name=name), patch.object(subs, "transcribe", return_value=observed):
                    pcm(audio, sine(amplitude, **options))
                    manifest["narration"][0]["ffmpeg_tempo"] = tempo
                    manifest["tempo"] = tempo
                    result = voice_check.measure(audio, manifest, binary=FFMPEG, python="", models="fixture")
                    self.assertEqual(result["status"], "FAIL" if expected else "PASS", result)
                    if expected:
                        self.assertIn(expected, result["failures"])
            pcm(audio, sine(10000))
            result = voice_check.measure(audio, manifest, binary=FFMPEG, python="", models=None)
            self.assertEqual(result["status"], "UNKNOWN", result)


if __name__ == "__main__":
    unittest.main()
