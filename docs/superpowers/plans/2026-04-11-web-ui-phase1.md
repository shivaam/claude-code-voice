# Web UI Phase 1 — Live Voice Learning Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a web-based UI for live voice learning sessions that runs alongside (not replacing) the existing CLI. Browser handles audio capture with echo cancellation, React renders the conversation, FastAPI+WebSocket bridges to the existing backend pipeline.

**Architecture:** FastAPI serves a React SPA and handles WebSocket connections. Each WebSocket connection creates a voice session with three new Protocol backends (WebSocketAudioSource, WebTTS, WebUI) that bridge browser audio/events to the existing ConversationLoop. STT, LLM, keyword watcher, response parser, session manager — all reused unchanged.

**Tech Stack:** Python: FastAPI, uvicorn, websockets. Frontend: React 19, TypeScript, Vite, Tailwind CSS v4, Shiki (code highlighting). Audio: Web Audio API + AudioWorklet.

---

## File Structure

### Backend (Python — inside `voice_chat/`)

| File | Responsibility |
|---|---|
| `voice_chat/web/__init__.py` | Package marker |
| `voice_chat/web/server.py` | FastAPI app, WebSocket handler, session lifecycle |
| `voice_chat/audio/websocket_source.py` | AudioSource that receives PCM from browser WS |
| `voice_chat/tts/web_tts.py` | TTSBackend that sends synthesized audio over WS |
| `voice_chat/ui/web_ui.py` | UIBackend that sends JSON events over WS |
| `voice_chat/config.py` | Add WebCfg dataclass + "web" backend options |
| `voice_chat/main.py` | Add `--web` flag entry point |

### Frontend (React — at project root `web/`)

| File | Responsibility |
|---|---|
| `web/package.json` | Dependencies and scripts |
| `web/vite.config.ts` | Vite config with WS proxy for dev |
| `web/tailwind.config.ts` | Tailwind dark theme |
| `web/tsconfig.json` | TypeScript config |
| `web/index.html` | Entry HTML |
| `web/public/audio-processor.js` | AudioWorklet for PCM extraction (must be in public/) |
| `web/src/main.tsx` | React entry point |
| `web/src/App.tsx` | Root component, WebSocket connection |
| `web/src/types.ts` | Shared TypeScript types for WS protocol |
| `web/src/hooks/useVoiceSession.ts` | WebSocket + state management hook |
| `web/src/hooks/useAudioCapture.ts` | Mic capture with AEC via AudioWorklet |
| `web/src/components/ConversationLog.tsx` | Scrollable message list |
| `web/src/components/MessageBubble.tsx` | Single user/claude turn |
| `web/src/components/CodeBlock.tsx` | Syntax-highlighted code with copy button |
| `web/src/components/InputBar.tsx` | Text input + state indicator + TTS controls |
| `web/src/index.css` | Tailwind imports + custom dark theme |

---

## Task 1: Backend — FastAPI server + WebSocket skeleton

**Files:**
- Create: `voice_chat/web/__init__.py`
- Create: `voice_chat/web/server.py`
- Modify: `pyproject.toml` — add fastapi, uvicorn deps

- [ ] **Step 1: Add web dependencies to pyproject.toml**

Add to the `dependencies` list in `pyproject.toml`:
```toml
    "fastapi>=0.115.0",
    "uvicorn[standard]>=0.30.0",
```

- [ ] **Step 2: Create `voice_chat/web/__init__.py`**

```python
"""Web UI server — FastAPI + WebSocket bridge to voice-chat pipeline."""
```

- [ ] **Step 3: Create `voice_chat/web/server.py`**

