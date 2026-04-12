# voice-chat v3 — Web UI Design

**Date:** 2026-04-11
**Status:** Planning
**Author:** Design conversation with Claude

---

## Why move to web

The CLI proved the concept works. A web UI solves three problems that are fundamentally hard in a terminal:

1. **Echo cancellation.** Browsers have hardware-level AEC (Acoustic Echo Cancellation) via `getUserMedia({echoCancellation: true})`. The entire echo-rejection system we built (captured_at timestamps, hallucination filter, grace periods) becomes unnecessary.

2. **UI rendering.** Scrollback, text input, code highlighting, multi-pane layout — all native in a browser. No fighting with rich.Live or Textual's terminal ownership.

3. **Audio handling.** Web Audio API gives us proper audio stream management, gain control, visualization (waveform), and device selection — all built-in.

## Architecture

```
┌─────────────────────────────────────────────────┐
│                 Browser (localhost)               │
│                                                   │
│  ┌─────────────┐  ┌──────────────────────────┐  │
│  │ getUserMedia │  │    UI (HTML/CSS/JS)      │  │
│  │ + AEC       │  │  ┌────────────────────┐  │  │
│  │             │  │  │ conversation log   │  │  │
│  │ mic audio ──┼──┼──│ (scrollable div)   │  │  │
│  │   (PCM)     │  │  ├────────────────────┤  │  │
│  │             │  │  │ code blocks        │  │  │
│  │             │  │  │ (highlight.js)     │  │  │
│  │             │  │  ├────────────────────┤  │  │
│  │ TTS audio ◀─┼──┼──│ live draft         │  │  │
│  │  (playback) │  │  ├────────────────────┤  │  │
│  │             │  │  │ text input box     │  │  │
│  │             │  │  ├────────────────────┤  │  │
│  │             │  │  │ state + controls   │  │  │
│  └─────────────┘  │  └────────────────────┘  │  │
│                   └──────────────────────────┘  │
│                                                   │
│              WebSocket (ws://localhost:PORT)       │
└──────────────────────┬──────────────────────────┘
                       │
┌──────────────────────┴──────────────────────────┐
│              Backend (FastAPI)                    │
│                                                   │
│  WebSocket handler                                │
│  ├── receives: audio chunks (binary PCM)          │
│  ├── receives: text messages (JSON)               │
│  ├── receives: commands (JSON: pause, resume, etc)│
│  ├── sends: transcription updates (JSON)          │
│  ├── sends: Claude responses (JSON)               │
│  ├── sends: TTS audio (binary)                    │
│  └── sends: state changes (JSON)                  │
│                                                   │
│  Pipeline (same as CLI):                          │
│  ├── AudioSource: WebSocketAudio (NEW)            │
│  ├── STT: MLX Whisper (same)                      │
│  ├── KeywordWatcher (same)                        │
│  ├── ConversationLoop/StateMachine (same)         │
│  ├── LLM: Claude Code subprocess (same)           │
│  ├── ResponseParser (same)                        │
│  ├── TTS: Kokoro (same synthesis, different output)│
│  └── SessionManager (same)                        │
└───────────────────────────────────────────────────┘
```

## What stays the same

Thanks to the Protocol architecture, these modules are reused verbatim:

| Module | Why it works as-is |
|---|---|
| `stt/faster_whisper.py` | Consumes AudioChunks from a queue — doesn't care where they came from |
| `stt/mlx_whisper.py` | Same |
| `keyword_watcher.py` | Pure text logic, no I/O |
| `response_parser.py` | Pure text logic |
| `session_manager.py` | Reads JSONL files — no UI dependency |
| `llm/claude_code.py` | Subprocess wrapper — no UI dependency |
| `state.py` | Enums and dataclasses |
| `config.py` | TOML loader |

## What changes

### New: `audio/websocket_source.py`

Implements `AudioSource` protocol. Instead of reading from the mic via sounddevice, receives raw PCM chunks over WebSocket from the browser.

```python
class WebSocketAudioSource:
    """Receives PCM audio chunks from the browser over WebSocket."""

    def __init__(self, ws, chunk_queue, sample_rate=16000):
        self.ws = ws
        self.chunk_queue = chunk_queue
        # Browser sends Float32 PCM at 16kHz via AudioWorklet

    async def run(self):
        """Consume binary WebSocket messages and push to chunk_queue."""
        async for msg in self.ws.iter_bytes():
            pcm = np.frombuffer(msg, dtype=np.float32)
            # Convert to int16 for compatibility with existing pipeline
            pcm_int16 = (pcm * 32768).astype(np.int16)
            chunk = AudioChunk(pcm=pcm_int16, captured_at=time.time())
            await self.chunk_queue.put(chunk)
```

