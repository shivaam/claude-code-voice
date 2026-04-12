# voice-chat v2 — Swappable Backend Refactor + Textual UI

**Date:** 2026-04-11
**Status:** Approved, in progress
**Author:** Design conversation with Claude

---

## Purpose

Refactor voice-chat into a clean plugin architecture so every major component (STT, TTS, LLM, UI, audio source) sits behind a Python `Protocol`, with concrete backends selected via config. Then implement a Textual-based UI as the first new backend built on top of the clean abstractions.

## Why

Two real user pains drove this:

1. **UI scrollback is broken in the current rich.Live implementation.** Conversation history that scrolls off the top of the live panel disappears — the terminal's native scrollback can't see into the live region. Long previous-turn context gets truncated. Users can't scroll back through earlier turns in a long session.

2. **"Is the code already swappable?" — partially.** The STT layer has two working backends (faster-whisper, mlx-whisper) selected via config. But TTS, LLM, UI, and audio source are all hardcoded to one implementation each. Adding a second option means rewriting the single file, which makes swaps risky.

The retrospective doc (`docs/retrospective.md`) also called this out as a structural problem worth fixing before adding more features.

## Success criteria

1. Every major component has a `Protocol` interface in `voice_chat/interfaces.py`
2. Each concrete backend lives in its own file under a subfolder (`stt/`, `tts/`, `llm/`, `ui/`, `audio/`)
3. Config drives backend selection: change one line to swap
4. **Textual UI works** — scrollback, long-message rendering, keyboard shortcuts, the thing the user actually asked for
5. **Rich UI still works as a fallback** — we don't delete it, we move it
6. **52/52 unit tests still pass** — refactor is purely organizational; no behavior changes expected
7. Manual E2E test: user can run voice-chat with `ui.backend = "textual"` and have a working voice session with scrollable history

## Non-goals

- **Anthropic API LLM backend.** The user explicitly asked to NOT build this yet. The refactor must make it easy to add later, but we don't ship it in this phase.
- **New TTS backends.** We move `tts_player.py` into `tts/kokoro.py` but don't split into multiple files. The split can happen later when we actually add ElevenLabs / Piper / Azure.
- **New STT backends.** Faster-whisper and MLX are enough. We just move them into a subfolder and make the factory explicit.
- **Multi-pane layouts, metrics sidebar, text input widget.** These are future features Textual unlocks, but this refactor ships the minimum Textual UI (scrollable log, state indicator, error banner). Additional panes/widgets come in follow-up work.

## Architecture — target state

### Folder layout

```
voice_chat/
├── __init__.py
├── main.py                      # entry point, wires everything via factories
├── config.py                    # unchanged
├── state.py                     # unchanged
├── keyword_watcher.py           # unchanged (pure logic, no backend)
├── response_parser.py           # unchanged (pure logic)
├── session_manager.py           # unchanged (Claude Code JSONL specific)
├── interfaces.py                # NEW: Protocol definitions
├── stt/
│   ├── __init__.py              # factory + backend registry
│   ├── faster_whisper.py        # was voice_chat/transcriber.py
│   └── mlx_whisper.py           # was voice_chat/transcriber_mlx.py
├── tts/
│   ├── __init__.py              # factory
│   └── kokoro.py                # was voice_chat/tts_player.py (includes say fallback)
├── llm/
│   ├── __init__.py              # factory
│   └── claude_code.py           # was voice_chat/claude_runner.py
├── ui/
│   ├── __init__.py              # factory
│   ├── rich_live.py             # was voice_chat/ui.py
│   └── textual_ui.py            # NEW: Textual TUI
└── audio/
    ├── __init__.py
    └── microphone.py            # was voice_chat/audio_capture.py
```

### Protocol definitions (`voice_chat/interfaces.py`)