```python
"""FastAPI application serving the React SPA and WebSocket voice sessions.

Each WebSocket connection creates an independent voice session with its own
audio source, transcriber, conversation loop, and TTS — all using the same
backend pipeline as the CLI, just with web-specific Protocol implementations
that bridge browser audio/events over the WebSocket.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

from voice_chat.config import load_config
from voice_chat.keyword_watcher import KeywordWatcher
from voice_chat.llm import create_llm
from voice_chat.main import ConversationLoop, read_system_prompt
from voice_chat.response_parser import parse as parse_response
from voice_chat.session_manager import SessionManager, SessionNotFound
from voice_chat.stt import create_stt
from voice_chat.state import State

log = logging.getLogger(__name__)

app = FastAPI(title="voice-chat")

# Serve the React build from web/dist/ (production)
STATIC_DIR = Path(__file__).resolve().parent.parent.parent / "web" / "dist"
if STATIC_DIR.is_dir():
    app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")


@app.get("/")
async def index():
    """Serve the React SPA index.html."""
    index_path = STATIC_DIR / "index.html"
    if index_path.exists():
        from fastapi.responses import HTMLResponse
        return HTMLResponse(index_path.read_text())
    return {"error": "Frontend not built. Run: cd web && npm run build"}


@app.get("/api/sessions")
async def list_sessions():
    """List recent Claude Code sessions for the session picker."""
    cfg = load_config()
    sm = SessionManager(pointer_path=Path(cfg.session.pointer_file).expanduser())
    sessions = sm.list_recent(limit=20)
    return [
        {
            "uuid": s.uuid,
            "preview": s.preview[:100],
            "project_dir": s.project_dir,
            "mtime": s.mtime,
        }
        for s in sessions
    ]


@app.websocket("/ws/{session_id}")
async def voice_session(ws: WebSocket, session_id: str):
    """WebSocket endpoint for a live voice learning session.

    Each connection creates a full pipeline: audio source, STT, conversation
    loop, LLM, TTS — all communicating over this single WebSocket.

    Binary frames = PCM audio (browser→backend: mic input; backend→browser: TTS)
    Text frames = JSON events (state changes, transcription, turns, errors)
    """
    await ws.accept()
    log.info("[web] session %s: WebSocket connected", session_id[:8])

    cfg = load_config()
    cpu_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="web-cpu")

    # Resolve session
    sm = SessionManager(pointer_path=Path(cfg.session.pointer_file).expanduser())
    try:
        resolved = sm.resolve_full(session_id)
    except SessionNotFound as e:
        await ws.send_json({"type": "error", "message": str(e)})
        await ws.close()
        return

    session_cwd = resolved.cwd or None
    system_prompt = read_system_prompt(cfg.claude.append_system_prompt_file)

    # Queues for the pipeline
    audio_q: asyncio.Queue = asyncio.Queue()
    text_q: asyncio.Queue = asyncio.Queue()

    # Create web-specific backends
    from voice_chat.audio.websocket_source import WebSocketAudioSource
    from voice_chat.tts.web_tts import WebTTS
    from voice_chat.ui.web_ui import WebUI

    audio_source = WebSocketAudioSource(ws=ws, chunk_queue=audio_q)
    ui = WebUI(ws=ws)
    tts = WebTTS(ws=ws, cfg=cfg.tts, cpu_pool=cpu_pool)

    # Reuse existing backends for STT and LLM
    transcriber = create_stt(cfg.whisper, chunk_queue=audio_q, text_queue=text_q, cpu_pool=cpu_pool)
    claude_runner = create_llm(
        cfg.claude,
        session_id=resolved.uuid,
        system_prompt=system_prompt,
        cwd=session_cwd,
    )

    keyword_watcher = KeywordWatcher(
        commit=cfg.triggers.commit,
        interrupt=cfg.triggers.interrupt,
        max_edits=cfg.triggers.fuzzy_max_edits,
    )

    loop_driver = ConversationLoop(
        ui=ui,
        keyword_watcher=keyword_watcher,
        claude_runner=claude_runner,
        tts_player=tts,
        text_queue=text_q,
        cpu_pool=cpu_pool,
        audio_capture=audio_source,
    )

    # Pre-warm STT model before starting (same as CLI path)
    if hasattr(transcriber, '_load_model') and hasattr(transcriber, '_warm_model'):
        log.info("[web] loading STT model...")
        await asyncio.get_running_loop().run_in_executor(cpu_pool, transcriber._load_model)
        try:
            await asyncio.get_running_loop().run_in_executor(cpu_pool, transcriber._warm_model)
        except Exception as e:
            log.warning("[web] pre-warmup failed: %s", e)
        os.environ["HF_HUB_OFFLINE"] = "1"

    # Show last message for context
    last_msg = sm.last_assistant_message(resolved.uuid)
    if last_msg:
        parsed_last = parse_response(last_msg)
        for cb in parsed_last.code_blocks:
            ui.show_code_block(cb.language, cb.code)
        ui.commit_claude_turn("─── previous turn ───\n" + parsed_last.narration)

    # Start pipeline tasks
    audio_source.start()
    trans_task = asyncio.create_task(transcriber.run())
    driver_task = asyncio.create_task(loop_driver.run())

    # The audio source reads from the WebSocket in its own task.
    # We run until the WebSocket disconnects or an error occurs.
    audio_recv_task = asyncio.create_task(audio_source.receive_loop())

    try:
        # Wait until any task finishes (usually the WS closing)
        done, pending = await asyncio.wait(
            [audio_recv_task, trans_task, driver_task],
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in done:
            if task.exception():
                log.error("[web] task failed: %s", task.exception())
    except WebSocketDisconnect:
        log.info("[web] session %s: client disconnected", session_id[:8])
    except Exception as e:
        log.error("[web] session %s: error: %s", session_id[:8], e)
    finally:
        # Cleanup
        for task in [audio_recv_task, trans_task, driver_task]:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        audio_source.stop()
        cpu_pool.shutdown(wait=False, cancel_futures=True)
        log.info("[web] session %s: cleaned up", session_id[:8])


def start_server(host: str = "127.0.0.1", port: int = 8765):
    """Entry point: start the FastAPI server with uvicorn."""
    import uvicorn
    uvicorn.run(app, host=host, port=port, log_level="info")
```

- [ ] **Step 4: Install deps and verify server starts**

```bash
cd /Users/randomblueberries/workspace/voice-chat
uv pip install -e ".[dev]"
uv run python -c "from voice_chat.web.server import app; print('FastAPI app created')"
```

- [ ] **Step 5: Commit**

```bash
git add voice_chat/web/ pyproject.toml
git commit -m "feat(web): FastAPI server skeleton + WebSocket session handler"
```

---

## Task 2: WebSocketAudioSource — receives browser audio

**Files:**
- Create: `voice_chat/audio/websocket_source.py`

- [ ] **Step 1: Create the WebSocket audio source**

