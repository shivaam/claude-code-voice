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

app = FastAPI(title="ccvoice")

from voice_chat.web.practice import router as practice_router
app.include_router(practice_router)

# Serve the React build. Two locations are supported so the same code path
# works for both layouts:
#   1. Packaged install (wheel): assets are bundled into the package directory
#      via hatch's force-include rule, at voice_chat/web/static/.
#   2. Source checkout (uv pip install -e .): assets sit at <repo>/web/dist/
#      after `npm run build`.
# Prefer the packaged location so installed users don't accidentally serve a
# stale repo-relative dist that happens to be on disk.
_PACKAGED_STATIC = Path(__file__).resolve().parent / "static"
_SOURCE_STATIC = Path(__file__).resolve().parent.parent.parent / "web" / "dist"
if _PACKAGED_STATIC.is_dir():
    STATIC_DIR = _PACKAGED_STATIC
else:
    STATIC_DIR = _SOURCE_STATIC
if STATIC_DIR.is_dir() and (STATIC_DIR / "assets").is_dir():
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


def _decode_project_dir(encoded: str) -> str:
    """Claude Code encodes project paths by replacing '/' with '-'.
    e.g. '-Users-randomblueberries-workspace-airflow' → '/Users/randomblueberries/workspace/airflow'.
    We can't perfectly round-trip (original dashes in names collide), but this
    heuristic is good enough for display."""
    if not encoded:
        return ""
    return "/" + encoded.lstrip("-").replace("-", "/")


@app.get("/api/sessions")
async def list_sessions():
    """List recent Claude Code sessions for the session picker.

    Returns every session across every project; the frontend filters and
    paginates client-side (a few thousand sessions is well within what the
    browser can handle, and avoids a second round-trip when switching folders).

    ``title`` resolves preference order: custom (user-set) → ai-generated →
    the first user message ("preview"). ``title_source`` tells the UI which
    won, so it can style custom titles differently from AI ones if we want.
    """
    cfg = load_config()
    sm = SessionManager(pointer_path=Path(cfg.session.pointer_file).expanduser())
    sessions = sm.list_recent(limit=5000)

    # Claude Code occasionally copies a session JSONL into multiple
    # project_dirs (e.g. when cwd changes mid-session). Those surface here as
    # identical UUIDs in different folders. Dedupe by UUID, keeping the
    # most-recently-modified copy.
    seen: dict[str, object] = {}
    for s in sessions:
        prev = seen.get(s.uuid)
        if prev is None or s.mtime > prev.mtime:
            seen[s.uuid] = s
    sessions = sorted(seen.values(), key=lambda s: s.mtime, reverse=True)

    out = []
    for s in sessions:
        if s.custom_title:
            title, title_source = s.custom_title, "custom"
        elif s.ai_title:
            title, title_source = s.ai_title, "ai"
        else:
            title, title_source = "", "preview"
        out.append({
            "uuid": s.uuid,
            "title": title,
            "title_source": title_source,
            "preview": s.preview[:220],
            "project_dir": s.project_dir,
            "project_path": _decode_project_dir(s.project_dir),
            "project_name": (_decode_project_dir(s.project_dir).rstrip("/").rsplit("/", 1)[-1] or "~"),
            "mtime": s.mtime,
            "user_message_count": s.user_message_count,
        })
    return out


