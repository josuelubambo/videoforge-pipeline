"""Run the complete unittest suite and compare the shared journal byte for byte."""
import hashlib
import unittest

from twpipe.videoforge.render_journal import JOURNAL


def snapshot():
    try:
        return JOURNAL.read_bytes()
    except FileNotFoundError:
        return None


if __name__ == "__main__":
    before = snapshot()
    try:
        suite = unittest.defaultTestLoader.discover("tests", top_level_dir=".")
        result = unittest.TextTestRunner(verbosity=2).run(suite)
    finally:
        after = snapshot()
        for label, data in (("avant", before), ("après", after)):
            digest = hashlib.sha256(data).hexdigest() if data is not None else "absent"
            print(f"Journal {label} — SHA-256 {digest}", flush=True)
        if before != after:
            raise AssertionError("Le journal partagé a changé pendant la suite")
        print("Journal partagé identique à l’octet près.", flush=True)
    raise SystemExit(0 if result.wasSuccessful() else 1)