```python
"""AudioSource that receives PCM audio from the browser over WebSocket.

The browser captures mic audio via AudioWorklet (with AEC enabled),
sends raw Float32 PCM chunks as binary WebSocket frames. This source
converts them to int16 AudioChunks and pushes to the pipeline queue.

Implements voice_chat.interfaces.AudioSource via duck typing.
"""
from __future__ import annotations

import asyncio
import logging
import time

import numpy as np
from fastapi import WebSocket, WebSocketDisconnect

from voice_chat.audio.microphone import AudioChunk

log = logging.getLogger(__name__)


class WebSocketAudioSource:
    """Receives audio from browser, pushes AudioChunks to the pipeline."""

    def __init__(self, ws: WebSocket, chunk_queue: asyncio.Queue) -> None:
        self.ws = ws
        self.chunk_queue = chunk_queue
        self._running = False
        self._muted = False

    def start(self) -> None:
        self._running = True
        log.info("[audio-ws] started")

    def stop(self) -> None:
        self._running = False
        log.info("[audio-ws] stopped")

    def mute(self) -> None:
        self._muted = True

    def unmute(self) -> None:
        self._muted = False

    async def receive_loop(self) -> None:
        """Consume binary WebSocket frames as audio chunks.

        Called as an asyncio task from the server. Runs until the
        WebSocket closes or stop() is called.
        """
        try:
            while self._running:
                data = await self.ws.receive_bytes()
                if self._muted:
                    continue

                # Browser sends Float32 PCM at 16kHz
                pcm_f32 = np.frombuffer(data, dtype=np.float32)
                # Convert to int16 for pipeline compatibility
                pcm_int16 = (pcm_f32 * 32768).clip(-32768, 32767).astype(np.int16)

                chunk = AudioChunk(pcm=pcm_int16, captured_at=time.time())
                try:
                    self.chunk_queue.put_nowait(chunk)
                except asyncio.QueueFull:
                    log.warning("[audio-ws] queue full, dropping chunk")
        except WebSocketDisconnect:
            log.info("[audio-ws] WebSocket disconnected")
        except Exception as e:
            log.error("[audio-ws] receive error: %s", e)
        finally:
            self._running = False
```

- [ ] **Step 2: Verify import**

```bash
uv run python -c "from voice_chat.audio.websocket_source import WebSocketAudioSource; print('OK')"
```

- [ ] **Step 3: Commit**

```bash
git add voice_chat/audio/websocket_source.py
git commit -m "feat(audio): WebSocket audio source — receives browser PCM over WS"
```

---

## Task 3: WebTTS — send synthesized audio to browser

**Files:**
- Create: `voice_chat/tts/web_tts.py`

- [ ] **Step 1: Create WebTTS backend**

```python
"""TTSBackend that synthesizes with Kokoro and sends audio over WebSocket.

Instead of playing through local speakers (like tts/kokoro.py does),
this backend sends the raw synthesized PCM bytes as binary WebSocket
frames for the browser to play. The browser handles echo cancellation.

Cancel-safe: on asyncio.CancelledError, stops sending and the browser
stops playback.
"""
from __future__ import annotations

import asyncio
import logging
import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from fastapi import WebSocket

from voice_chat.config import TtsCfg

log = logging.getLogger(__name__)

# Chunk size for streaming audio over WS (in samples).
# At 24kHz, 4800 samples = 200ms — good balance between latency and overhead.
WS_AUDIO_CHUNK = 4800


class WebTTS:
    """Kokoro synthesis → WebSocket binary frames."""

    def __init__(self, ws: WebSocket, cfg: TtsCfg, cpu_pool: ThreadPoolExecutor) -> None:
        self.ws = ws
        self.cfg = cfg
        self.cpu_pool = cpu_pool
        self._kokoro = None
        self._try_load_kokoro()

    def _try_load_kokoro(self) -> None:
        try:
            from kokoro_onnx import Kokoro
            search_dirs = [
                os.path.expanduser("~/.cache/kokoro-onnx"),
                os.path.expanduser("~/models/kokoro"),
                "./models",
            ]
            model_path = voices_path = None
            for d in search_dirs:
                if os.path.isdir(d):
                    for f in os.listdir(d):
                        if f.endswith(".onnx") and "kokoro" in f:
                            model_path = os.path.join(d, f)
                        if f.endswith(".bin") and "voices" in f:
                            voices_path = os.path.join(d, f)
            if model_path and voices_path:
                self._kokoro = Kokoro(model_path, voices_path)
                log.info("[tts-web] kokoro loaded from %s", model_path)
            else:
                log.warning("[tts-web] kokoro model not found; TTS disabled for web")
        except Exception as e:
            log.warning("[tts-web] kokoro load failed: %s", e)

    async def speak(self, text: str) -> None:
        """Synthesize text and send audio chunks over WebSocket.

        Raises asyncio.CancelledError cleanly on barge-in.
        """
        text = text.strip()
        if not text or not self._kokoro:
            return

        loop = asyncio.get_running_loop()

        def synth():
            samples, sr = self._kokoro.create(
                text, voice=self.cfg.voice, speed=self.cfg.speed, lang="en-us"
            )
            return samples.astype(np.float32), int(sr)

        samples, sample_rate = await loop.run_in_executor(self.cpu_pool, synth)

        # Send sample rate as a JSON message first so browser can configure
        await self.ws.send_json({
            "type": "tts_start",
            "sample_rate": sample_rate,
            "total_samples": len(samples),
        })

        # Stream audio in chunks for smooth playback
        offset = 0
        while offset < len(samples):
            chunk = samples[offset : offset + WS_AUDIO_CHUNK]
            await self.ws.send_bytes(chunk.tobytes())
            offset += WS_AUDIO_CHUNK
            # Yield to event loop between chunks so cancellation can fire
            await asyncio.sleep(0)

        await self.ws.send_json({"type": "tts_end"})
        log.debug("[tts-web] sent %d samples at %dHz", len(samples), sample_rate)
```

- [ ] **Step 2: Verify import**

```bash
uv run python -c "from voice_chat.tts.web_tts import WebTTS; print('OK')"
```

- [ ] **Step 3: Commit**

```bash
git add voice_chat/tts/web_tts.py
git commit -m "feat(tts): WebTTS — sends Kokoro audio over WebSocket for browser playback"
```

