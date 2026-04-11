# voice-chat

A terminal voice interface for Claude Code. Speak your thoughts to an existing Claude Code conversation; hear Claude's responses through text-to-speech. Designed for slow-paced Socratic learning where you think before you speak.

## What this is

- Wraps `claude -p --resume SESSION_ID` as a subprocess per turn
- Uses your existing Claude Pro/Max subscription auth (no API key needed)
- Whisper STT for voice input, Kokoro TTS for voice output (macOS `say` fallback)
- Verbal trigger keyword (`tiger go`) to end your turn
- Verbal interrupt keyword (`tiger stop`) to cut Claude off mid-response
- Shows live transcripts and extracted code blocks in a rich terminal UI

## Why it exists

Typing hurts your hands. Reading hurts your eyes. You're doing Socratic learning with Claude Code and you want to slow down, think, and speak your thoughts without a keyboard — with thinking pauses of arbitrary length that normal silence-based VAD can't handle.

## Requirements

- macOS (Apple Silicon recommended)
- Python 3.11+
- `uv` (`brew install uv`)
- `claude` CLI installed and authenticated with your Claude Pro/Max subscription
- A working microphone and speakers

## Install

```bash
git clone <repo>
cd voice-chat
uv venv
uv pip install -e ".[dev]"
```

### Kokoro TTS model (optional but recommended)

Without Kokoro, the tool falls back to macOS `say`. To use Kokoro:

```bash
mkdir -p ~/.cache/kokoro-onnx
cd ~/.cache/kokoro-onnx
# Download from https://github.com/thewh1teagle/kokoro-onnx/releases
# Typical filenames: kokoro-v0_19.onnx and voices-v1_0.bin
```

### Whisper model

The first run downloads `large-v3` (~3 GB) automatically to `~/.cache/huggingface/`. For faster startup and less RAM, set `[whisper] model = "small.en"` in `~/.config/voice-chat/config.toml` — less accurate but ~250 MB and much faster.

## Configure

Create `~/.config/voice-chat/config.toml` (or let the tool use defaults):

```toml
[triggers]
commit = "tiger go"
interrupt = "tiger stop"
fuzzy_max_edits = 2

[whisper]
model = "large-v3"

[tts]
engine = "kokoro"
voice = "af_bella"

[claude]
model = "sonnet"
```

See `voice_chat/config.py` for all keys and their defaults.

## Use

```bash
# List recent Claude Code sessions
voice-chat --list

# Resume a session by UUID
voice-chat c2c71047-2307-48a3-89d6-a453445d8cb4

# Resume a session by search term (matches first user message)
voice-chat airflow

# Resume the last session you used with voice-chat (pointer file)
voice-chat
```

Then:

1. The tool starts; a rich terminal UI appears showing state `IDLE`.
2. Speak your turn — you can pause, think, restart sentences, as long as you want. The state machine shows `LISTENING` while you speak.
3. Say **`tiger go`** — your transcribed turn gets committed and sent to Claude.
4. Claude responds; the tool speaks it via TTS. Code blocks appear in the terminal with syntax highlighting.
5. Say **`tiger stop`** to cut Claude off mid-response and take your turn back.
6. Ctrl+C to exit.

## Troubleshooting

- **"mic permission denied"** — System Settings → Privacy & Security → Microphone → enable for Terminal (or whatever shell you use).
- **"silero-vad download failed"** — check `~/.cache/torch/hub/` is writable.
- **"claude subprocess failed"** — run `claude --version` and `claude -p "test"` to verify the CLI works standalone. The wrapper cannot work if the CLI itself can't.
- **"kokoro model not found"** — falls back to `say` automatically; download models to `~/.cache/kokoro-onnx/` to enable.
- **Whisper mishears the trigger** — adjust `[triggers] fuzzy_max_edits` in config (try 3 or 4 for more tolerance), or change the trigger phrase to something more distinctive.
- **Session UUID not found** — the pointer file references a session that was deleted. Run `voice-chat --list` and pick a new one.
- **Usage limit reached** — you've hit your Claude Pro/Max usage window. Wait a bit and try again. The tool parses this error and shows a friendly message.

## Architecture

One Python process. One asyncio event loop. Three cooperating async tasks:

1. **Audio capture** — `sounddevice` → silero-VAD → `AudioChunk` queue (PortAudio callback thread hands off via `call_soon_threadsafe`)
2. **Transcriber** — `faster-whisper` runs in a thread pool → `TranscribedSegment` queue
3. **State machine** — pulls transcribed segments, checks the keyword watcher, drives the five-state FSM (IDLE → LISTENING → SENDING → SPEAKING → INTERRUPTED)

CPU-heavy ML inference (Whisper, Kokoro) runs in a `ThreadPoolExecutor` via `run_in_executor` so the event loop stays responsive. Each Claude turn spawns a fresh `claude -p` subprocess.

Eleven modules with narrow, swappable interfaces. See `docs/superpowers/specs/2026-04-11-voice-chat-design.md` for the full design and `docs/superpowers/plans/2026-04-11-voice-chat-implementation.md` for the build history.

## Development

```bash
# Run tests
uv run pytest -v

# 44 unit tests across state, config, keyword_watcher, response_parser,
# session_manager, claude_runner. Audio/transcriber/tts are tested manually
# because they need hardware.
```

## What's NOT in v1 (deliberately)

- No streaming TTS (we wait for full Claude response before TTS, which is fine given slow-paced conversation)
- No daemon mode / global hotkey
- No mid-conversation session switching (quit + relaunch)
- No Windows / Linux support
- No installer (uv/pip install only)

See the spec for the "Out-of-scope future work" list if you want to extend it.

## License

Private project, not yet licensed for redistribution.