**Key difference from mic source:** no VAD here. The browser can do its own VAD (via AudioWorklet energy detection), or we keep silero-VAD on the backend side. Recommendation: keep VAD on backend for consistency — browser just streams raw audio.

Actually, better: browser sends chunks only when speech is detected (using a simple energy threshold in the AudioWorklet). This reduces WebSocket bandwidth from ~256 KB/s to near-zero when idle.

### New: `tts/web_tts.py`

Implements `TTSBackend` protocol. Instead of playing audio through sounddevice, synthesizes with Kokoro and sends the PCM bytes back over WebSocket for the browser to play.

```python
class WebTTS:
    """Synthesizes with Kokoro, sends audio over WebSocket."""

    async def speak(self, text: str):
        samples, sr = kokoro.create(text, voice=..., speed=...)
        # Send as binary WebSocket message
        await self.ws.send_bytes(samples.tobytes())
        # Browser plays it via AudioContext
```

**Cancel-safe:** when barge-in fires, we stop sending. Browser stops playback via `audioSource.stop()`.

### New: `ui/web_ui.py`

Implements `UIBackend` protocol. Instead of writing to a terminal, sends JSON messages over WebSocket that the browser renders.

```python
class WebUI:
    """Sends UI events over WebSocket for browser rendering."""

    def set_state(self, state):
        self._send({"type": "state", "state": state.name})

    def commit_user_turn(self, text):
        self._send({"type": "user_turn", "text": text})

    def commit_claude_turn(self, text):
        self._send({"type": "claude_turn", "text": text})

    def show_code_block(self, language, code):
        self._send({"type": "code_block", "language": language, "code": code})

    def show_error(self, message):
        self._send({"type": "error", "message": message})
```

### New: `web/server.py`

FastAPI app with:

```python
app = FastAPI()

@app.websocket("/ws")
async def voice_session(ws: WebSocket):
    await ws.accept()
    # Build the pipeline (same as CLI main.py but with web backends)
    audio_source = WebSocketAudioSource(ws, audio_q)
    ui = WebUI(ws)
    tts = WebTTS(ws, kokoro_instance)
    # ... same factories for STT, LLM ...
    # Run ConversationLoop exactly as in CLI
    await conversation_loop.run()
```

### New: `web/static/index.html`

Single-page app. Vanilla JS, no framework.

```
┌──── voice-chat ─────────────────── state: LISTENING 🎙 ──┐
│                                                            │
│  ┌─ conversation ────────────────────────────────────────┐│
│  │                                                        ││
│  │ Claude: [previous turn, clearly labeled]              ││
│  │                                                        ││
│  │ You: I think TypeScript adds types that are checked   ││
│  │ at compile time...                                    ││
│  │                                                        ││
│  │ Claude: Perfect. You know the core idea...            ││
│  │                                                        ││
│  │ ┌─ javascript ────────────────────────────────┐       ││
│  │ │ 1  const x: number = 42;                    │       ││
│  │ │ 2  // TypeScript checks this at compile time │       ││
│  │ └─────────────────────────────────────────────┘       ││
│  │                                                        ││
│  │ You: [live draft, updating as you speak...]           ││
│  └────────────────────────────────────────────────────────┘│
│                                                            │
│  ┌─ input ─────────────────────────────────────────────┐  │
│  │ Type a message here (or speak)             [Send]   │  │
│  └─────────────────────────────────────────────────────┘  │
│                                                            │
│  🎙 Listening    ⏱ Turn 5    💰 $0.23    📊 4.2x RT      │
└────────────────────────────────────────────────────────────┘
```

**Features:**
- Scrollable conversation div with auto-scroll-to-bottom
- Code blocks with syntax highlighting (highlight.js) + copy button
- Text input box for typed messages (keyboard + voice, your earlier ask)
- Metrics bar: state indicator, turn count, session cost, transcription speed
- Dark theme matching your terminal aesthetic
- Responsive — works on any window size

## WebSocket message protocol

### Browser → Backend

```jsonc
// Audio chunk (binary frame, not JSON)
// Raw Float32 PCM at 16kHz, mono

// Text message (typed input)
{"type": "text_input", "text": "my typed question"}

// Command
{"type": "command", "action": "pause"}    // pause audio capture
{"type": "command", "action": "resume"}   // resume
{"type": "command", "action": "stop"}     // end session
```

### Backend → Browser