---

## Task 4: WebUI — send JSON events to browser

**Files:**
- Create: `voice_chat/ui/web_ui.py`

- [ ] **Step 1: Create WebUI backend**

```python
"""UIBackend that sends JSON events over WebSocket for browser rendering.

Each UI method (set_state, commit_user_turn, etc.) serializes to a JSON
message and sends it to the connected browser. The browser renders these
events into React components.

Implements voice_chat.interfaces.UIBackend via duck typing.
"""
from __future__ import annotations

import asyncio
import logging

from fastapi import WebSocket

from voice_chat.state import State

log = logging.getLogger(__name__)


class WebUI:
    """Sends UI events as JSON over WebSocket."""

    def __init__(self, ws: WebSocket) -> None:
        self.ws = ws

    def _send(self, msg: dict) -> None:
        """Send a JSON message. Fire-and-forget from sync context."""
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self.ws.send_json(msg))
        except RuntimeError:
            log.warning("[ui-web] no running loop, dropping message: %s", msg.get("type"))

    def start(self) -> None:
        self._send({"type": "state", "state": "IDLE"})

    def stop(self) -> None:
        pass

    def set_state(self, state: State) -> None:
        self._send({"type": "state", "state": state.name})

    def update_user_draft(self, text: str) -> None:
        self._send({"type": "draft", "text": text})

    def commit_user_turn(self, text: str) -> None:
        if text.strip():
            self._send({"type": "user_turn", "text": text})

    def commit_claude_turn(self, text: str) -> None:
        if text.strip():
            self._send({"type": "claude_turn", "text": text})

    def show_code_block(self, language: str, code: str) -> None:
        self._send({"type": "code_block", "language": language, "code": code})

    def show_error(self, message: str) -> None:
        self._send({"type": "error", "message": message})

    def clear_error(self) -> None:
        self._send({"type": "clear_error"})
```

- [ ] **Step 2: Register "web" in ui factory**

Add to `voice_chat/ui/__init__.py`:

```python
    if backend == "web":
        # WebUI is created per-session in web/server.py, not via factory.
        # This branch exists only for completeness; the factory is not
        # called in the web path.
        log.warning("[ui] 'web' backend must be created per-session; use server.py")
        from voice_chat.ui.rich_live import RichLiveUI
        return RichLiveUI()
```

- [ ] **Step 3: Commit**

```bash
git add voice_chat/ui/web_ui.py voice_chat/ui/__init__.py
git commit -m "feat(ui): WebUI — sends JSON events over WebSocket for browser rendering"
```

---

## Task 5: Config + entry point for `--web`

**Files:**
- Modify: `voice_chat/config.py`
- Modify: `voice_chat/main.py`

- [ ] **Step 1: Add WebCfg to config.py**

Add after the LoggingCfg dataclass:

```python
@dataclass
class WebCfg:
    port: int = 8765
    host: str = "127.0.0.1"
    open_browser: bool = True
```

Add to the Config dataclass:
```python
    web: WebCfg = field(default_factory=WebCfg)
```

Add to DEFAULT_CONFIG_TOML:
```toml
[web]
port = 8765
host = "127.0.0.1"
open_browser = true
```

- [ ] **Step 2: Add `--web` flag to main.py**

In `parse_args()`, add:
```python
    p.add_argument(
        "--web", action="store_true",
        help="Start the web UI server instead of CLI"
    )
```

In `async_main()`, after `args = parse_args()` and before session resolution, add:
```python
    if args.web:
        from voice_chat.web.server import start_server
        cfg = load_config()
        setup_logging(cfg, args.verbose)
        port = cfg.web.port
        host = cfg.web.host
        print(f"Starting voice-chat web server at http://{host}:{port}", file=sys.stderr)
        if cfg.web.open_browser:
            import webbrowser
            webbrowser.open(f"http://{host}:{port}")
        start_server(host=host, port=port)
        return 0
```

- [ ] **Step 3: Test `--web` starts the server**

```bash
uv run voice-chat --web &
sleep 2
curl -s http://127.0.0.1:8765/api/sessions | python3 -m json.tool | head -10
kill %1
```
Expected: JSON array of sessions.

- [ ] **Step 4: Commit**

```bash
git add voice_chat/config.py voice_chat/main.py
git commit -m "feat(web): --web flag starts FastAPI server, WebCfg config"
```

---

## Task 6: React app scaffold

**Files:**
- Create: `web/` directory with Vite + React + TypeScript + Tailwind

- [ ] **Step 1: Initialize the React project**

```bash
cd /Users/randomblueberries/workspace/voice-chat
npm create vite@latest web -- --template react-ts
cd web
npm install
npm install -D tailwindcss @tailwindcss/vite
npm install shiki lucide-react
```

- [ ] **Step 2: Configure Vite with Tailwind and WS proxy**

Write `web/vite.config.ts`:
```typescript
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: {
      '/ws': {
        target: 'ws://127.0.0.1:8765',
        ws: true,
      },
      '/api': {
        target: 'http://127.0.0.1:8765',
      },
    },
  },
})
```

- [ ] **Step 3: Set up Tailwind with dark theme**

Write `web/src/index.css`:
```css
@import "tailwindcss";

:root {
  --bg: #0d1117;
  --bg-code: #161b22;
  --bg-input: #1c2128;
  --text: #e6edf3;
  --text-dim: #7d8590;
  --user-color: #3fb950;
  --claude-color: #58a6ff;
  --error-color: #f85149;
  --border: #30363d;
}

body {
  background-color: var(--bg);
  color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
  margin: 0;
  height: 100vh;
  overflow: hidden;
}

#root {
  height: 100vh;
  display: flex;
  flex-direction: column;
}
```