@app.get("/api/sessions/{uuid}/history")
async def session_history(uuid: str, max_events: int = 2000):
    """Return the parsed conversation history for a session as an ordered
    list of {role, text, language?, ts} entries.

    Strategy: walk the JSONL in append order and keep every user/assistant
    event. This is simpler and more robust than parentUuid-chasing (which
    breaks on forks whose parent events are system/summary types).

    Side-channel events (isSidechain=true) are Claude Code's sub-agent /
    tool-driven inner conversations — skip them so the main thread shows
    clean human↔Claude turns.
    """
    root = Path("~/.claude/projects").expanduser()
    jsonl: Path | None = None
    for project_dir in (root.iterdir() if root.exists() else []):
        if not project_dir.is_dir():
            continue
        candidate = project_dir / f"{uuid}.jsonl"
        if candidate.exists():
            jsonl = candidate
            break
    if jsonl is None:
        raise HTTPException(status_code=404, detail="session not found")

    import json
    chain: list[dict] = []
    seen_uuids: set[str] = set()
    with open(jsonl, "r", encoding="utf-8") as f:
        for line in f:
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if obj.get("type") not in ("user", "assistant"):
                continue
            if obj.get("isSidechain"):
                continue
            u = obj.get("uuid")
            # Sessions can have duplicate-uuid events after resume/compaction;
            # keep only the first to avoid double-rendering the same turn.
            if u and u in seen_uuids:
                continue
            if u:
                seen_uuids.add(u)
            chain.append(obj)
            if len(chain) >= max_events:
                break

    # Flatten to entries the frontend can render.
    entries: list[dict] = []
    for ev in chain:
        kind = ev.get("type")
        msg = ev.get("message", {}) or {}
        content = msg.get("content")
        ts = ev.get("timestamp")
        if kind == "user":
            # User entries contain either a plain string OR a list where each
            # block is a text/tool_result. We only want real user speech/text.
            text = ""
            if isinstance(content, str):
                text = content
            elif isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "text":
                        text = str(block.get("text", ""))
                        break
            text = (text or "").strip()
            if not text:
                continue
            entries.append({"role": "user", "text": text, "ts": ts})
        elif kind == "assistant":
            # Assistant content is always a list of blocks. Gather all text,
            # then split code fences out for syntax-highlighted rendering.
            if not isinstance(content, list):
                continue
            narration_parts: list[str] = []
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    narration_parts.append(str(block.get("text", "")))
            raw = "\n".join(p for p in narration_parts if p).strip()
            if not raw:
                continue
            parsed = parse_response(raw)
            # Emit code blocks as their own entries so the UI can highlight
            # them with the CodeBlock component (narration stays clean).
            for cb in parsed.code_blocks:
                entries.append({"role": "code", "language": cb.language, "text": cb.code, "ts": ts})
            narration = parsed.narration.strip()
            if narration:
                entries.append({"role": "claude", "text": narration, "ts": ts})
    return entries


@app.get("/api/search")
async def semantic_search(q: str, n: int = 20, project: str | None = None):
    """Semantic search over indexed sessions, via the ccsearch CLI.

    Returns a list of {uuid, score, snippet, summary, title, project_*} results
    ranked by embedding similarity. Falls back to an empty list (not an error)
    if ccsearch isn't installed — the UI treats that as "semantic unavailable".
    """
    import asyncio
    import shutil

    q = (q or "").strip()
    if not q:
        return []

    ccsearch_bin = shutil.which("ccsearch")
    if not ccsearch_bin:
        return []

    args = [ccsearch_bin, "search", "--json", "-n", str(max(1, min(n, 50))), q]
    if project:
        args[-1:-1] = ["--project", project]

    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=15.0)
        if proc.returncode != 0:
            log.warning("ccsearch failed (%s): %s", proc.returncode, stderr.decode()[:200])
            return []
        import json
        raw = json.loads(stdout.decode() or "[]")
    except (asyncio.TimeoutError, json.JSONDecodeError) as e:
        log.warning("ccsearch error: %s", e)
        return []

    results = []
    for r in raw:
        custom = r.get("custom_title") or ""
        ai = r.get("ai_title") or ""
        if custom:
            title, source = custom, "custom"
        elif ai:
            title, source = ai, "ai"
        else:
            title, source = "", "preview"
        pdir = r.get("project") or ""
        results.append({
            "uuid": r.get("session_id"),
            "title": title,
            "title_source": source,
            "snippet": (r.get("snippet") or "")[:400],
            "summary": (r.get("summary") or "")[:600],
            "score": r.get("score", 0.0),
            "project_dir": pdir,
            "project_path": _decode_project_dir(pdir),
            "project_name": (_decode_project_dir(pdir).rstrip("/").rsplit("/", 1)[-1] or "~"),
            "message_count": r.get("message_count", 0),
        })
    return results


