# voice-chat — Voice Interface for Claude Code Socratic Learning

**Date:** 2026-04-11
**Status:** Design approved, ready for implementation plan
**Author:** Brainstormed collaboratively with Claude

---

## Purpose

A terminal CLI tool that wraps an existing Claude Code conversation in a voice interface for hands-and-eyes-free Socratic learning. The user speaks their thoughts, Claude responds through text-to-speech, and the conversation continues the same Claude Code session they already have on disk — reusing their Claude Pro/Max subscription auth via the `claude` CLI.

### Why this tool exists

- User is doing Socratic-style learning with Claude Code and wants to stop typing and reading (eyes hurt).
- Sessions have natural long thinking pauses; standard voice-chat UX with silence-based VAD does not work.
- Must use the existing Claude Code subscription — the Claude Agent SDK explicitly prohibits third-party tools from using subscription auth (requires `ANTHROPIC_API_KEY`), so subprocess-invoking `claude -p --resume` is the only sanctioned path.

### Success criteria

1. User can run `voice-chat` in a terminal, speak a turn, hear Claude respond through TTS, and continue the conversation without touching the keyboard (except for Ctrl+C to exit).
2. The conversation appends to an existing Claude Code session on disk (via `--resume`); nothing is lost if the user later opens Claude Code directly.
3. Thinking pauses of arbitrary length do not end the user's turn — only an explicit verbal trigger keyword does.
4. Code snippets from Claude's responses are rendered to the terminal; TTS narrates around them without reading the code aloud.
5. User can interrupt Claude mid-response with a distinct verbal keyword.
6. No Anthropic API key is required; the tool uses the user's Claude Pro/Max subscription via the `claude` CLI.

---

## Design decisions (all approved)

### 1. Turn-end mechanism: verbal trigger keyword

User says `"tiger go"` to end their turn and commit the buffered transcript to Claude. This avoids silence-based VAD entirely, supporting thinking pauses of any length.

- Keyword is fuzzy-matched with Levenshtein distance ≤ 2 on the last N words of the transcript buffer (where N = word count of the phrase).
- Case- and punctuation-insensitive.
- Configurable in `config.toml`.

### 2. Barge-in mechanism: separate interrupt keyword

User says `"tiger stop"` to cut Claude's TTS mid-response, immediately transition to LISTENING, and begin capturing a new user turn. Uses the same fuzzy-match pipeline as the commit trigger.

- No automatic barge-in on any speech (would false-trigger on sighs, muttering).
- Both the commit and interrupt phrases are configurable.

### 3. Response style: minimal system prompt, trust Claude

System prompt is appended via `--append-system-prompt` and explains the situation rather than prescribing rules:

> "You are in a voice conversation with a user who is learning Socratically. They speak their thoughts aloud and hear your responses through text-to-speech; they cannot see formatting. Help them think — don't lecture them."

No explicit length limits, no "don't use markdown" rules, no "always end with a question." Trust the model to adapt.

### 4. Session selection: pointer file + optional CLI arg

- `voice-chat` with no args → read `~/.config/voice-chat/current_session`, resume that UUID.
- `voice-chat <search-term>` → search `~/.claude/projects/**/*.jsonl` for the most recent session matching the term, resume it, update the pointer.
- `voice-chat --uuid <uuid>` → resume that UUID directly, update the pointer.
- `voice-chat --list` → show the 10 most recent sessions with previews and exit.

Session state is never managed by the tool — it lives on disk in Claude Code's JSONL files. We only read/write our own pointer file.

### 5. Code content handling

Claude's responses pass through a markdown parser:

- Fenced code blocks are extracted and printed to the terminal with syntax highlighting (`rich`).
- The narration (everything outside code blocks) goes to TTS.
- In the narration, each code block position gets a short spoken marker like "…here's a snippet you can see on screen…" (chosen by Claude naturally or injected if Claude just emits a bare block).
- Inline code (single backticks) stays inline in the narration, backticks stripped.
- User can interrupt with `"tiger stop"` to actually read the code on screen.