- [ ] **Step 4: Write TypeScript types for the WS protocol**

Write `web/src/types.ts`:
```typescript
// Backend → Browser messages
export type ServerMessage =
  | { type: 'state'; state: string }
  | { type: 'draft'; text: string }
  | { type: 'user_turn'; text: string }
  | { type: 'claude_turn'; text: string }
  | { type: 'code_block'; language: string; code: string }
  | { type: 'error'; message: string }
  | { type: 'clear_error' }
  | { type: 'tts_start'; sample_rate: number; total_samples: number }
  | { type: 'tts_end' }
  | { type: 'metrics'; turn: number; cost_usd: number; stt_speed: number }

// Browser → Backend messages
export type ClientMessage =
  | { type: 'text_input'; text: string }
  | { type: 'command'; action: 'pause' | 'resume' | 'stop' }

export interface ConversationEntry {
  id: string
  role: 'user' | 'claude' | 'code' | 'error' | 'system'
  text: string
  language?: string  // for code blocks
}

export interface SessionInfo {
  uuid: string
  preview: string
  project_dir: string
  mtime: number
}
```

- [ ] **Step 5: Write the App root component**

Write `web/src/App.tsx`:
```tsx
import { useState } from 'react'
import { ConversationLog } from './components/ConversationLog'
import { InputBar } from './components/InputBar'
import { useVoiceSession } from './hooks/useVoiceSession'
import type { SessionInfo } from './types'

function SessionPicker({ onSelect }: { onSelect: (id: string) => void }) {
  const [sessions, setSessions] = useState<SessionInfo[]>([])
  const [loading, setLoading] = useState(true)

  useState(() => {
    fetch('/api/sessions')
      .then(r => r.json())
      .then(setSessions)
      .finally(() => setLoading(false))
  })

  if (loading) return <div className="p-8 text-[var(--text-dim)]">Loading sessions...</div>

  return (
    <div className="p-8 max-w-2xl mx-auto">
      <h1 className="text-2xl font-bold mb-6">voice-chat</h1>
      <p className="text-[var(--text-dim)] mb-4">Pick a session to resume:</p>
      <div className="space-y-2">
        {sessions.map(s => (
          <button
            key={s.uuid}
            onClick={() => onSelect(s.uuid)}
            className="w-full text-left p-3 rounded border border-[var(--border)] hover:border-[var(--claude-color)] transition-colors"
          >
            <div className="text-sm font-mono text-[var(--text-dim)]">{s.uuid.slice(0, 8)}</div>
            <div className="text-sm mt-1 truncate">{s.preview}</div>
          </button>
        ))}
      </div>
    </div>
  )
}

export default function App() {
  const [sessionId, setSessionId] = useState<string | null>(null)

  if (!sessionId) {
    return <SessionPicker onSelect={setSessionId} />
  }

  return <VoiceSession sessionId={sessionId} onBack={() => setSessionId(null)} />
}

function VoiceSession({ sessionId, onBack }: { sessionId: string; onBack: () => void }) {
  const { state, entries, draft, error, sendText, isConnected } = useVoiceSession(sessionId)

  return (
    <div className="flex flex-col h-screen">
      {/* Header */}
      <header className="flex items-center justify-between px-4 py-2 border-b border-[var(--border)]">
        <button onClick={onBack} className="text-[var(--text-dim)] hover:text-[var(--text)]">
          ← back
        </button>
        <div className="flex items-center gap-2">
          <span
            className="w-2 h-2 rounded-full"
            style={{
              backgroundColor:
                state === 'LISTENING' ? 'var(--user-color)' :
                state === 'SENDING' ? '#d29922' :
                state === 'SPEAKING' ? 'var(--claude-color)' :
                'var(--text-dim)',
            }}
          />
          <span className="text-sm text-[var(--text-dim)]">{state}</span>
        </div>
        <span className="text-xs font-mono text-[var(--text-dim)]">{sessionId.slice(0, 8)}</span>
      </header>

      {/* Conversation */}
      <ConversationLog entries={entries} draft={draft} />

      {/* Error banner */}
      {error && (
        <div className="px-4 py-2 bg-red-900/30 border-t border-[var(--error-color)] text-[var(--error-color)] text-sm">
          {error}
        </div>
      )}

      {/* Input */}
      <InputBar state={state} onSend={sendText} />
    </div>
  )
}
```

- [ ] **Step 6: Write `web/src/main.tsx`**

```tsx
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
```

- [ ] **Step 7: Verify frontend builds**

```bash
cd /Users/randomblueberries/workspace/voice-chat/web
npm run dev &
sleep 3
curl -s http://localhost:5173 | head -5
kill %1
```
Expected: HTML with React root div.

- [ ] **Step 8: Commit**

```bash
cd /Users/randomblueberries/workspace/voice-chat
git add web/
git commit -m "feat(web): React + Vite + Tailwind scaffold with session picker + dark theme"
```

---

## Task 7: AudioWorklet for mic capture with AEC

**Files:**
- Create: `web/public/audio-processor.js`
- Create: `web/src/hooks/useAudioCapture.ts`

- [ ] **Step 1: Write the AudioWorklet processor**

