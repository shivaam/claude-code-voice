"""Kokoro TTS + sounddevice playback, cancelable.

Synthesis runs in a thread pool. Playback uses sounddevice.OutputStream
with an explicit buffer so we can abort cleanly on interruption.

Falls back to macOS `say` command if Kokoro fails to import or synthesize.
"""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import sounddevice as sd

from voice_chat.config import TtsCfg

log = logging.getLogger(__name__)


class TtsPlayer:
    """Narration synthesizer + player, cancel-safe."""

    def __init__(self, cfg: TtsCfg, cpu_pool: ThreadPoolExecutor) -> None:
        self.cfg = cfg
        self.cpu_pool = cpu_pool
        self._kokoro = None
        self._kokoro_available = False
        self._try_load_kokoro()
        self._current_stream: sd.OutputStream | None = None

    def _try_load_kokoro(self) -> None:
        if self.cfg.engine != "kokoro":
            return
        try:
            from kokoro_onnx import Kokoro

            search_dirs = [
                os.path.expanduser("~/.cache/kokoro-onnx"),
                os.path.expanduser("~/models/kokoro"),
                "./models",
            ]
            model_path = None
            voices_path = None
            for d in search_dirs:
                if os.path.isdir(d):
                    for f in os.listdir(d):
                        if f.endswith(".onnx") and "kokoro" in f:
                            model_path = os.path.join(d, f)
                        if f.endswith(".bin") and "voices" in f:
                            voices_path = os.path.join(d, f)
            if model_path and voices_path:
                self._kokoro = Kokoro(model_path, voices_path)
                self._kokoro_available = True
                log.info("kokoro-onnx loaded from %s", model_path)
            else:
                log.warning(
                    "kokoro model/voices not found in %s — falling back to macOS 'say'. "
                    "Download kokoro-v*.onnx and voices-v*.bin to ~/.cache/kokoro-onnx/",
                    search_dirs,
                )
        except Exception as e:
            log.warning(
                "failed to load kokoro-onnx (%s); falling back to macOS 'say'", e
            )

    async def speak(self, text: str) -> None:
        """Synthesize `text` and play it through default output.

        Raises asyncio.CancelledError cleanly if interrupted — stops the
        output stream and drops unplayed audio.
        """
        text = text.strip()
        if not text:
            return

        if self._kokoro_available:
            try:
                await self._speak_kokoro(text)
                return
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning(
                    "kokoro synthesis failed (%s); falling back to 'say' for this turn",
                    e,
                )

        await self._speak_say(text)

    async def _speak_kokoro(self, text: str) -> None:
        loop = asyncio.get_running_loop()

        def synth() -> tuple[np.ndarray, int]:
            samples, sr = self._kokoro.create(
                text, voice=self.cfg.voice, speed=self.cfg.speed, lang="en-us"
            )
            return samples.astype(np.float32), int(sr)

        samples, sample_rate = await loop.run_in_executor(self.cpu_pool, synth)

        # Play via OutputStream so we can abort cleanly
        await self._play_numpy(samples, sample_rate)

    async def _play_numpy(self, samples: np.ndarray, sample_rate: int) -> None:
        """Play a numpy array through the default output device, cancel-safe."""
        loop = asyncio.get_running_loop()
        finished = asyncio.Event()
        idx = 0
        blocksize = 1024

        def callback(outdata, frames, time_info, status):
            nonlocal idx
            if status:
                log.debug("playback status: %s", status)
            end = idx + frames
            out = samples[idx:end]
            if len(out) < frames:
                outdata[: len(out), 0] = out
                outdata[len(out) :, 0] = 0
                idx = len(samples)
                loop.call_soon_threadsafe(finished.set)
                raise sd.CallbackStop
            else:
                outdata[:, 0] = out
                idx = end

        stream = sd.OutputStream(
            samplerate=sample_rate,
            channels=1,
            dtype="float32",
            blocksize=blocksize,
            callback=callback,
        )
        self._current_stream = stream
        try:
            stream.start()
            try:
                await finished.wait()
            except asyncio.CancelledError:
                stream.abort()
                raise
        finally:
            try:
                if stream.active:
                    stream.stop()
                stream.close()
            except Exception as e:
                log.debug("error closing output stream: %s", e)
            self._current_stream = None

    async def _speak_say(self, text: str) -> None:
        """Fallback: use macOS `say` command."""
        if not shutil.which("say"):
            log.error("no TTS engine available: kokoro failed and `say` not found")
            return

        proc = await asyncio.create_subprocess_exec(
            "say",
            "-r",
            str(int(180 * self.cfg.speed)),  # base rate 180 wpm * speed
            text,
        )
        try:
            await proc.wait()
        except asyncio.CancelledError:
            proc.kill()
            await proc.wait()
            raise
