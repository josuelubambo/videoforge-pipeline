"""Import a human decision for an exact WAV candidate or final MP4."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from twpipe.videoforge.rotation import journal_path, record_listening


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("decision", type=Path)
    parser.add_argument("artifact", type=Path)
    parser.add_argument("--seal", type=Path)
    parser.add_argument("--history", type=Path, default=journal_path())
    args = parser.parse_args()
    record_listening(args.decision, args.artifact, args.history, seal=args.seal)


if __name__ == "__main__":
    main()