Write `web/public/audio-processor.js`:
```javascript
/**
 * AudioWorklet processor that extracts raw PCM samples from the mic
 * and sends them to the main thread for WebSocket transmission.
 *
 * Runs in a dedicated audio thread — no DOM access, no WebSocket.
 * Communication with the main thread is via port.postMessage().
 */
class PCMExtractor extends AudioWorkletProcessor {
  constructor() {
    super()
    this._buffer = new Float32Array(0)
    // Send chunks every ~100ms at 16kHz = 1600 samples
    this._chunkSize = 1600
  }

  process(inputs, outputs, parameters) {
    const input = inputs[0]
    if (!input || !input[0]) return true

    const channelData = input[0] // mono
    // Append to buffer
    const newBuffer = new Float32Array(this._buffer.length + channelData.length)
    newBuffer.set(this._buffer)
    newBuffer.set(channelData, this._buffer.length)
    this._buffer = newBuffer

    // Send when we have enough samples
    while (this._buffer.length >= this._chunkSize) {
      const chunk = this._buffer.slice(0, this._chunkSize)
      this._buffer = this._buffer.slice(this._chunkSize)
      this.port.postMessage(chunk.buffer, [chunk.buffer])
    }

    return true
  }
}

registerProcessor('pcm-extractor', PCMExtractor)
```

- [ ] **Step 2: Write the React audio capture hook**

Write `web/src/hooks/useAudioCapture.ts`:
```typescript
import { useRef, useCallback, useEffect } from 'react'

/**
 * Hook that captures mic audio with AEC (echo cancellation) and
 * sends raw PCM chunks to the WebSocket as binary frames.
 *
 * Uses AudioWorklet for low-latency PCM extraction from the mic stream.
 * The browser's built-in AEC removes speaker output from the mic input,
 * solving the echo problem that plagued the CLI version.
 */
export function useAudioCapture(ws: WebSocket | null) {
  const ctxRef = useRef<AudioContext | null>(null)
  const streamRef = useRef<MediaStream | null>(null)

  const start = useCallback(async () => {
    if (!ws || ws.readyState !== WebSocket.OPEN) return

    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
        sampleRate: 16000,
        channelCount: 1,
      },
    })

    const ctx = new AudioContext({ sampleRate: 16000 })
    const source = ctx.createMediaStreamSource(stream)

    await ctx.audioWorklet.addModule('/audio-processor.js')
    const processor = new AudioWorkletNode(ctx, 'pcm-extractor')
    source.connect(processor)

    processor.port.onmessage = (e: MessageEvent) => {
      if (ws.readyState === WebSocket.OPEN) {
        // Send raw Float32 PCM as binary frame
        ws.send(e.data as ArrayBuffer)
      }
    }

    ctxRef.current = ctx
    streamRef.current = stream
  }, [ws])

  const stop = useCallback(() => {
    streamRef.current?.getTracks().forEach(t => t.stop())
    ctxRef.current?.close()
    streamRef.current = null
    ctxRef.current = null
  }, [])

  // Cleanup on unmount
  useEffect(() => {
    return () => stop()
  }, [stop])

  return { start, stop }
}
```

- [ ] **Step 3: Commit**

```bash
git add web/public/audio-processor.js web/src/hooks/useAudioCapture.ts
git commit -m "feat(web): AudioWorklet mic capture with browser AEC echo cancellation"
```

---

## Task 8: WebSocket hook + state management

**Files:**
- Create: `web/src/hooks/useVoiceSession.ts`

- [ ] **Step 1: Write the voice session hook**

Write `web/src/hooks/useVoiceSession.ts`:
```typescript
import { useState, useEffect, useRef, useCallback } from 'react'
import type { ServerMessage, ClientMessage, ConversationEntry } from '../types'
import { useAudioCapture } from './useAudioCapture'

let entryId = 0
function nextId() { return `entry-${++entryId}` }

export function useVoiceSession(sessionId: string) {
  const [state, setState] = useState('IDLE')
  const [entries, setEntries] = useState<ConversationEntry[]>([])
  const [draft, setDraft] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [isConnected, setIsConnected] = useState(false)
  const wsRef = useRef<WebSocket | null>(null)
  const audioCtxRef = useRef<AudioContext | null>(null)

  // TTS playback state
  const ttsQueueRef = useRef<Float32Array[]>([])
  const ttsSampleRateRef = useRef(24000)
  const ttsPlayingRef = useRef(false)

  const { start: startMic, stop: stopMic } = useAudioCapture(wsRef.current)

  // Connect WebSocket
  useEffect(() => {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    const wsUrl = `${protocol}//${window.location.host}/ws/${sessionId}`
    const ws = new WebSocket(wsUrl)
    wsRef.current = ws

    ws.binaryType = 'arraybuffer'

    ws.onopen = () => {
      setIsConnected(true)
      startMic()
    }

    ws.onmessage = (event) => {
      if (event.data instanceof ArrayBuffer) {
        // Binary = TTS audio chunk
        const samples = new Float32Array(event.data)
        ttsQueueRef.current.push(samples)
        if (!ttsPlayingRef.current) {
          playTTSQueue()
        }
        return
      }

      // JSON = UI event
      const msg: ServerMessage = JSON.parse(event.data)
      switch (msg.type) {
        case 'state':
          setState(msg.state)
          break
        case 'draft':
          setDraft(msg.text)
          break
        case 'user_turn':
          setDraft('')
          setEntries(prev => [...prev, { id: nextId(), role: 'user', text: msg.text }])
          break
        case 'claude_turn':
          setEntries(prev => [...prev, { id: nextId(), role: 'claude', text: msg.text }])
          break
        case 'code_block':
          setEntries(prev => [...prev, {
            id: nextId(), role: 'code', text: msg.code, language: msg.language,
          }])
          break
        case 'error':
          setError(msg.message)
          break
        case 'clear_error':
          setError(null)
          break
        case 'tts_start':
          ttsSampleRateRef.current = msg.sample_rate
          ttsQueueRef.current = []
          break
        case 'tts_end':
          break
      }
    }

    ws.onclose = () => {
      setIsConnected(false)
      stopMic()
    }

    return () => {
      stopMic()
      ws.close()
    }
  }, [sessionId])

  // TTS audio playback
  async function playTTSQueue() {
    if (ttsPlayingRef.current) return
    ttsPlayingRef.current = true

    if (!audioCtxRef.current) {
      audioCtxRef.current = new AudioContext({ sampleRate: ttsSampleRateRef.current })
    }
    const ctx = audioCtxRef.current

    while (ttsQueueRef.current.length > 0) {
      const samples = ttsQueueRef.current.shift()!
      const buffer = ctx.createBuffer(1, samples.length, ttsSampleRateRef.current)
      buffer.getChannelData(0).set(samples)
      const source = ctx.createBufferSource()
      source.buffer = buffer
      source.connect(ctx.destination)

      await new Promise<void>(resolve => {
        source.onended = () => resolve()
        source.start()
      })
    }

    ttsPlayingRef.current = false
  }

  // Send text message
  const sendText = useCallback((text: string) => {
    const ws = wsRef.current
    if (!ws || ws.readyState !== WebSocket.OPEN) return
    const msg: ClientMessage = { type: 'text_input', text }
    ws.send(JSON.stringify(msg))
  }, [])

  return { state, entries, draft, error, sendText, isConnected }
}
```

- [ ] **Step 2: Commit**

```bash
git add web/src/hooks/useVoiceSession.ts
git commit -m "feat(web): useVoiceSession hook — WebSocket + state + TTS playback"
```

---

## Task 9: React UI components

**Files:**
- Create: `web/src/components/ConversationLog.tsx`
- Create: `web/src/components/MessageBubble.tsx`
- Create: `web/src/components/CodeBlock.tsx`
- Create: `web/src/components/InputBar.tsx`

- [ ] **Step 1: ConversationLog**

Write `web/src/components/ConversationLog.tsx`:
```tsx
import { useEffect, useRef } from 'react'
import type { ConversationEntry } from '../types'
import { MessageBubble } from './MessageBubble'
import { CodeBlock } from './CodeBlock'

