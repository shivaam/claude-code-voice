# claude-code-voice (`ccvoice`)

A voice interface for [Claude Code](https://docs.claude.com/en/docs/claude-code). Open any past session in your browser, **speak your turn**, hear Claude's response. Designed for slow-paced thinking — pause as long as you want, end your turn with a verbal trigger.

```
$ ccvoice
ccvoice web server at http://127.0.0.1:8765
```

A browser tab opens, you pick a session, you start talking.

## Why

Typing hurts your hands. Reading hurts your eyes. Some thinking is better done out loud — with thinking pauses of arbitrary length that normal silence-based VAD can't handle. `ccvoice` wraps your existing `claude` CLI so the voice loop reuses your Claude Pro/Max subscription auth, and resumes the same `~/.claude/projects/` sessions you already have.

## Three commands to install

You need: macOS (Apple Silicon recommended), Python 3.11+, [`uv`](https://docs.astral.sh/uv/) (`brew install uv`), Node.js (`brew install node`), and the `claude` CLI authenticated.

```bash
git clone https://github.com/shivaam/claude-code-voice
cd claude-code-voice
./scripts/install
```

The install script:
1. Verifies prerequisites
2. Creates a Python venv and installs the package
3. Builds the React frontend
4. Optionally downloads the Kokoro TTS model (~350 MB, higher quality than macOS `say`)

Then:

```bash
source .venv/bin/activate
ccvoice
```

The first run also auto-downloads Whisper (`large-v3`, ~3 GB) and silero-VAD into `~/.cache/`. Switch to `whisper.model = "small.en"` in `~/.config/voice-chat/config.toml` for ~250 MB instead.

## Use

```bash
ccvoice                                  # browser UI, picker for any recent session
ccvoice <session-uuid>                   # resume a specific session
ccvoice <search-term>                    # match against the first user message
ccvoice --list                           # list 10 recent sessions
ccvoice --tui                            # terminal UI instead of browser
ccvoice --no-open                        # start the server but don't auto-open the browser
```

In the browser:

1. Pick a session from the sidebar (or land on the picker on first launch).
2. The state strip shows `IDLE` → tap to grant mic → speak. Pause, restart sentences, think out loud.
3. Say your **commit phrase** (default `tiger go`) — your turn is sent to Claude.
4. Claude responds; the audio plays through your speakers, code blocks render with syntax highlighting in the conversation log.
5. Say your **interrupt phrase** (default `tiger stop`) to cut Claude off mid-response and take your turn back.
6. Settings (gear icon): change trigger phrases, switch between trigger / silence / both commit modes, adjust TTS speed.

## Configure

Defaults live in `~/.config/voice-chat/config.toml` (auto-generated). Common overrides:

```toml
[triggers]
commit = "tiger go"
interrupt = "tiger stop"
fuzzy_max_edits = 2
mode = "trigger"          # "trigger" | "silence" | "both"
silence_seconds = 15.0    # auto-commit if mode includes "silence"

[whisper]
model = "large-v3"        # or "small.en" for faster startup / less RAM

[tts]
engine = "kokoro"         # falls back to macOS `say` if model not downloaded
voice = "af_bella"
speed = 1.0

[claude]
model = "opus"

[web]
port = 8765
host = "127.0.0.1"
open_browser = true
```

See [`voice_chat/config.py`](voice_chat/config.py) for every key and its default.

## Architecture

One Python process, one asyncio event loop, two run modes sharing the same backend:

- **Browser mode** (default) — FastAPI + uvicorn serve the prebuilt React SPA from `web/dist/`. Each WebSocket connection is one voice session: PCM audio in, JSON state events + PCM TTS out.
- **Terminal mode** (`--tui`) — Textual full-screen UI; the same audio capture / transcriber / state machine pipeline runs in-process.

CPU-heavy ML inference (Whisper, Kokoro) runs in a `ThreadPoolExecutor` so the event loop stays responsive. Each Claude turn spawns a fresh `claude -p --resume` subprocess.

Eleven small modules with narrow Protocol-typed interfaces — STT, TTS, audio source, UI, LLM are all swappable. The full design lives in [`docs/superpowers/specs/2026-04-11-voice-chat-design.md`](docs/superpowers/specs/2026-04-11-voice-chat-design.md).

## Troubleshooting

| Symptom | Fix |
|---|---|
| `mic permission denied` | System Settings → Privacy & Security → Microphone → enable for your terminal app or browser |
| `silero-vad download failed` | Ensure `~/.cache/torch/hub/` is writable |
| `claude subprocess failed` | Run `claude --version` and `claude -p "test"` standalone first — the wrapper can't work if the CLI itself is broken |
| `kokoro model not found` | Falls back to `say` automatically; re-run `./scripts/install` to download |
| Whisper mishears the trigger | Increase `[triggers] fuzzy_max_edits` (try 3 or 4) or pick a more distinctive phrase |
| Session UUID not found | Pointer references a deleted session — run `ccvoice --list` and pick a new one |
| Usage limit reached | You've hit your Claude Pro/Max quota window. Wait it out |
| Port 8765 already in use | Change `[web] port` in your config |

## Development

```bash
# Run tests (44 unit tests across state machine, config, keyword watcher, response
# parser, session manager, claude runner. Audio/STT/TTS need hardware — manual.)
uv run pytest -v

# Frontend dev (HMR)
cd web && npm run dev
# Backend on http://127.0.0.1:8765, frontend dev server on http://127.0.0.1:5173

# Build the wheel locally (includes web/dist/ via hatch force-include)
cd web && npm run build && cd ..
uv build
```

## What's not in v1 (deliberately)

- No streaming TTS (we wait for the full Claude response — fine given slow conversation)
- No daemon mode / global hotkey
- No mid-conversation session switching from the CLI (use the browser sidebar)
- No Windows / Linux support tested
- Kokoro download is optional, not bundled in the wheel (it's 350 MB)

## Companion: claude-code-search

If you want semantic search over your Claude Code conversation history, install [`ccsearch`](https://github.com/shivaam/claude-code-search) — `ccvoice`'s session search box uses it automatically when present (and silently does without otherwise).

## License

MIT — see [LICENSE](LICENSE).
