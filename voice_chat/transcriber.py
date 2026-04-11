"""faster-whisper wrapper.

Consumes AudioChunks from one asyncio queue, produces TranscribedSegments
on another. Inference runs in a thread pool to avoid blocking the event loop.
"""
from __future__ import annotations

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from voice_chat.audio_capture import AudioChunk, SAMPLE_RATE
from voice_chat.config import WhisperCfg
from voice_chat.state import TranscribedSegment

log = logging.getLogger(__name__)


class Transcriber:
    def __init__(
        self,
        cfg: WhisperCfg,
        chunk_queue: asyncio.Queue,
        text_queue: asyncio.Queue,
        cpu_pool: ThreadPoolExecutor,
    ) -> None:
        self.cfg = cfg
        self.chunk_queue = chunk_queue
        self.text_queue = text_queue
        self.cpu_pool = cpu_pool
        self._model = None
        self._running = False
        self._stream_clock: float = 0.0

    def _load_model(self):
        from faster_whisper import WhisperModel

        device = self.cfg.device
        if device == "auto":
            # faster-whisper auto on Apple Silicon: CPU with int8 is fastest
            # (it doesn't currently support MPS well)
            device = "cpu"
        self._model = WhisperModel(
            self.cfg.model,
            device=device,
            compute_type="int8",
        )

    async def run(self) -> None:
        """Consume loop. Runs until cancelled."""
        if self._model is None:
            log.debug("loading faster-whisper model %s", self.cfg.model)
            await asyncio.get_running_loop().run_in_executor(
                self.cpu_pool, self._load_model
            )
            log.debug("faster-whisper model ready")

        self._running = True
        while self._running:
            chunk: AudioChunk = await self.chunk_queue.get()
            try:
                segment = await asyncio.get_running_loop().run_in_executor(
                    self.cpu_pool, self._transcribe, chunk
                )
                if segment is not None and segment.text.strip():
                    await self.text_queue.put(segment)
            except Exception as e:
                log.warning("transcription failed: %s", e)
                continue

    def stop(self) -> None:
        self._running = False

    def _transcribe(self, chunk: AudioChunk) -> TranscribedSegment | None:
        """Run faster-whisper on a chunk. Returns a TranscribedSegment."""
        # faster-whisper wants float32 in [-1, 1]
        audio_f32 = chunk.pcm.astype(np.float32) / 32768.0
        duration = len(audio_f32) / SAMPLE_RATE

        log.debug("[transcribe] received chunk: %.2fs (%d samples)", duration, len(audio_f32))
        segments, info = self._model.transcribe(
            audio_f32,
            language=self.cfg.language,
            beam_size=1,
            vad_filter=False,  # we already VAD'd upstream
            condition_on_previous_text=False,
            no_speech_threshold=0.95,   # very permissive — only drop if >95% confident it's silence
        )
        # Force iteration — faster-whisper is a generator
        segment_list = list(segments)
        log.debug(
            "[transcribe] whisper returned %d segments, no_speech_prob=%.3f, lang=%s",
            len(segment_list),
            getattr(info, "all_language_probs", [(None, 0.0)])[0][1] if getattr(info, "all_language_probs", None) else -1,
            getattr(info, "language", "?"),
        )
        for i, s in enumerate(segment_list):
            log.debug(
                "[transcribe]   seg[%d]: text=%r avg_logprob=%.3f no_speech_prob=%.3f",
                i,
                s.text,
                getattr(s, "avg_logprob", 0.0),
                getattr(s, "no_speech_prob", 0.0),
            )
        texts = [s.text for s in segment_list]
        combined = " ".join(t.strip() for t in texts).strip()
        if not combined:
            log.debug("[transcribe] -> empty, returning None")
            return None

        start = self._stream_clock
        end = start + duration
        self._stream_clock = end
        log.debug("[transcribe] -> emitted: %r", combined)
        return TranscribedSegment(text=combined, start=start, end=end)