interface Props {
  entries: ConversationEntry[]
  draft: string
}

export function ConversationLog({ entries, draft }: Props) {
  const bottomRef = useRef<HTMLDivElement>(null)
  const containerRef = useRef<HTMLDivElement>(null)
  const isAtBottom = useRef(true)

  // Track if user is scrolled to bottom
  const handleScroll = () => {
    const el = containerRef.current
    if (!el) return
    isAtBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 50
  }

  // Auto-scroll to bottom only if user is already there
  useEffect(() => {
    if (isAtBottom.current) {
      bottomRef.current?.scrollIntoView({ behavior: 'instant' })
    }
  }, [entries, draft])

  return (
    <div
      ref={containerRef}
      onScroll={handleScroll}
      className="flex-1 overflow-y-auto px-4 py-4 space-y-4"
    >
      {entries.map(entry => {
        if (entry.role === 'code') {
          return <CodeBlock key={entry.id} language={entry.language || ''} code={entry.text} />
        }
        return <MessageBubble key={entry.id} entry={entry} />
      })}

      {/* Live draft */}
      {draft && (
        <div className="text-[var(--user-color)] opacity-50 italic">
          <span className="font-semibold">You: </span>
          {draft}
        </div>
      )}

      <div ref={bottomRef} />
    </div>
  )
}
```

- [ ] **Step 2: MessageBubble**

Write `web/src/components/MessageBubble.tsx`:
```tsx
import type { ConversationEntry } from '../types'

interface Props {
  entry: ConversationEntry
}

export function MessageBubble({ entry }: Props) {
  const isUser = entry.role === 'user'
  const isSystem = entry.role === 'system'
  const isError = entry.role === 'error'

  return (
    <div>
      <div
        className="text-xs font-semibold mb-1"
        style={{
          color: isUser ? 'var(--user-color)' :
                 isError ? 'var(--error-color)' :
                 isSystem ? 'var(--text-dim)' :
                 'var(--claude-color)',
        }}
      >
        {isUser ? 'You' : isError ? 'Error' : isSystem ? '' : 'Claude'}
      </div>
      <div
        className="text-sm leading-relaxed whitespace-pre-wrap"
        style={{
          color: isError ? 'var(--error-color)' :
                 isSystem ? 'var(--text-dim)' :
                 'var(--text)',
        }}
      >
        {entry.text}
      </div>
    </div>
  )
}
```

- [ ] **Step 3: CodeBlock**

Write `web/src/components/CodeBlock.tsx`:
```tsx
import { useState, useEffect, useRef } from 'react'
import { Copy, Check } from 'lucide-react'

interface Props {
  language: string
  code: string
}

