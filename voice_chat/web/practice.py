"""Keyword practice mode — WebSocket endpoint that transcribes user speech
and reports Levenshtein distance to the user's proposed commit and interrupt
phrases, without touching the LLM or TTS pipeline.

Lets users validate that Whisper reliably hears their chosen triggers
before running real learning sessions.
"""
from __future__ import annotations

import asyncio
import logging
import os
from concurrent.futures import ThreadPoolExecutor

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from voice_chat.audio.websocket_source import WebSocketAudioSource
from voice_chat.config import load_config
from voice_chat.keyword_watcher import fuzzy_match_distance
from voice_chat.stt import create_stt

log = logging.getLogger(__name__)

router = APIRouter()


@router.websocket("/ws/practice")
async def practice_session(
    ws: WebSocket,
    commit: str = "",
    interrupt: str = "",
    max_edits: int = 3,
):
    """WebSocket practice endpoint.

    Query params:
        commit:    the commit phrase to test against
        interrupt: the interrupt phrase to test against
        max_edits: fuzzy threshold (distance <= threshold means "matched")

    Protocol:
        Browser → backend: binary Float32 PCM frames (same AudioWorklet
                           output as the main session)
        Backend → browser: JSON events
            {"type":"ready"}                   — STT loaded, speak now
            {"type":"result",
             "attempt": N,
             "heard": "...",
             "commit": {"distance":D, "threshold":T, "matched":bool},
             "interrupt": {"distance":D, "threshold":T, "matched":bool}}
            {"type":"error", "message":"..."}
    """
    await ws.accept()
    log.info("[practice] connected commit=%r interrupt=%r max_edits=%d",
             commit, interrupt, max_edits)

    if not commit or not interrupt:
        await ws.send_json({
            "type": "error",
            "message": "commit and interrupt query params are required",
        })
        await ws.close()
        return

    cfg = load_config()
    cpu_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="practice-cpu")

    audio_q: asyncio.Queue = asyncio.Queue()
    text_q: asyncio.Queue = asyncio.Queue()

    audio_source = WebSocketAudioSource(ws=ws, chunk_queue=audio_q, cfg=cfg.vad)
    transcriber = create_stt(
        cfg.whisper, chunk_queue=audio_q, text_queue=text_q, cpu_pool=cpu_pool
    )

    # Pre-warm STT (same pattern as the main session)
    if hasattr(transcriber, "_load_model") and hasattr(transcriber, "_warm_model"):
        log.info("[practice] loading STT model...")
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(cpu_pool, transcriber._load_model)
        try:
            await loop.run_in_executor(cpu_pool, transcriber._warm_model)
        except Exception as e:
            log.warning("[practice] pre-warmup failed: %s", e)
        os.environ["HF_HUB_OFFLINE"] = "1"

    audio_source.start()
    await ws.send_json({"type": "ready"})

    trans_task = asyncio.create_task(transcriber.run())
    audio_recv_task = asyncio.create_task(audio_source.receive_loop())

    attempt = 0

    async def consume_transcripts():
        """Read segments from text_q and report results to the browser."""
        nonlocal attempt
        while True:
            seg = await text_q.get()
            attempt += 1
            heard = seg.text.strip()
            commit_d = fuzzy_match_distance(heard, commit)
            interrupt_d = fuzzy_match_distance(heard, interrupt)
            result = {
                "type": "result",
                "attempt": attempt,
                "heard": heard,
                "commit": {
                    "distance": commit_d,
                    "threshold": max_edits,
                    "matched": commit_d <= max_edits,
                },
                "interrupt": {
                    "distance": interrupt_d,
                    "threshold": max_edits,
                    "matched": interrupt_d <= max_edits,
                },
            }
            try:
                await ws.send_json(result)
            except Exception as e:
                log.info("[practice] send failed: %s", e)
                return

    consumer_task = asyncio.create_task(consume_transcripts())

    try:
        done, _pending = await asyncio.wait(
            [audio_recv_task, trans_task, consumer_task],
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in done:
            exc = task.exception()
            if exc is not None and not isinstance(exc, WebSocketDisconnect):
                log.error("[practice] task failed: %s", exc)
    except WebSocketDisconnect:
        log.info("[practice] disconnected")
    except Exception as e:
        log.error("[practice] error: %s", e)
    finally:
        for task in (consumer_task, trans_task, audio_recv_task):
            task.cancel()
        for task in (consumer_task, trans_task, audio_recv_task):
            try:
                await asyncio.wait_for(task, timeout=2.0)
            except (asyncio.TimeoutError, asyncio.CancelledError, Exception):
                pass
        audio_source.stop()
        cpu_pool.shutdown(wait=False, cancel_futures=True)
        log.info("[practice] cleaned up")
