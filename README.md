# VideoForge Pipeline (`twpipe`)

A deterministic, **offline-first media automation pipeline** and **local FFmpeg vertical video engine** (`1080×1920`, `30 fps`) built in **pure Python 3.11+ standard library** (zero third-party Python dependencies in the core package).

Heavy ML/audio tools (`kokoro-onnx`, `piper-tts`, `faster-whisper`) run in an external isolated virtualenv invoked strictly via `subprocess` argument lists (never `shell=True`), while FFmpeg renders are serialized and resource-capped (`--timeout`, `--rss-bytes`, lock file) by `tools/vf_limits.py`.

---

## Core Engineering Invariants

- **Offline-First & Dry-Run by Default**: `PUBLISH_ENABLED` and `NETWORK_ENABLED` are hard-coded `False` and cannot be overridden from TOML configuration (`twpipe/config.py`). Real filesystem writes require explicit `--write` or `--execute` flags and never overwrite existing artifacts.
- **Transactional SQLite Swarm Bus (`twpipe/swarm/bus.py`, `agents.py`, `social.py`)**: Drives a 9-stage deterministic workflow (`RADAR → MATCH → HOOK → FORGE → STUDIO → VIDEOFORGE → QUALITY_GATE → SOCIAL → PULSE`) with idempotent enqueueing, three-attempt retry ceilings, crash recovery, SHA-256 manifest verification, and `--dry-run` simulation on an isolated DB copy.
- **Local FFmpeg Short & Storyboard Engine (`twpipe/videoforge/`)**:
  - **Voice & Loudness QA (`voice.py`, `voice_check.py`, `voice_selection.py`, `rotation.py`, `lexicon.py`)**: Local TTS dispatch (Kokoro / Piper fallback), two-pass EBU R128 loudness normalization (LUFS / true-peak / silence & boundary-cut checks), append-only voice rotation history, and pronunciation lexicon support.
  - **Brief-Driven Subtitles with ASR Timing (`subs.py`, `tools/vf_align.py`)**: Generates `.ass` subtitles directly from the brief text while using Whisper ASR strictly for word-level timing alignment.
  - **Storyboard & Multi-Shot Montage (`storyboard.py`, `storyboard_render.py`, `montage.py`, `montage_render.py`, `compose.py`)**: Contract-validated scene layouts, isolated process-group `SIGTERM → SIGKILL` render timeouts, and reusable validated renders.
  - **Content-Addressed Media Library (`medialib.py`, `media.py`, `provenance.py`, `readiness.py`, `qa.py`)**: SHA-256 content-addressed assets with explicit rights provenance checks, exclusion registry enforcement, and strict automated QA gates.
- **Resource-Limited Execution Wrapper (`tools/vf_limits.py`)**: Serializes heavy renders via an exclusive lock, enforces `--timeout` (exit `124`) and `--rss-bytes` (exit `137`), reaps orphaned child process trees, sets `HF_HUB_OFFLINE=1`, and emits structured JSON telemetry.
- **Extensive Automated Test Suite**: **611 `unittest` tests** across 50+ modules with synthetic generic fixtures and zero network dependencies.

---

## Architecture

```text
Structured Briefs / Catalog Inputs
               │
               ▼
┌────────────────────────────────────────────────────────────────────┐
│  Transactional SQLite Bus (twpipe/swarm/bus.py)                    │
│  RADAR ─▶ MATCH ─▶ HOOK ─▶ FORGE ─▶ STUDIO                         │
│                                       │                            │
│                                       ▼                            │
│  VIDEOFORGE Engine (twpipe/videoforge/ + tools/vf_limits.py)       │
│    ├── storyboard.py / montage.py   (JSON schema & scene layout)   │
│    ├── voice.py / voice_check.py    (local TTS + EBU R128 QA)      │
│    ├── medialib.py / provenance.py  (SHA-256 assets + rights gate) │
│    ├── subs.py / tools/vf_align.py  (ASS captions + ASR timing)    │
│    └── render.py / compose.py       (FFmpeg 1080x1920 + manifest)  │
│                                       │                            │
│                                       ▼                            │
│  QUALITY_GATE ─▶ SOCIAL ─▶ PULSE    (SHA-256 + strict QA checks)   │
└────────────────────────────────────────────────────────────────────┘
```

---

## Repository Layout

```text
├── twpipe/
│   ├── swarm/          # Transactional SQLite bus, 9-stage circuit & local outbox
│   ├── videoforge/     # Storyboard, montage, FFmpeg renderer, TTS QA, ASS subs & media provenance
│   ├── chain.py        # Resumable input-fingerprinted processing chain
│   ├── flow.py         # Persistent SQLite job workflow (research -> draft -> check -> export)
│   ├── jobs.py         # Single-worker SQLite queue with checkpoints
│   ├── catalog.py      # SQLite catalog & item storage
│   ├── dedup.py        # Deduplication engine
│   ├── quality.py      # Content & link quality gates
│   ├── metrics.py      # Privacy-preserving metrics aggregation
│   ├── config.py       # Safety-enforced TOML config loader
│   └── cli.py          # Main CLI entrypoint
├── tools/              # Resource wrapper (vf_limits.py), pilot gate, media library, TTS & align CLIs
├── tests/              # 611 unit & integration tests + generic demo fixtures
├── config.example.toml # Example pipeline configuration
├── .env.example        # External tool path overrides (FFmpeg, TTS venv, models)
└── .gitignore          # Strict exclusion of renders, audio/video binaries, DBs & secrets
```

---

## Quick Start

### Requirements
- Python 3.11+ (stdlib `tomllib`, `sqlite3`, `unittest`)
- `ffmpeg` binary (with `libx264`, `aac`, `ass`, `loudnorm`, `ebur128`) for local video rendering
- Optional external Python venv (`kokoro-onnx`, `piper-tts`, `faster-whisper`) for live TTS & ASR alignment

### Configuration

```bash
cp config.example.toml config.toml
cp .env.example .env
# Set TWPIPE_FFMPEG (and optional TWPIPE_TTS_PYTHON / TWPIPE_TTS_MODELS)
```

### CLI Entrypoints (Dry-Run by Default)

```bash
# Core pipeline CLI
python3 -m twpipe --help

# Transactional SQLite swarm bus
python3 -m twpipe.swarm --help

# Media library & pilot QA gate
python3 tools/vf_media.py --help
python3 tools/vf_pilot_gate.py --help
```

---

## Testing

```bash
# Run the full test suite (611 tests; set TWPIPE_FFMPEG if ffmpeg is outside /usr/bin)
TWPIPE_FFMPEG=/usr/bin/ffmpeg python3 -m unittest discover -s tests
```

---

## License

MIT