```jsonc
// Transcription update (live draft)
{"type": "draft", "text": "I think the..."}

// Committed user turn
{"type": "user_turn", "text": "I think the answer is X. tiger go"}

// Claude response
{"type": "claude_turn", "text": "Good thinking. Now consider..."}

// Code block
{"type": "code_block", "language": "python", "code": "def foo(): ..."}

// State change
{"type": "state", "state": "LISTENING"}

// Error
{"type": "error", "message": "Session too long..."}

// TTS audio (binary frame)
// Raw Float32 PCM at 24kHz (Kokoro's native rate)

// Metrics
{"type": "metrics", "turn": 5, "cost_usd": 0.23, "stt_speed": 4.2}
```

## Browser audio handling

### Mic capture with AEC

```javascript
const stream = await navigator.mediaDevices.getUserMedia({
    audio: {
        echoCancellation: true,     // THE key feature
        noiseSuppression: true,
        autoGainControl: true,
        sampleRate: 16000,
        channelCount: 1,
    }
});

// AudioWorklet for low-latency PCM extraction
const ctx = new AudioContext({ sampleRate: 16000 });
const source = ctx.createMediaStreamSource(stream);
await ctx.audioWorklet.addModule('audio-processor.js');
const processor = new AudioWorkletNode(ctx, 'pcm-extractor');
source.connect(processor);

processor.port.onmessage = (e) => {
    // e.data is Float32Array of PCM samples
    ws.send(e.data.buffer);  // binary WebSocket frame
};
```

### TTS playback

```javascript
ws.addEventListener('message', async (e) => {
    if (e.data instanceof Blob) {
        // Binary = TTS audio
        const buffer = await e.data.arrayBuffer();
        const float32 = new Float32Array(buffer);
        const audioBuffer = ctx.createBuffer(1, float32.length, 24000);
        audioBuffer.getChannelData(0).set(float32);
        const source = ctx.createBufferSource();
        source.buffer = audioBuffer;
        source.connect(ctx.destination);
        source.start();
    } else {
        // JSON = UI event
        const msg = JSON.parse(e.data);
        handleUIEvent(msg);
    }
});
```

## Dependencies

### Backend (Python)
```
fastapi
uvicorn[standard]
websockets
# ... existing deps (mlx-whisper, kokoro-onnx, etc.)
```

### Frontend (JS)
```
highlight.js (CDN — no npm needed)
# That's it. Vanilla JS, no React, no build step.
```

## File layout

```
voice_chat/
├── web/
│   ├── __init__.py
│   ├── server.py          # FastAPI app + WebSocket handler
│   ├── static/
│   │   ├── index.html     # single-page app
│   │   ├── style.css      # dark theme
│   │   ├── app.js         # main JS (WebSocket, UI rendering)
│   │   └── audio-processor.js  # AudioWorklet for PCM extraction
│   └── templates/         # (optional, if using Jinja2)
├── audio/
│   ├── microphone.py      # existing CLI mic source
│   └── websocket_source.py # NEW: receives from browser
├── tts/
│   ├── kokoro.py           # existing (plays to speakers)
│   └── web_tts.py          # NEW: sends audio over WebSocket
├── ui/
│   ├── rich_live.py        # existing CLI UI
│   ├── textual_ui.py       # existing TUI
│   └── web_ui.py           # NEW: sends JSON over WebSocket
└── ... (everything else unchanged)
```

## Launch

```bash
# Start the web server
voice-chat --web                    # or: voice-chat --web --port 8765

# Opens browser automatically to http://localhost:8765
# Or: just navigate there manually
```

Config:
```toml
[ui]
backend = "web"                     # "web" | "textual" | "rich-live"

[web]
port = 8765
open_browser = true
```

## Implementation plan (rough)

| Task | Est. hours | Dependencies |
|---|---|---|
| `web/server.py` — FastAPI + WS skeleton | 2 | fastapi, uvicorn |
| `audio/websocket_source.py` — AudioSource impl | 1 | interfaces.py |
| `tts/web_tts.py` — TTSBackend impl | 1 | interfaces.py |
| `ui/web_ui.py` — UIBackend impl | 1 | interfaces.py |
| `web/static/index.html` + CSS | 3 | design mockup |
| `web/static/app.js` — WS client + UI rendering | 3 | WebSocket protocol |
| `web/static/audio-processor.js` — AudioWorklet | 1 | Web Audio API |
| Wire into main.py + config | 1 | factories |
| Test end-to-end | 2 | all of the above |
| **Total** | **~15 hours** | |

## Content ingestion

### Import existing Claude Code conversations

The app reads JSONL session files from `~/.claude/projects/` (same path
SessionManager already scans). Beyond resuming via voice, imported
sessions are parsed into structured learning sessions:

