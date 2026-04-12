"""faster-whisper wrapper.

Consumes AudioChunks from one asyncio queue, produces TranscribedSegments
on another. Inference runs in a thread pool to avoid blocking the event loop.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from voice_chat.audio.microphone import AudioChunk, SAMPLE_RATE
from voice_chat.config import WhisperCfg
from voice_chat.state import TranscribedSegment, is_hallucination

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
            # (it doesn't currently support MPS well via CTranslate2)
            device = "cpu"

        # Apple Silicon big.LITTLE: M-series chips have N performance cores
        # + M efficiency cores. Scheduling CTranslate2 threads across both
        # core types HURTS throughput because the scheduler work-steals
        # between asymmetric cores. Pin to P-core count for best throughput.
        #
        # Heuristic: query sysctl for perflevel0 (P-cores) on macOS. Fallback
        # to 4 if unknown (safe default, matches faster-whisper's own default).
        p_cores = self._detect_p_cores()
        cpu_threads = p_cores or 4

        log.info(
            "loading faster-whisper model=%s device=%s cpu_threads=%d",
            self.cfg.model,
            device,
            cpu_threads,
        )
        self._model = WhisperModel(
            self.cfg.model,
            device=device,
            compute_type="int8",
            cpu_threads=cpu_threads,
            num_workers=1,
        )

    @staticmethod
    def _detect_p_cores() -> int:
        """Return performance-core count on macOS, 0 if unknown."""
        try:
            import subprocess
            out = subprocess.check_output(
                ["sysctl", "-n", "hw.perflevel0.logicalcpu"],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
            return int(out)
        except Exception:
            return 0

    def _warm_model(self):
        """Run a dummy inference so the first real chunk isn't 1-2s slower
        than subsequent ones."""
        t0 = time.time()
        dummy = np.zeros(SAMPLE_RATE, dtype=np.float32)  # 1 second of silence
        try:
            segments, _ = self._model.transcribe(
                dummy,
                language=self.cfg.language,
                beam_size=1,
                vad_filter=False,
                condition_on_previous_text=False,
                without_timestamps=True,
                no_speech_threshold=0.95,
            )
            list(segments)  # force eval
            log.info("whisper warmup complete in %.2fs", time.time() - t0)
        except Exception as e:
            log.warning("whisper warmup failed (%s); continuing anyway", e)

    async def run(self) -> None:
        """Consume loop. Runs until cancelled."""
        if self._model is None:
            log.info("loading faster-whisper model %s", self.cfg.model)
            t0 = time.time()
            await asyncio.get_running_loop().run_in_executor(
                self.cpu_pool, self._load_model
            )
            log.info("faster-whisper loaded in %.2fs", time.time() - t0)
            # Warm the model with a dummy inference so the first real turn
            # doesn't eat the initial JIT/cache miss.
            await asyncio.get_running_loop().run_in_executor(
                self.cpu_pool, self._warm_model
            )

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
        t0 = time.time()
        segments, info = self._model.transcribe(
            audio_f32,
            language=self.cfg.language,
            beam_size=1,
            vad_filter=False,  # we already VAD'd upstream
            condition_on_previous_text=False,
            no_speech_threshold=0.95,   # very permissive — only drop if >95% confident it's silence
            without_timestamps=True,    # we don't use word-level timestamps; skipping saves ~20-30%
        )
        # Force iteration — faster-whisper is a generator
        segment_list = list(segments)
        inference_s = time.time() - t0
        log.debug(
            "[transcribe] inference: %.2fs for %.2fs audio (%.1fx realtime)",
            inference_s,
            duration,
            duration / inference_s if inference_s > 0 else 0.0,
        )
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

        if is_hallucination(combined):
            log.debug("[transcribe] -> hallucination filtered: %r", combined[:80])
            return None

        start = self._stream_clock
        end = start + duration
        self._stream_clock = end
        log.debug("[transcribe] -> emitted: %r (captured_at=%.3f)", combined, chunk.captured_at)
        return TranscribedSegment(
            text=combined,
            start=start,
            end=end,
            captured_at=chunk.captured_at,
        )