### 6. Launch & exit lifecycle

Terminal CLI in the foreground. The tool prints a live transcript of both sides of the conversation, the current state machine state, and any extracted code blocks. Exit is Ctrl+C or a verbal `"quit session"` keyword. No daemon, no background mode, no tmux integration — all additive future work.

### 7. Architecture: subprocess per turn (Approach 1)

Each user turn triggers a one-shot `claude -p "<text>" --resume <id> --append-system-prompt <...> --output-format json --model sonnet` call. The response is captured as JSON, parsed, and TTS'd.

**Rejected alternatives:**

- **Approach 2 (streaming stream-json subprocess)** — too complex for the pacing benefit it would give. Conversation already has long natural pauses; 1–2s subprocess spawn is invisible.
- **Claude Agent SDK** — requires `ANTHROPIC_API_KEY`, explicitly disallowed from using subscription auth. Dead path.

---

## System architecture

### Process model

Single Python process. One asyncio event loop. One PortAudio thread for mic capture. One CPU thread pool (1–2 workers) for Whisper and Kokoro inference. One subprocess spawned per user turn for `claude -p`.

### Concurrency primitives

In-process only. No Redis, no Celery, no message broker.

- `audio_queue: asyncio.Queue[AudioChunk]` — PortAudio thread → transcriber
- `text_queue: asyncio.Queue[TranscribedSegment]` — transcriber → state machine
- `interrupt_event: asyncio.Event` — signals "tiger stop" detected
- `state_lock: asyncio.Lock` — mutex on `ConversationState`
- Thread pool bridge: `loop.run_in_executor(cpu_pool, ...)` for Whisper and Kokoro; `loop.call_soon_threadsafe(...)` for the PortAudio callback.

### State machine

Five states, eight events, single source of truth in `ConversationState`.

**States:**
- `IDLE` — mic open, waiting for speech onset
- `LISTENING` — user speaking, transcript buffer growing
- `SENDING` — `claude -p` subprocess in flight
- `SPEAKING` — Kokoro TTS playing
- `INTERRUPTED` — transient: cancel TTS task, flush audio, fall through to LISTENING

**Events:**
- `SPEECH_STARTED` (VAD onset)
- `SPEECH_SEGMENT` (Whisper emitted text)
- `TRIGGER_DETECTED` (commit phrase found)
- `INTERRUPT_DETECTED` (interrupt phrase found)
- `CLAUDE_RESPONSE` (subprocess returned)
- `CLAUDE_ERROR` (subprocess failed / timed out)
- `TTS_FINISHED` (Kokoro playback completed)
- `TTS_ERROR` (Kokoro or audio device failed)

**Transition table:**

| From | Event | To | Side effect |
|---|---|---|---|
| `IDLE` | `SPEECH_STARTED` | `LISTENING` | Begin buffering |
| `LISTENING` | `SPEECH_SEGMENT` | `LISTENING` | Append, check keywords |
| `LISTENING` | `TRIGGER_DETECTED` | `SENDING` | Strip trigger, spawn subprocess |
| `SENDING` | `CLAUDE_RESPONSE` | `SPEAKING` | Parse response, extract code, start TTS |
| `SENDING` | `CLAUDE_ERROR` | `IDLE` | Log, show error, clear buffer |
| `SPEAKING` | `TTS_FINISHED` | `IDLE` | Clear buffer |
| `SPEAKING` | `INTERRUPT_DETECTED` | `INTERRUPTED` | Cancel TTS task |
| `INTERRUPTED` | (immediate) | `LISTENING` | Fall through, keep new audio |
| `SPEAKING` | `TTS_ERROR` | `IDLE` | Log, show error |

**Invariants:**

1. Only one `SENDING` subprocess at a time.
2. TTS playback is an `asyncio.Task` held in `ConversationState.tts_task`; interruption calls `.cancel()` and the task handles cancellation cleanly (aborts audio output, drops remaining synthesized audio).

---

## Module layout

