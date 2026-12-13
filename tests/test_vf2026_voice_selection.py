from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
import wave

from twpipe.videoforge.voice_selection import apply_owner_selection, load_owner_selection

SELECTION = Path("essais/voix/selection-proprietaire.json")


def write_selection(root):
    wav, seal, choice = (root / name for name in ("sample.wav", "seal.json", "choice.json"))
    with wave.open(str(wav), "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        audio.writeframes(b"\x00\x00\x00\x10\x00\x00\x00\xf0" * 400)
    expected = sha256(wav.read_bytes()).hexdigest()
    seal.write_text(json.dumps([dict(sample_code="C01", engine="kokoro", voice_id="af_bella",
                                     speed=1.0, model="m", package="kokoro-onnx==0.6.1",
                                     wav_sha256=expected)]))
    selected = dict(sample="C01", sample_path=str(wav), sample_sha256=expected,
                    engine="kokoro", voice_id="af_bella", params={"speed": 1.0}, model="m",
                    model_version="0.6.1", seal_path=str(seal),
                    seal_sha256=sha256(seal.read_bytes()).hexdigest(), status="owner_preference",
                    expressed_on="2026-11-18", validated_by_ear=False, note="Synthetic test fixture")
    choice.write_text(json.dumps(selected))
    return choice, wav, selected


class OwnerSelectionTests(unittest.TestCase):
    def test_local_choice(self):
        if not SELECTION.exists():
            self.skipTest("local owner selection unavailable")
        local = json.loads(SELECTION.read_text())
        for field in ("seal_path", "sample_path"):
            if not Path(local[field]).exists():
                self.skipTest(f"local owner selection artifact unavailable ({field})")
        selected = load_owner_selection(SELECTION)
        self.assertEqual(SELECTION.stat().st_mode & 0o777, 0o600)
        self.assertEqual((selected["engine"], selected["voice_id"], selected["params"]),
                         ("kokoro", "af_bella", {"speed": 1.0}))

    def test_hashes_and_sealed_parameters(self):
        with tempfile.TemporaryDirectory() as tmp:
            choice, wav, selected = write_selection(Path(tmp))
            self.assertEqual(load_owner_selection(choice), selected)
            for field, value in (("params", {"speed": 1.1}), ("params", {"speed": True}),
                                 ("voice_id", "different"),
                                 ("seal_sha256", "0"*64), ("validated_by_ear", True)):
                with self.subTest(field=field):
                    choice.write_text(json.dumps({**selected, field: value}))
                    with self.assertRaisesRegex(ValueError, "owner_selection_integrity"):
                        load_owner_selection(choice)
            choice.write_text(json.dumps(selected))
            wav.write_bytes(b"tampered")
            with self.assertRaisesRegex(ValueError, "owner_selection_integrity"):
                load_owner_selection(choice)

    def test_applies_to_copy(self):
        original = {"voice_id": "different",
                    "listening_validation": {"status": "validated_by_ear", "by": "reviewer"}}
        selected = {"engine": "kokoro", "voice_id": "af_bella", "params": {"speed": 1},
                    "sample": "C01", "sample_sha256": "a"*64,
                    "model": "kokoro-v1.0.onnx", "model_version": "0.6.1"}
        result = apply_owner_selection(original, selected)
        self.assertEqual(result["listening_validation"]["status"], "pending_human")
        self.assertIsNone(result["listening_validation"]["by"])
        self.assertEqual(result["selection"]["source"], "owner_preference")
        self.assertEqual(result["params"], selected["params"])
        self.assertEqual(original["voice_id"], "different")
