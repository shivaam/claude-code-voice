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

    def __init__(self, ws: WebSocket, chunk_queue: asyncio.Queue[AudioChunk]) -> None:
        self.ws = ws
        self.chunk_queue = chunk_queue
        self._running = False
        self._muted = False

    def start(self) -> None:
        self._running = True
        log.info("[audio-ws] started")

    def stop(self) -> None:
        """Signal the receive loop to stop.

        Note: stop() alone does not unblock a pending ``ws.receive_bytes()``.
        If the receive loop is currently awaiting a frame, the caller must
        ``task.cancel()`` the receive_loop task to unblock it. This matches
        the pattern in ``voice_chat/web/server.py``'s cleanup path.
        """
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

                # captured_at = frame-arrival wall-clock time. The browser
                # AudioWorklet buffers are short (~tens of ms), so this is
                # close enough to "end of audio" for echo suppression.
                chunk = AudioChunk(pcm=pcm_int16, captured_at=time.time())
                try:
                    self.chunk_queue.put_nowait(chunk)
                except asyncio.QueueFull:
                    log.warning("[audio-ws] queue full, dropping chunk")
        except (WebSocketDisconnect, ConnectionError):
            log.info("[audio-ws] WebSocket disconnected")
        except Exception:
            log.exception("[audio-ws] receive error")
        finally:
            self._running = False
