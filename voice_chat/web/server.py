"""FastAPI application serving the React SPA and WebSocket voice sessions.

Each WebSocket connection creates an independent voice session with its own
audio source, transcriber, conversation loop, and TTS — all using the same
backend pipeline as the CLI, just with web-specific Protocol implementations
that bridge browser audio/events over the WebSocket.
"""
from __future__ import annotations

import asyncio
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from voice_chat.config import load_config
from voice_chat.keyword_watcher import KeywordWatcher
from voice_chat.llm import create_llm
from voice_chat.main import ConversationLoop, read_system_prompt
from voice_chat.response_parser import parse as parse_response
from voice_chat.session_manager import SessionManager, SessionNotFound
from voice_chat.stt import create_stt

log = logging.getLogger(__name__)

app = FastAPI(title="voice-chat")

from voice_chat.web.practice import router as practice_router
app.include_router(practice_router)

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


@app.get("/audio-processor.js")
async def audio_processor_js():
    """Serve the AudioWorklet from dist/ root. Vite copies public/ files
    to the dist root at build time; this route makes them reachable."""
    from fastapi.responses import FileResponse
    from fastapi import HTTPException
    path = STATIC_DIR / "audio-processor.js"
    if not path.exists():
        raise HTTPException(status_code=404, detail="audio-processor.js not in dist/")
    return FileResponse(path, media_type="application/javascript")


@app.get("/favicon.svg")
async def favicon():
    from fastapi.responses import FileResponse
    from fastapi import HTTPException
    path = STATIC_DIR / "favicon.svg"
    if not path.exists():
        raise HTTPException(status_code=404)
    return FileResponse(path, media_type="image/svg+xml")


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


class TriggersPayload(BaseModel):
    commit: str
    interrupt: str
    fuzzy_max_edits: int


class SettingsPayload(BaseModel):
    triggers: TriggersPayload


@app.get("/api/settings")
async def get_settings():
    """Return the current keyword-trigger settings."""
    cfg = load_config()
    return {
        "triggers": {
            "commit": cfg.triggers.commit,
            "interrupt": cfg.triggers.interrupt,
            "fuzzy_max_edits": cfg.triggers.fuzzy_max_edits,
        }
    }


@app.post("/api/settings")
async def update_settings(payload: SettingsPayload):
    """Update keyword-trigger settings. Saves to config.toml; takes effect
    on next session reconnect (not hot-reloaded into the running
    ConversationLoop)."""
    from voice_chat.config import save_config

    commit = payload.triggers.commit.strip()
    interrupt = payload.triggers.interrupt.strip()
    edits = payload.triggers.fuzzy_max_edits

    if not commit or not interrupt:
        raise HTTPException(status_code=400, detail="commit and interrupt must be non-empty")
    if not (0 <= edits <= 10):
        raise HTTPException(status_code=400, detail="fuzzy_max_edits must be in [0, 10]")

    cfg = load_config()
    cfg.triggers.commit = commit
    cfg.triggers.interrupt = interrupt
    cfg.triggers.fuzzy_max_edits = edits
    save_config(cfg)

    return {"ok": True, "requires_restart": True}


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
        import contextlib
        with contextlib.suppress(Exception):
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

    audio_source = WebSocketAudioSource(ws=ws, chunk_queue=audio_q, cfg=cfg.vad)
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
        done, _pending = await asyncio.wait(
            [audio_recv_task, trans_task, driver_task],
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in done:
            exc = task.exception()
            if exc is not None:
                log.error("[web] task failed: %s", exc)
    except WebSocketDisconnect:
        log.info("[web] session %s: client disconnected", session_id[:8])
    except Exception as e:
        log.error("[web] session %s: error: %s", session_id[:8], e)
    finally:
        # Cancel in consumer-to-producer order: driver consumes from the
        # text queue and calls out to LLM/UI/TTS; transcriber feeds it;
        # audio_recv is the source. Cancelling the driver first avoids
        # it writing to a closed WebSocket mid-LLM-call.
        for task in (driver_task, trans_task, audio_recv_task):
            task.cancel()
        # Bounded wait — if any task swallows CancelledError we don't hang.
        for task in (driver_task, trans_task, audio_recv_task):
            try:
                await asyncio.wait_for(task, timeout=2.0)
            except asyncio.TimeoutError:
                log.warning("[web] task %s did not exit within 2s", task.get_name())
            except asyncio.CancelledError:
                pass
            except Exception as e:
                log.debug("[web] task cleanup raised: %s", e)
        audio_source.stop()
        cpu_pool.shutdown(wait=False, cancel_futures=True)
        log.info("[web] session %s: cleaned up", session_id[:8])


def start_server(host: str = "127.0.0.1", port: int = 8765):
    """Entry point: start the FastAPI server with uvicorn."""
    import uvicorn
    uvicorn.run(app, host=host, port=port, log_level="info")