class TriggersPayload(BaseModel):
    commit: str
    interrupt: str
    fuzzy_max_edits: int
    mode: str = "trigger"           # "trigger" | "silence" | "both"
    silence_seconds: float = 15.0


class TtsPayload(BaseModel):
    speed: float


class SettingsPayload(BaseModel):
    triggers: TriggersPayload
    tts: TtsPayload | None = None


@app.get("/api/settings")
async def get_settings():
    """Return current keyword-trigger + TTS settings."""
    cfg = load_config()
    return {
        "triggers": {
            "commit": cfg.triggers.commit,
            "interrupt": cfg.triggers.interrupt,
            "fuzzy_max_edits": cfg.triggers.fuzzy_max_edits,
            "mode": cfg.triggers.mode,
            "silence_seconds": cfg.triggers.silence_seconds,
        },
        "tts": {
            "speed": cfg.tts.speed,
        },
    }


@app.post("/api/settings")
async def update_settings(payload: SettingsPayload):
    """Update keyword-trigger + TTS settings. Saves to config.toml; takes
    effect on next session reconnect (not hot-reloaded into the running
    ConversationLoop)."""
    from voice_chat.config import save_config

    commit = payload.triggers.commit.strip()
    interrupt = payload.triggers.interrupt.strip()
    edits = payload.triggers.fuzzy_max_edits
    mode = payload.triggers.mode
    silence_s = payload.triggers.silence_seconds

    # Commit/interrupt phrases only required when they can actually fire.
    if mode in ("trigger", "both") and (not commit or not interrupt):
        raise HTTPException(status_code=400, detail="commit and interrupt must be non-empty")
    # Interrupt is always needed (barge-in during SPEAKING).
    if not interrupt:
        raise HTTPException(status_code=400, detail="interrupt must be non-empty")
    if not (0 <= edits <= 10):
        raise HTTPException(status_code=400, detail="fuzzy_max_edits must be in [0, 10]")
    if mode not in ("trigger", "silence", "both"):
        raise HTTPException(status_code=400, detail="mode must be trigger, silence, or both")
    if not (1.0 <= silence_s <= 120.0):
        raise HTTPException(status_code=400, detail="silence_seconds must be in [1, 120]")

    cfg = load_config()
    cfg.triggers.commit = commit or cfg.triggers.commit
    cfg.triggers.interrupt = interrupt
    cfg.triggers.fuzzy_max_edits = edits
    cfg.triggers.mode = mode
    cfg.triggers.silence_seconds = silence_s

    if payload.tts is not None:
        speed = payload.tts.speed
        if not (0.5 <= speed <= 1.5):
            raise HTTPException(status_code=400, detail="tts.speed must be in [0.5, 1.5]")
        cfg.tts.speed = speed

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
        commit_mode=cfg.triggers.mode,
        silence_seconds=cfg.triggers.silence_seconds,
    )

    # History is now loaded by the frontend via /api/sessions/{uuid}/history
    # on mount, so we don't push a "previous turn" marker on WS connect.
    # The frontend seeds its entries[] from the full parsed transcript.

    # Warm STT in the background so it doesn't block the UI. The transcriber's
    # run() loop also lazily loads the model on first chunk; this warmup just
    # avoids the "first-turn is 2-5s slower" effect. Audio frames from the
    # browser queue up in audio_q during warmup and get processed once ready.
    async def _warmup_stt():
        if not (hasattr(transcriber, '_load_model') and hasattr(transcriber, '_warm_model')):
            return
        log.info("[web] loading STT model (background)...")
        try:
            await asyncio.get_running_loop().run_in_executor(cpu_pool, transcriber._load_model)
            await asyncio.get_running_loop().run_in_executor(cpu_pool, transcriber._warm_model)
        except Exception as e:
            log.warning("[web] pre-warmup failed: %s", e)
        os.environ["HF_HUB_OFFLINE"] = "1"
        log.info("[web] STT ready")
    warmup_task = asyncio.create_task(_warmup_stt())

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
        for task in (driver_task, trans_task, audio_recv_task, warmup_task):
            task.cancel()
        # Bounded wait — if any task swallows CancelledError we don't hang.
        for task in (driver_task, trans_task, audio_recv_task, warmup_task):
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
