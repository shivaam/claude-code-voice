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
