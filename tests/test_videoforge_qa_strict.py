"""Synthetic QA checks. No external tools are invoked by these tests.

Execution and independent review remain UNKNOWN until run by the orchestrator.
"""
import tempfile
import unittest
from pathlib import Path

from twpipe.videoforge import qa


class StrictQATests(unittest.TestCase):
    def test_card_final_run(self):
        background = bytes((22, 24, 29)) * 256
        picture = bytes((150, 100, 80)) * 256
        self.assertEqual(
            qa.card_duration_from_rgb(picture * 12 + background * 12), 3,
        )
        self.assertEqual(qa.card_duration_from_rgb(picture * 24), 0)
        short = qa.card_duration_from_rgb(picture * 20 + background * 4)
        self.assertLess(short, 2)
        self.assertEqual(
            qa.card_duration_from_rgb(background * 12 + picture), 0,
        )

    def test_card_requires_both_regions(self):
        frame = bytearray(bytes((22, 24, 29)) * 256)
        for y in range(8):
            for x in range(16):
                offset = (y * 16 + x) * 3
                frame[offset:offset + 3] = bytes((100, 100, 100))
        self.assertEqual(qa.card_duration_from_rgb(bytes(frame) * 12), 0)
        with self.assertRaises(ValueError):
            qa.card_duration_from_rgb(b"incomplete")

    def test_subtitle_control(self):
        self.assertTrue(qa.subtitle_difference_ok([
            {"d_sans": 10, "d_avec": 1, "reference_mad": 10},
        ]))
        for measurement in (
            {"d_sans": 10, "d_avec": 5, "reference_mad": 10},
            {"d_sans": 10, "d_avec": 1, "reference_mad": 2},
            {"d_sans": float("nan"), "d_avec": 1, "reference_mad": 10},
        ):
            self.assertFalse(qa.subtitle_difference_ok([measurement]))
        self.assertFalse(qa.subtitle_difference_ok([]))

    def test_multiple_streams(self):
        base = (
            "Duration: 00:00:22.00\n"
            "  Stream #0:0: Video: h264, yuv420p, 1080x1920, 30 fps\n"
            "  Stream #0:1(eng): Audio: aac, 48000 Hz, mono\n"
        )
        import hashlib
        with tempfile.TemporaryDirectory() as directory:
            voice = Path(directory) / "voice.wav"
            voice.write_bytes(b"synthetic voice")
            digest = hashlib.sha256(voice.read_bytes()).hexdigest()
            ok, value = qa.voice_track_measurement(base, voice, digest)
            self.assertTrue(ok)
            self.assertEqual(value["signal_analysis"], "UNKNOWN")
            for extra in (
                "  Stream #0:2: Audio: aac, 48000 Hz, stereo\n",
                "  Stream #0:2: Video: h264, 1080x1920\n",
            ):
                self.assertFalse(qa.voice_track_measurement(
                    base + extra, voice, digest,
                )[0])
            self.assertFalse(qa.voice_track_measurement(
                base, voice, "0" * 64,
            )[0])
            link = Path(directory) / "linked.wav"
            link.symlink_to(voice)
            linked_ok, linked_value = qa.voice_track_measurement(base, link)
            self.assertTrue(linked_ok)
            self.assertEqual(linked_value["voice_file_verified"], "UNKNOWN")
            self.assertIn("error", linked_value)
            self.assertFalse(qa.voice_track_measurement(base, link, digest)[0])

    def test_multiword_observations_keep_bounds(self):
        measured = qa.measured_words([
            {"word": "bonjour monde", "start": 1, "end": 3},
        ])
        self.assertEqual(len(measured), 2)
        self.assertTrue(all(
            item["start"] == 1 and item["end"] == 3
            and not item["timing_measured"] for item in measured
        ))

    def test_multiword_groups_excluded_and_cta_unknown(self):
        brief = {
            "hook": {"text": "bonjour monde"},
            "beats": [{"text": "voici demain"}],
            "cta": {"text": "suivez nous"},
        }
        groups = [
            {"segment": "segment_0", "words": ["bonjour", "monde"],
             "start": 0, "end": 1},
            {"segment": "segment_1", "words": ["voici", "demain"],
             "start": 2, "end": 3},
        ]
        observations = [
            {"word": "bonjour monde", "start": 0, "end": 1},
            {"word": "voici", "start": 2, "end": 2.4},
            {"word": "demain", "start": 2.5, "end": 3},
            {"word": "suivez nous", "start": 4, "end": 5},
        ]
        coverage, cta, measurement = qa.timestamp_checks(
            brief, observations, groups,
        )
        self.assertEqual(coverage, 1)
        self.assertIsNone(cta)
        self.assertEqual(measurement["excluded_groups"], 1)
        self.assertEqual(measurement["excluded_fraction"], .5)
        self.assertEqual(measurement["matched_groups"], 1)
        self.assertEqual(measurement["median_seconds"], 0)

    def test_individual_words_preserve_full_coverage(self):
        brief = {
            "hook": {"text": "bonjour"},
            "beats": [{"text": "demain"}],
            "cta": {"text": "suivez nous"},
        }
        observations = [
            {"word": "bonjour", "start": 0, "end": 1},
            {"word": "demain", "start": 2, "end": 3},
            {"word": "suivez", "start": 4, "end": 4.5},
            {"word": "nous", "start": 5, "end": 5.5},
        ]
        groups = [
            {"segment": "segment_0", "words": ["bonjour"],
             "start": 0, "end": 1},
            {"segment": "segment_1", "words": ["demain"],
             "start": 2, "end": 3},
        ]
        coverage, cta, measurement = qa.timestamp_checks(
            brief, observations, groups,
        )
        self.assertEqual(coverage, 1)
        self.assertEqual(cta, 1.5)
        self.assertEqual(measurement["excluded_groups"], 0)
        self.assertEqual(measurement["matched_fraction"], 1)