```python
from typing import Protocol, runtime_checkable

@runtime_checkable
class STTBackend(Protocol):
    """Consumes audio chunks, produces TranscribedSegments."""
    async def run(self) -> None: ...
    def stop(self) -> None: ...

@runtime_checkable
class TTSBackend(Protocol):
    """Synthesizes and plays text. Cancel-safe."""
    async def speak(self, text: str) -> None: ...

@runtime_checkable
class LLMBackend(Protocol):
    """Sends a user turn, returns a response."""
    session_id: str
    async def send(self, user_text: str) -> LLMResponse: ...

@runtime_checkable
class UIBackend(Protocol):
    """Renders conversation state and receives lifecycle signals."""
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def set_state(self, state: State) -> None: ...
    def update_user_draft(self, text: str) -> None: ...
    def commit_user_turn(self, text: str) -> None: ...
    def commit_claude_turn(self, text: str) -> None: ...
    def show_code_block(self, language: str, code: str) -> None: ...
    def show_error(self, message: str) -> None: ...
    def clear_error(self) -> None: ...

@runtime_checkable
class AudioSource(Protocol):
    """Produces AudioChunks via an internal loop/thread."""
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def mute(self) -> None: ...
    def unmute(self) -> None: ...
```

The existing concrete classes already implement these shapes via duck typing. The Protocol is documentation + optional runtime type check.

### Factory pattern

Each subfolder's `__init__.py` exposes a factory function that reads config and returns the right backend instance:

```python
# voice_chat/stt/__init__.py
def create_stt(cfg: WhisperCfg, ...) -> STTBackend:
    if cfg.backend == "mlx":
        from voice_chat.stt.mlx_whisper import MlxWhisperBackend
        return MlxWhisperBackend(cfg, ...)
    from voice_chat.stt.faster_whisper import FasterWhisperBackend
    return FasterWhisperBackend(cfg, ...)
```

`main.py` calls the factories:
```python
stt = create_stt(cfg.whisper, audio_q, text_q, cpu_pool)
tts = create_tts(cfg.tts, cpu_pool)
llm = create_llm(cfg.claude, session_id=..., cwd=..., system_prompt=...)
ui = create_ui(cfg.ui)
audio = create_audio(cfg.vad, audio_q, loop)
```

Adding a new backend is: one new file + one import line in the factory.

### Config additions

```toml
[ui]
backend = "textual"        # "textual" | "rich-live"
# ... existing ui settings ...

[llm]
backend = "claude-code"    # "claude-code" | future: "anthropic-api"

[audio]
source = "microphone"      # "microphone" | future: "wav-file"
```

Defaults:
- `ui.backend = "textual"` (the new default — scrollback etc.)
- `llm.backend = "claude-code"` (unchanged)
- `audio.source = "microphone"` (unchanged)

Users on old configs without these fields get the defaults (config loader already merges over defaults).

## Textual UI design

The Textual UI replaces `rich.live.Live` with a proper full-screen TUI app. Layout:

```
┌─ voice-chat — state: LISTENING ──────────────────────────────┐
│                                                                │
│ ┌─ conversation ────────────────────────────────────────────┐ │
│ │                                                           │ │
│ │ You: my first turn                                        │ │
│ │                                                           │ │
│ │ Claude: response text here, wraps naturally across lines  │ │
│ │                                                           │ │
│ │ ┌ python ─────────────────────┐                           │ │
│ │ │ def foo(x):                 │                           │ │
│ │ │     return x + 1            │                           │ │
│ │ └─────────────────────────────┘                           │ │
│ │                                                           │ │
│ │ You: second turn (committed, full color)                  │ │
│ │ You: live draft (dim italic, updates as you speak) _      │ │
│ │                                                           │ │
│ └───────────────────────────────────────────────────────────┘ │
│                                                                │
│ [ctrl+c] Quit    [PgUp/PgDn] Scroll    [r] Reconnect          │
└────────────────────────────────────────────────────────────────┘
```

