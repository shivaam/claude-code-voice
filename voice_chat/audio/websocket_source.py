"""AudioSource that receives PCM audio from the browser over WebSocket
and runs silero-VAD to emit speech segments to the pipeline.

The browser captures mic audio via AudioWorklet (with AEC enabled),
streams raw Float32 PCM at 16 kHz. This source buffers incoming frames
into 512-sample silero-VAD blocks, runs VAD, and accumulates voiced
frames into speech segments that end after a silence threshold — same
logic as ``audio/microphone.py`` but with the browser as the source.

Without VAD, Whisper would run on silence and hallucinate canned
training-data phrases ("you you you", "Like, comment, subscribe!"
etc.), so VAD is mandatory here.

Implements ``voice_chat.interfaces.AudioSource`` via duck typing.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Optional

import numpy as np
from fastapi import WebSocket, WebSocketDisconnect

from voice_chat.audio.microphone import AudioChunk, FRAME_SAMPLES, SAMPLE_RATE
from voice_chat.config import VadCfg

log = logging.getLogger(__name__)


class WebSocketAudioSource:
    """Receives browser audio, runs VAD, pushes speech AudioChunks to pipeline."""

    def __init__(
        self,
        ws: WebSocket,
        chunk_queue: asyncio.Queue[AudioChunk],
        cfg: Optional[VadCfg] = None,
    ) -> None:
        self.ws = ws
        self.chunk_queue = chunk_queue
        self.cfg = cfg or VadCfg()
        self._running = False
        self._muted = False
        self._vad = None

        # VAD segmentation state (mirrors audio/microphone.py)
        self._frame_buffer = np.empty(0, dtype=np.int16)
        self._voiced_frames: list[np.ndarray] = []
        self._silence_frames = 0
        self._in_speech = False

        frame_ms = (FRAME_SAMPLES / SAMPLE_RATE) * 1000
        self._silence_threshold_frames = max(1, int(self.cfg.min_silence_ms / frame_ms))
        self._min_speech_frames = max(1, int(self.cfg.min_speech_ms / frame_ms))

    def _load_vad(self) -> None:
        from silero_vad import load_silero_vad
        self._vad = load_silero_vad()

    def start(self) -> None:
        if self._vad is None:
            log.info("[audio-ws] loading silero-vad model")
            self._load_vad()
        self._running = True
        log.info(
            "[audio-ws] started (min_speech=%dms, min_silence=%dms)",
            self.cfg.min_speech_ms,
            self.cfg.min_silence_ms,
        )

    def stop(self) -> None:
        """Signal the receive loop to stop.

        Note: stop() alone does not unblock a pending ``ws.receive_bytes()``.
        If the receive loop is currently awaiting a frame, the caller must
        ``task.cancel()`` the receive_loop task to unblock it.
        """
        self._running = False
        log.info("[audio-ws] stopped")

    def mute(self) -> None:
        """Discard incoming audio (used during TTS playback to prevent
        feedback — though the browser's AEC makes this mostly redundant)."""
        self._muted = True
        self._voiced_frames = []
        self._silence_frames = 0
        self._in_speech = False

    def unmute(self) -> None:
        self._muted = False

    def _is_voiced(self, frame_int16: np.ndarray) -> bool:
        """Run silero-vad on one 512-sample frame. Returns True if voiced."""
        import torch

        f = frame_int16.astype(np.float32) / 32768.0
        tensor = torch.from_numpy(f)
        with torch.no_grad():
            score = self._vad(tensor, SAMPLE_RATE).item()
        return score >= 0.5

    def _emit_speech_segment(self) -> None:
        """End-of-segment check: emit accumulated voiced frames if long enough."""
        n_frames = len(self._voiced_frames)
        if n_frames >= self._min_speech_frames:
            pcm = np.concatenate(self._voiced_frames)
            duration_s = len(pcm) / SAMPLE_RATE
            log.info(
                "[audio-ws] emitting speech chunk: %d frames, %.2fs",
                n_frames,
                duration_s,
            )
            chunk = AudioChunk(pcm=pcm, captured_at=time.time())
            try:
                self.chunk_queue.put_nowait(chunk)
            except asyncio.QueueFull:
                log.warning("[audio-ws] queue full, dropping chunk")
        else:
            log.debug(
                "[audio-ws] speech too short (%d frames < %d min)",
                n_frames,
                self._min_speech_frames,
            )
        self._voiced_frames = []
        self._silence_frames = 0
        self._in_speech = False

    def _process_frame(self, frame: np.ndarray) -> None:
        """Run VAD state machine on one 512-sample int16 frame."""
        is_voiced = self._is_voiced(frame)
        if is_voiced:
            self._voiced_frames.append(frame)
            self._silence_frames = 0
            self._in_speech = True
        else:
            if self._in_speech:
                # Include trailing silence for Whisper context
                self._voiced_frames.append(frame)
                self._silence_frames += 1
                if self._silence_frames >= self._silence_threshold_frames:
                    self._emit_speech_segment()

    async def receive_loop(self) -> None:
        """Consume binary WS frames, slice into VAD-sized frames, run VAD."""
        chunks_seen = 0
        try:
            while self._running:
                data = await self.ws.receive_bytes()
                chunks_seen += 1
                if chunks_seen in (1, 10, 100) or chunks_seen % 500 == 0:
                    # Diagnostic: confirm bytes are actually flowing and in the
                    # expected range. Float32 PCM at 16kHz = 6.4KB / 100ms.
                    pcm_f32_peek = np.frombuffer(data, dtype=np.float32)
                    peak = float(np.max(np.abs(pcm_f32_peek))) if len(pcm_f32_peek) else 0.0
                    log.info(
                        "[audio-ws] chunks=%d bytes=%d samples=%d peak=%.4f",
                        chunks_seen, len(data), len(pcm_f32_peek), peak,
                    )
                if self._muted:
                    continue

                # Browser sends Float32 PCM at 16kHz — convert to int16
                pcm_f32 = np.frombuffer(data, dtype=np.float32)
                pcm_int16 = (pcm_f32 * 32768).clip(-32768, 32767).astype(np.int16)

                # Append to buffer, slice into 512-sample frames for silero-VAD
                self._frame_buffer = np.concatenate([self._frame_buffer, pcm_int16])

                while len(self._frame_buffer) >= FRAME_SAMPLES:
                    frame = self._frame_buffer[:FRAME_SAMPLES]
                    self._frame_buffer = self._frame_buffer[FRAME_SAMPLES:]
                    self._process_frame(frame)

        except (WebSocketDisconnect, ConnectionError):
            log.info("[audio-ws] WebSocket disconnected")
        except Exception:
            log.exception("[audio-ws] receive error")
        finally:
            self._running = False