- **Chapter detection** — scan for structural markers (headings, numbered
  sections, "Chapter N" patterns) in assistant messages. The TypeScript
  SDK session has 7+ chapters with tutorials and experiments already
  structured. Surface these as navigable sections in review mode.
- **Misconception extraction** — find turns where the user was wrong and
  Claude corrected them. These become high-priority flashcard sources.
- **Key insight extraction** — find turns where the user had a breakthrough
  ("oh! so it means..."). These become review highlights.
- **Retroactive flashcard generation** — send the transcript to Claude
  with the flashcard-generation prompt. Works on any existing session,
  not just new ones.

### Reference material folder

```toml
[learning]
materials = "~/workspace/airflow-task-sdk/learning/"
```

Point the app at a folder of markdown, text, or code files. During voice
sessions, these are loaded as additional context for Claude (via
`--append-system-prompt` or injected into the user message). This means:

- Lesson plans and tutorials become the tutor's "textbook"
- Your own notes from prior sessions become context for new sessions
- Code files from your project become examples Claude can reference
- The loop closes: learn via text → review via voice → quiz via
  flashcards → Claude references your notes in future sessions

Implementation: read `.md` and `.txt` files from the configured folder,
concatenate them (with file-name headers), truncate to fit context
budget, pass as part of the system prompt. For large folders, use a
simple TF-IDF or embedding-based retrieval to pick the most relevant
files for the current topic.

## Open questions

1. **Should VAD run in the browser or backend?** Browser-side (AudioWorklet energy threshold) reduces bandwidth. Backend-side (silero-VAD) is more accurate and reuses existing code. Recommendation: start with backend VAD, optimize to browser-side later if bandwidth is an issue on localhost (it won't be).

2. **Should we keep CLI mode?** Yes — the CLI backends stay as-is. Config flag picks which mode. Some users will prefer terminal.

3. **Streaming TTS?** With WebSocket we could stream TTS chunks to the browser as they're synthesized (sentence-by-sentence) instead of waiting for the full response. Natural next step after v3 ships.

4. **Multi-session tabs?** Web UI could support multiple conversation tabs. Not in v3 but the WebSocket-per-session architecture supports it naturally.

5. **Mobile support?** Browser audio APIs work on mobile Safari and Chrome. The same localhost URL could be accessed from a phone on the same network. Would need `0.0.0.0` binding + mDNS discovery. Future work.

6. **Auth for the web server?** On localhost, no auth needed. If ever exposed to a network, add a simple token check on the WebSocket handshake.

## What this enables that CLI can't do

### Core improvements
- **Native echo cancellation** (the #1 motivator)
- **Text + voice input** side by side — type when Whisper would mangle a term, speak when thinking out loud
- **Copy/paste** from code blocks with one click
- **Keyboard shortcuts** that actually work reliably (browser event handling vs terminal escape sequences)

### TTS controls (new with web)
- **Pause/resume Kokoro mid-response** — click a button or press spacebar to pause Claude's voice, think about what was just said, resume when ready. CLI can't do this because sounddevice's OutputStream doesn't support pause cleanly.
- **Speed slider** — change Kokoro's playback speed in real-time (0.5x for difficult material, 1.5x for review). Adjusts without restarting the session.
- **Skip/replay** — jump back 10 seconds in Claude's response to re-hear something, or skip ahead.

### Side panel for follow-up questions
- **Parallel clarification chat** — a collapsible side panel where you can ask quick questions about Claude's response WITHOUT interrupting the main Socratic flow. Example: Claude explains angular momentum, you don't understand "torque" — open the side panel, type "what is torque in simple terms", get a quick answer, close the panel, continue the main conversation. The main session's context isn't polluted with your sidebar tangent.
- Implementation: side panel sends to a SEPARATE `claude -p` call (no `--resume`, fresh context with just the question + the specific excerpt you're asking about). Stateless, cheap, doesn't grow the main session's context window.

### Learning-specific features
- **Pinned context** as a visible text area you can edit mid-session
- **Session picker** as a proper dropdown, not `--list` + copy-paste UUID
- **Audio level meter** showing mic input in real time
- **Model/voice/settings panel** — change config without editing TOML
- **Metrics dashboard** — cost, latency, turn count, cache hit rate
- **Shareable sessions** — export conversation as markdown or HTML
- **Bookmarks** — mark a moment in the conversation as "important" for later review
- **Dark/light theme toggle**

### Future potential
- **Multi-session tabs** — multiple learning topics open at once
- **Mobile support** — access from phone on the same network (browser audio APIs work on mobile)
- **Collaborative learning** — two people on the same session, each with their own mic, Claude sees who said what