```
voice-chat/
├── pyproject.toml              # uv-managed, Python >=3.11
├── voice_chat/
│   ├── __init__.py
│   ├── main.py                 # entry point, wiring
│   ├── config.py               # config.toml load/save, defaults
│   ├── state.py                # State, Event, ConversationState
│   ├── audio_capture.py        # sounddevice + silero-VAD
│   ├── transcriber.py          # faster-whisper
│   ├── keyword_watcher.py      # fuzzy keyword detection
│   ├── claude_runner.py        # `claude -p --resume` subprocess
│   ├── response_parser.py      # markdown → (narration, code blocks)
│   ├── tts_player.py           # Kokoro + cancelable playback
│   ├── session_manager.py      # pointer file + session resolution
│   └── ui.py                   # rich terminal UI
├── tests/
│   ├── test_keyword_watcher.py
│   ├── test_response_parser.py
│   ├── test_session_manager.py
│   ├── test_state_machine.py
│   └── test_claude_runner.py   # mocks subprocess
├── prompts/
│   └── voice_mode.txt          # system prompt text
├── docs/
│   └── superpowers/
│       └── specs/
│           └── 2026-04-11-voice-chat-design.md
└── README.md
```

**Swappable modules** (behind a protocol interface for future replacement):

- `audio_capture.py` — VAD engine could change (silero → webrtcvad → energy threshold)
- `transcriber.py` — STT engine could change (faster-whisper → whisper.cpp → streaming API)
- `keyword_watcher.py` — could upgrade to a dedicated KWS model (openWakeWord, Porcupine)
- `claude_runner.py` — could swap to SDK if it ever becomes subscription-compatible
- `tts_player.py` — could swap Kokoro for Piper, macOS `say`, ElevenLabs
- `ui.py` — could add a headless logger-only implementation for daemon mode

**Not swappable** (no protocol, concrete implementation only):

- `state.py` — enums and dataclass; this is the contract
- `response_parser.py` — pure logic over the markdown AST
- `session_manager.py` — specific to Claude Code's JSONL layout
- `config.py` — TOML-backed, specific to this app's keys

---

## Configuration

`~/.config/voice-chat/config.toml`:

```toml
[triggers]
commit = "tiger go"
interrupt = "tiger stop"
quit = "quit session"
fuzzy_max_edits = 2

[whisper]
model = "large-v3"
device = "auto"                # "mps" on Apple Silicon, "cpu", "cuda"
language = "en"

[vad]
aggressiveness = 2
min_speech_ms = 250
min_silence_ms = 500           # for segment flush, not turn-end

[tts]
engine = "kokoro"              # "kokoro" | "say" | "piper"
voice = "af_bella"
speed = 1.0

[claude]
model = "sonnet"
append_system_prompt_file = "prompts/voice_mode.txt"
timeout_seconds = 120
fork_on_start = false

[session]
pointer_file = "~/.config/voice-chat/current_session"

[ui]
show_live_transcript = true
show_state = true
code_block_style = "terminal"  # "terminal" | "file"

[logging]
level = "INFO"
file = "~/.local/share/voice-chat/voice-chat.log"
```

---

## Error handling

Every failure mode is handled at the module boundary and surfaces as either a recoverable state-machine event or a visible-in-UI error. No silent failures.

| Failure | Handler | User-visible effect |
|---|---|---|
| Whisper model load fails at startup | `main.py` catches, prints hint, exits 2 | Script dies cleanly with actionable message |
| Whisper inference fails mid-chunk | `transcriber.py` logs, skips chunk | UI shows `[transcription skipped]` briefly |
| Audio device disconnected | `audio_capture.py` one reopen attempt, else raises | UI shows `[audio device lost]`, exits |
| `claude` subprocess non-zero exit | `claude_runner.py` raises `ClaudeError` | Red error line in UI, state → IDLE |
| `claude` subprocess timeout | Kills process, raises `ClaudeTimeout` | Timeout message, state → IDLE |
| Claude rate-limit / usage error | Parsed from stderr | Friendly "usage limit reached" message |
| Kokoro synthesis fails | `tts_player.py` falls back to macOS `say` | User hears `say` voice, log warns |
| Kokoro import fails at startup | `main.py` auto-fallback to `say`-only | Banner in UI, tool continues |
| Session UUID not found | `session_manager.py` raises `SessionNotFound` | Error with `--list` hint |
| Config file malformed | `config.py` logs warning, uses defaults | Tool runs on defaults with warning banner |
| TTS task refuses to cancel | Hard kill: force-close audio device | Rare; logged at ERROR |

