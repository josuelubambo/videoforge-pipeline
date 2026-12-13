import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from twpipe.videoforge import lexicon, rotation, short, voice
from tests.test_videoforge_short import brief


MODEL_SHA = "a" * 64
EVIDENCE = {"approved_by": "Listener", "decision_statement": "I listened to the complete sample and approve its pronunciation.",
            "date": "2026-11-18"}


def qualified(voice_id):
    return dict(EVIDENCE, event="candidate_listening", candidate_status="qualified",
                voice_id=voice_id, model_sha256=MODEL_SHA, wav_sha256="b" * 64)


def accepted(voice_id, engine, digit):
    return dict(event="short_accepted", qa_ok=True, listening_state="pending_human",
                effective_voice=voice_id, engine=engine, video_sha256=digit * 64)


class VoicePolicyTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(root)
        self.history = self.root / "voices.jsonl"
        self.enterContext(patch.dict(os.environ, {
            "VIDEOFORGE_VOICE_HISTORY": str(self.history),
            "VIDEOFORGE_BRAND_LEXICON": "", "VIDEOFORGE_TTS_PROVIDER": "kokoro",
            "VIDEOFORGE_PIPER_SPEAKER": "0",
        }))

    def test_replays_accepted_effective_cycle_after_piper(self):
        candidates = rotation.CANDIDATES[:3]
        events = [qualified(v) for v in candidates]
        events += [accepted("af_bella", "kokoro", "b"), {
            "event": "voice_selection", "effective_voice": "af_sarah",
            "engine": "kokoro", "status": "synthesized",
        }, accepted("en_US-libritts-high:0", "piper", "c")]
        for event in events:
            rotation.append(self.history, event)
        first = rotation.select(candidates, rotation.history(self.history),
                                model_sha256=MODEL_SHA, pilot=True)
        self.assertEqual(first, ("af_sarah", "af_heart", "qualified_cycle"))
        self.assertEqual(first, rotation.select(candidates, rotation.history(self.history),
                                                model_sha256=MODEL_SHA, pilot=True))
        self.assertEqual(rotation.listening_state(events, "d" * 64), "pending_human")

    def test_pilot_gate_and_technical_label(self):
        keys = rotation.CANDIDATES
        with self.assertRaisesRegex(ValueError, "requires_three"):
            rotation.select(keys, [qualified(keys[0]), qualified(keys[1])],
                            model_sha256=MODEL_SHA, pilot=True)
        self.assertEqual(rotation.select(keys, [], model_sha256=MODEL_SHA),
                         ("af_heart", "af_bella", "technical_unvalidated"))

    def test_three_technically_accepted_shorts_advance_without_listening(self):
        for index, expected in enumerate(rotation.CANDIDATES[:3]):
            selected, _, mode = rotation.select(rotation.CANDIDATES, rotation.history(self.history),
                                                model_sha256=MODEL_SHA)
            self.assertEqual((selected, mode), (expected, "technical_unvalidated"))
            manifest = {"qa": {"ok": False}, "video_sha256": str(index) * 64,
                        "voice": {"engine": "kokoro", "effective_voice": expected}}
            with self.assertRaisesRegex(ValueError, "requires_qa_ok"):
                rotation.record_accepted(self.history, manifest)
            manifest["qa"]["ok"] = True
            rotation.record_accepted(self.history, manifest)
            rotation.record_accepted(self.history, manifest)
            self.assertEqual(len(rotation.history(self.history)), index + 1)

    def test_mixed_brief_rejected_before_synthesis(self):
        document = brief()
        document["hook"]["voice"] = "af_heart"
        document["cta"]["voice"] = "am_michael"
        with self.assertRaisesRegex(ValueError, "voice_mismatch"):
            short.validate_brief(document)

    def test_restart_whole_narration_and_piper_last(self):
        for piper in (False, True):
            with self.subTest(piper=piper), tempfile.TemporaryDirectory(dir=self.root) as tmp:
                directory = Path(tmp)
                calls = []

                def segment(text, speaker, path, **options):
                    calls.append((speaker, text))
                    if text.startswith("The handle") and (
                        speaker == "af_heart" or (piper and speaker == "af_bella")
                    ):
                        raise ValueError("Silent or inaudible speech")
                    Path(path).write_bytes(speaker.encode())
                    return dict(effective_voice=speaker, voice=speaker, duration_seconds=5.3,
                                engine=options["provider"], speed=options["speed"])

                def assemble(records, paths, directory, **kwargs):
                    (directory / "voice.wav").write_bytes(b"narration")
                    return 22.15

                document = brief()
                document["hook"]["voice"] = "am_adam"
                if piper:
                    document["multivoice_pilot"] = True
                    for candidate in rotation.CANDIDATES[:3]:
                        rotation.append(self.history, qualified(candidate))
                with patch.object(voice, "catalog", return_value={
                    "total": 54, "american_english": list(rotation.CANDIDATES),
                    "kokoro": "0.6.1", "piper": "1.8.0",
                }), patch.object(rotation, "digest", return_value=MODEL_SHA), \
                     patch.object(voice, "tts_segment", side_effect=segment), \
                     patch.object(voice, "assemble", side_effect=assemble):
                    records, _ = voice.synthesize(document, directory, ffmpeg="ffmpeg",
                                                  python="python", models="models")
                chosen = "en_US-libritts-high:0" if piper else "af_bella"
                self.assertEqual({r["effective_voice"] for r in records}, {chosen})
                self.assertEqual({r["listening_state"] for r in records}, {"pending_human"})
                self.assertEqual(calls[0][1], calls[2][1])
                self.assertEqual([speaker for speaker, _ in calls[-4:]], [chosen] * 4)
                self.assertEqual({p.read_text() for p in directory.glob("voice-*.wav")}, {chosen})
                self.assertEqual(len(rotation.history(self.history)[-1]["attempts"]),
                                 3 if piper else 2)

    def test_missing_phoneme_adapter_stops_before_trying_another_voice(self):
        with patch.object(voice, "catalog", return_value={
            "total": 54, "american_english": list(rotation.CANDIDATES),
            "kokoro": "0.6.1", "piper": "1.8.0",
        }), patch.object(rotation, "digest", return_value=MODEL_SHA), patch.object(
            voice, "tts_segment", side_effect=ValueError("phoneme_adapter_missing"),
        ) as synthesize:
            with self.assertRaisesRegex(ValueError, "^phoneme_adapter_missing$"):
                voice.synthesize(brief(), self.root, ffmpeg="ffmpeg", python="python", models="models")
        synthesize.assert_called_once()

    def test_lexicon_codes_and_graphy(self):
        lexicon_path = self.root / "lexicon.json"
        proof = self.root / "proof.json"
        lexicon_path.write_text(json.dumps({"entries": [
            {"spelling": "Travel Cup", "status": "approved", "phonemes": "ipa",
             "approved_by": "Listener", "date": "2026-11-18"},
        ]}))
        proof.write_text(json.dumps({"kokoro_onnx": "0.6.1", "model_sha256": MODEL_SHA,
                                    "is_phonemes_verified": True}))
        hook = brief()["hook"]
        with patch.dict(os.environ, {"VIDEOFORGE_BRAND_LEXICON": str(lexicon_path),
                                     "VIDEOFORGE_PHONEME_PROOF": ""}):
            entries = lexicon.matching_entries([hook])
            with self.assertRaisesRegex(ValueError, "^phoneme_adapter_unqualified$"):
                lexicon.require_adapter(entries, "kokoro", "0.6.1", MODEL_SHA)
            with patch.dict(os.environ, {"VIDEOFORGE_PHONEME_PROOF": str(proof)}):
                lexicon.require_adapter(entries, "kokoro", "0.6.1", MODEL_SHA)
                with self.assertRaisesRegex(ValueError, "^phoneme_adapter_missing$"):
                    lexicon.require_adapter(entries, "piper", "0.6.1", MODEL_SHA)
        self.assertIn("Travel Cup", hook["text"])

    def test_candidate_decision_must_match_sealed_wav(self):
        wav = self.root / "C01.wav"
        wav.write_bytes(b"candidate")
        event = dict(qualified("af_heart"), wav_sha256=rotation.digest(wav))
        decision = self.root / "decision.json"
        decision.write_text(json.dumps(event))
        seal = self.root / "seal.json"
        seal.write_text(json.dumps({"samples": [dict(event, sample_code="C02")]}))
        with self.assertRaisesRegex(ValueError, "does_not_match_seal"):
            rotation.record_listening(decision, wav, self.history, seal=seal)
        seal.write_text(json.dumps({"samples": [dict(event, sample_code="C01")]}))
        decision.write_text(json.dumps(dict(event, listening_state="validated_by_ear")))
        with self.assertRaisesRegex(ValueError, "invalid_candidate_decision"):
            rotation.record_listening(decision, wav, self.history, seal=seal)
        decision.write_text(json.dumps(dict(event, decision_statement="x")))
        with self.assertRaisesRegex(ValueError, "invalid_listening_evidence"):
            rotation.record_listening(decision, wav, self.history, seal=seal)
        decision.write_text(json.dumps(event))
        rotation.record_listening(decision, wav, self.history, seal=seal)
        self.assertEqual(rotation.history(self.history), [event])

    def test_final_listening_bound_to_mp4(self):
        video = self.root / "video.mp4"
        video.write_bytes(b"final")
        sha = rotation.digest(video)
        (self.root / "manifest.json").write_text(json.dumps({
            "qa": {"ok": True}, "video_sha256": sha,
            "voice": {"engine": "kokoro", "effective_voice": "af_heart"},
        }))
        decision = self.root / "decision.json"
        decision.write_text(json.dumps(dict(EVIDENCE, event="short_listening",
                                           listening_state="validated_by_ear", video_sha256=sha)))
        rotation.record_listening(decision, video, self.history)
        events = rotation.history(self.history)
        self.assertEqual(rotation.listening_state(events, sha), "validated_by_ear")
        video.write_bytes(b"reencoded")
        self.assertEqual(rotation.listening_state(events, rotation.digest(video)), "pending_human")
        with self.assertRaisesRegex(ValueError, "invalid_listening_evidence"):
            rotation.record_listening(decision, video, self.history)