export function CodeBlock({ language, code }: Props) {
  const [copied, setCopied] = useState(false)
  const [html, setHtml] = useState('')
  const codeRef = useRef<HTMLPreElement>(null)

  useEffect(() => {
    // Lazy-load Shiki for syntax highlighting
    import('shiki').then(async ({ createHighlighter }) => {
      const highlighter = await createHighlighter({
        themes: ['github-dark'],
        langs: [language || 'text'],
      })
      const highlighted = highlighter.codeToHtml(code, {
        lang: language || 'text',
        theme: 'github-dark',
      })
      setHtml(highlighted)
    }).catch(() => {
      // Fallback: plain text
      setHtml(`<pre>${code}</pre>`)
    })
  }, [code, language])

  const handleCopy = () => {
    navigator.clipboard.writeText(code)
    setCopied(true)
    setTimeout(() => setCopied(false), 2000)
  }

  return (
    <div className="relative group rounded border border-[var(--border)] bg-[var(--bg-code)] overflow-hidden">
      {/* Language label + copy button */}
      <div className="flex justify-between items-center px-3 py-1 text-xs text-[var(--text-dim)] border-b border-[var(--border)]">
        <span>{language || 'code'}</span>
        <button
          onClick={handleCopy}
          className="opacity-0 group-hover:opacity-100 transition-opacity"
        >
          {copied ? <Check size={14} /> : <Copy size={14} />}
        </button>
      </div>
      {/* Highlighted code */}
      <div
        className="p-3 text-sm overflow-x-auto [&_pre]:!bg-transparent [&_pre]:!m-0 [&_pre]:!p-0"
        dangerouslySetInnerHTML={{ __html: html || `<pre>${code}</pre>` }}
      />
    </div>
  )
}
```

- [ ] **Step 4: InputBar**

Write `web/src/components/InputBar.tsx`:
```tsx
import { useState, useCallback } from 'react'
import { Send } from 'lucide-react'

interface Props {
  state: string
  onSend: (text: string) => void
}

export function InputBar({ state, onSend }: Props) {
  const [text, setText] = useState('')

  const handleSubmit = useCallback(() => {
    if (!text.trim()) return
    onSend(text.trim())
    setText('')
  }, [text, onSend])

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      handleSubmit()
    }
  }

  return (
    <div className="border-t border-[var(--border)] px-4 py-3 bg-[var(--bg-input)]">
      <div className="flex items-center gap-2">
        <input
          type="text"
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder={
            state === 'LISTENING' ? 'Listening... say "tiger go" to commit' :
            state === 'SENDING' ? 'Claude is thinking...' :
            state === 'SPEAKING' ? 'Claude is speaking...' :
            'Type here or speak...'
          }
          className="flex-1 bg-transparent text-sm text-[var(--text)] placeholder:text-[var(--text-dim)] outline-none"
        />
        <button
          onClick={handleSubmit}
          disabled={!text.trim()}
          className="text-[var(--text-dim)] hover:text-[var(--claude-color)] disabled:opacity-30 transition-colors"
        >
          <Send size={18} />
        </button>
      </div>
    </div>
  )
}
```

- [ ] **Step 5: Verify build**

```bash
cd /Users/randomblueberries/workspace/voice-chat/web
npm run build
ls dist/
```
Expected: `dist/index.html`, `dist/assets/` with JS/CSS bundles.

- [ ] **Step 6: Commit**

```bash
cd /Users/randomblueberries/workspace/voice-chat
git add web/src/components/
git commit -m "feat(web): conversation UI components — log, messages, code blocks, input bar"
```

---

## Task 10: End-to-end integration test

- [ ] **Step 1: Build the frontend**

```bash
cd /Users/randomblueberries/workspace/voice-chat/web
npm run build
```

- [ ] **Step 2: Start the backend**

```bash
cd /Users/randomblueberries/workspace/voice-chat
uv run voice-chat --web &
```

- [ ] **Step 3: Open browser and test**

Navigate to `http://127.0.0.1:8765`. Test:

1. Session picker shows list of sessions
2. Click a session → WebSocket connects
3. State indicator shows "IDLE"
4. Previous turn from Claude appears in conversation log
5. Speak into mic → state changes to "LISTENING", draft appears
6. Say "tiger go" → state changes to "SENDING"
7. Claude responds → state "SPEAKING", text appears in log
8. TTS audio plays through browser speakers
9. Code blocks render with syntax highlighting and copy button
10. Text input works → type message, press Enter, sent as user turn
11. Scroll up in conversation → auto-scroll pauses, can read history
12. New message → if at bottom, auto-scrolls; if scrolled up, stays put

- [ ] **Step 4: Kill server**

```bash
kill %1
```

- [ ] **Step 5: Final commit**

```bash
cd /Users/randomblueberries/workspace/voice-chat
git add -A
git commit -m "feat(web): end-to-end web UI — voice learning via browser with AEC

Phase 1 complete: browser-based voice chat with echo cancellation,
React conversation UI, Kokoro TTS streaming over WebSocket, session
picker, code highlighting, text input fallback. CLI unchanged."
```

---

## Self-Review

**Spec coverage:**
- ✅ FastAPI + WebSocket server (Task 1)
- ✅ WebSocket audio source with browser AEC (Tasks 2, 7)
- ✅ WebSocket TTS output (Task 3)
- ✅ WebSocket UI events (Task 4)
- ✅ Config + `--web` flag (Task 5)
- ✅ React SPA with dark theme (Tasks 6, 9)
- ✅ Session picker (Task 6)
- ✅ Code highlighting with copy button (Task 9)
- ✅ Text input (Task 9)
- ✅ State indicator (Task 6)
- ✅ End-to-end test (Task 10)
- ⏭ TTS pause/resume/speed — deferred to Phase 1.5
- ⏭ Review mode — Phase 2
- ⏭ Flashcards — Phase 3
- ⏭ Content ingestion — Phase 4

**Placeholder scan:** No TBD/TODO markers. All code blocks are complete.

**Type consistency:**
- `ServerMessage` types in `types.ts` match `WebUI._send()` calls in Python ✅
- `AudioChunk(pcm=int16, captured_at=float)` format consistent between `websocket_source.py` and existing pipeline ✅
- `ConversationEntry` shape used consistently across components ✅
- `useVoiceSession` return type matches `App.tsx` destructuring ✅