**Logging:** per-module Python loggers, configurable via `--verbose`, rotating file handler at `~/.local/share/voice-chat/voice-chat.log`.

---

## Testing strategy

| Module | Approach |
|---|---|
| `keyword_watcher.py` | Heavy unit tests — exact match, ≤2 edit hits, ≤2 edit misses, buffer tail matching, case/punctuation normalization, cross-segment boundaries |
| `response_parser.py` | Unit tests on hand-crafted markdown — fenced, indented, nested, inline, edge positions |
| `session_manager.py` | Unit tests with fake JSONL fixtures — UUID direct, search hits, no match, multiple matches, empty/stale pointer |
| `claude_runner.py` | Unit tests with mocked `create_subprocess_exec` — success, non-zero, timeout, malformed JSON, stderr errors |
| `state.py` + state machine | Transition-table coverage — every (state, event) pair |
| `audio_capture.py` | **Manual only** — needs real mic |
| `tts_player.py` | **Manual only** — cancelation timing is hardware-dependent |
| `transcriber.py` | Smoke test with pre-recorded WAV fixture |
| `ui.py` | Snapshot test on rendered layout |

**Tooling:** `pytest`, `pytest-asyncio`, `rapidfuzz` (for keyword matching tests). Target ≥80% coverage on unit-tested modules.

---

## Explicitly NOT in v1

- No streaming TTS (Approach 2 rejected)
- No daemon mode / global hotkey
- No mid-conversation session switching (quit + relaunch instead)
- No conversation history UI scrolling
- No Whisper model download UX (documented in README)
- No audio recording / session replay
- No voice selection UI (edit config.toml)
- No Windows / Linux support (macOS only for v1)
- No installer / Homebrew tap (uv/pip install only)
- No remote microphone (local only)

---

## Dependencies

Python >=3.11. Installed via `uv`:

- `faster-whisper` — STT
- `silero-vad` — voice activity detection (via `silero_vad` PyPI package or torch hub)
- `sounddevice` — audio I/O (PortAudio bindings)
- `numpy` — audio arrays
- `rapidfuzz` — fast Levenshtein for keyword matching
- `mistune` — markdown parser for response parsing
- `rich` — terminal UI
- `tomli` / `tomllib` — config file parsing (tomllib in stdlib on 3.11+)
- `kokoro-onnx` — Kokoro TTS (ONNX Runtime, Apple Silicon via CoreML)

**System dependency:** the `claude` CLI must be installed and authenticated.

---

## Out-of-scope future work

If v1 ships and gets real use, these are the obvious next upgrades:

1. **Streaming TTS (Approach 2)** — upgrade `claude_runner.py` to use `--input-format stream-json --output-format stream-json --include-partial-messages`, pipe partial responses to TTS as they arrive. Eliminates the "silence while Claude thinks" gap.
2. **Dedicated KWS model** — openWakeWord or Porcupine for the trigger and interrupt keywords, running on a small always-on model instead of Whisper transcript matching. More robust to noise.
3. **Daemon mode + global hotkey** — run invisibly, summon with Cmd+Shift+V.
4. **Linux support** — PortAudio works on Linux; only need to validate silero-vad and Kokoro on Linux.
5. **Remote mic / Bluetooth handling** — explicit device selection in config.
6. **Session picker UI** — interactive fuzzy search over all sessions instead of requiring search terms.

---

## Status

- [x] Brainstorming complete
- [x] Design approved by user
- [x] Spec written
- [ ] Implementation plan (next: invoke `writing-plans` skill)
- [ ] Implementation
- [ ] Manual E2E testing