**Components:**
- `Header` — title with current state name + color
- `RichLog` — scrollable conversation history (the main feature — this is what fixes the scrollback problem)
- `Footer` — keyboard shortcut hints
- Separate error banner that appears modally when errors surface

**Key widgets and behavior:**
- `RichLog.write(rich_renderable)` — appends content to the log, user can scroll with PgUp/PgDn/mouse wheel
- Code blocks are Syntax objects written directly — they render inline in the log
- State changes update the Header title bar — always visible
- User drafts during LISTENING get written as dim italic lines; they're replaced by the committed turn when the user hits "tiger go"
- Error messages shown in a red-bordered banner or modal dialog

**Textual workers** — the existing audio/transcriber/conversation-loop tasks become Textual `@work(exclusive=True)` workers launched from `on_mount`. They're still plain asyncio tasks under the hood but Textual manages their lifecycle.

**Why not just replace everything with Textual?** Because:
- The business logic (state machine, keyword matcher, response parser, session manager) is UI-independent and shouldn't care whether it's speaking to `rich.Live` or `textual.App`
- Keeping the `UIBackend` protocol means we can still run headless mode later (log-only, no UI) or an alternative UI

## Migration steps

Ordered to keep tests green at each step:

1. **Create `voice_chat/interfaces.py`** with the Protocols. No behavior change. Tests pass unchanged.
2. **Create subfolders with `__init__.py` factory stubs** that import from the old top-level module paths. No moves yet. Tests pass.
3. **Move files one at a time**, updating imports as we go:
   - `transcriber.py` → `stt/faster_whisper.py`
   - `transcriber_mlx.py` → `stt/mlx_whisper.py`
   - `tts_player.py` → `tts/kokoro.py`
   - `claude_runner.py` → `llm/claude_code.py`
   - `ui.py` → `ui/rich_live.py`
   - `audio_capture.py` → `audio/microphone.py`
4. **After each move**, update test imports and run `pytest -q`. Must stay green.
5. **Update factory `__init__.py` files** to import from the new paths and return the right concrete class based on config.
6. **Update `main.py`** to call factories instead of direct class instantiation.
7. **Commit the reorg as one atomic change** (phase 1-2 complete). Tag or branch so we can bisect if anything breaks.
8. **Build `ui/textual_ui.py`** implementing the `UIBackend` protocol with the layout above.
9. **Wire Textual as default** via config; keep rich-live as fallback.
10. **Manual E2E test** — run voice-chat with Textual, confirm scrollback works, long messages render, errors show.
11. **Commit Textual UI** (phase 3 complete).

## Risks and mitigations

| Risk | Likelihood | Mitigation |
|---|---|---|
| Test imports break during file moves | High | Run tests after each individual move, not just at the end |
| Textual event loop conflicts with our asyncio worker tasks | Medium | Textual workers ARE asyncio tasks — use `@work` decorator or `self.run_worker` for lifecycle integration |
| Rich.Live and Textual coexistence at import time (e.g. double-installing signal handlers) | Low | Only one UI is imported at a time, via the factory |
| Keyboard input (Ctrl+C) handling changes in Textual | Medium | Textual captures Ctrl+C by default; we add an explicit Binding to route to clean shutdown |
| Session history grows the RichLog unboundedly | Low | RichLog has a `max_lines` parameter we can set |
| Terminal rendering looks different on user's terminal vs ours | Medium | Test on user's machine at the end before committing Phase 3 |

## Deferred work

These are valuable but explicitly NOT in this refactor:

- Anthropic API LLM backend (user said not to)
- Text-input widget (would go in Textual UI but needs extra logic for when to send the input as a user turn)
- Multi-pane layout (sidebar with metrics, separate code panel, etc.)
- Kokoro/ElevenLabs/Piper TTS split
- WAV file audio source for tests
- Integration test harness using MockAudioSource + MockLLM

All of them become easy once the protocols are in place.
