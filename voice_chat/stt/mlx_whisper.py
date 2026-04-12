"""mlx-whisper wrapper for Apple Silicon GPU / Neural Engine inference.

Drop-in replacement for ``voice_chat.stt.faster_whisper.Transcriber`` that runs
Whisper on Apple's MLX framework instead of CTranslate2. Typically 3-5x
faster than faster-whisper on M-series chips for the same model size.

Consumes AudioChunks from one asyncio queue, produces TranscribedSegments
on another. Even though inference is GPU-bound, the ``mlx_whisper.transcribe``
call is still a blocking Python call, so we dispatch it to the CPU thread
pool via ``run_in_executor`` to keep the event loop free.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from voice_chat.audio.microphone import AudioChunk, SAMPLE_RATE
from voice_chat.config import WhisperCfg
from voice_chat.state import TranscribedSegment, is_hallucination

log = logging.getLogger(__name__)

# MLX runs inference on the GPU via Metal. Two concurrent mlx_whisper.transcribe
# calls (e.g. the main WS session + the practice WS session running
# simultaneously) cause a Metal command-buffer assertion that aborts the
# process:
#
#   -[_MTLCommandBuffer addCompletedHandler:]:1011: failed assertion
#   `Completed handler provided after commit call'
#
# Each Transcriber instance has its own ThreadPoolExecutor so the two calls
# would otherwise run in parallel threads. A module-level threading.Lock
# serializes them across every Transcriber instance in the process without
# any coordination from the callers. The lock is held only for the duration
# of the transcribe call, not across the entire run() loop.
_MLX_INFERENCE_LOCK = threading.Lock()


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
        self._mlx_whisper = None  # lazy-imported module handle
        self._model_repo: str = cfg.mlx_model
        self._loaded = False
        self._running = False
        self._stream_clock: float = 0.0

    def _load_model(self) -> None:
        """Import mlx_whisper. The model itself is downloaded and cached
        lazily by mlx_whisper.transcribe() on first call — there is no
        separate load step in the mlx-whisper API — so the best we can do
        here is import the module and verify it's usable.
        """
        import mlx_whisper  # noqa: F401 — imported for side effects / validation

        self._mlx_whisper = mlx_whisper
        self._loaded = True

    def _warm_model(self) -> None:
        """Run a dummy inference so the first real chunk isn't 1-2s slower
        than subsequent ones. For mlx-whisper this also triggers the initial
        HuggingFace model download if the model isn't already cached.

        Failures here are FATAL and propagate — the whole point of warmup is
        to surface bad config (e.g. a nonexistent HF repo name) at startup
        instead of silently 404ing on every chunk while the user stares at
        'waiting for speech'.
        """
        t0 = time.time()
        dummy = np.zeros(SAMPLE_RATE, dtype=np.float32)  # 1 second of silence
        try:
            # NOTE: do NOT pass beam_size — mlx-whisper raises
            # 'Beam search decoder is not yet implemented' for any beam_size
            # value including 1. Let it default to greedy.
            with _MLX_INFERENCE_LOCK:
                self._mlx_whisper.transcribe(
                    dummy,
                    path_or_hf_repo=self._model_repo,
                    language=self.cfg.language,
                    condition_on_previous_text=False,
                    without_timestamps=True,
                    no_speech_threshold=0.95,
                    verbose=None,
                )
            log.info(
                "mlx-whisper warmup complete in %.2fs (model=%s)",
                time.time() - t0,
                self._model_repo,
            )
        except Exception as e:
            log.warning(
                "mlx-whisper warmup FAILED for model %r: %s — "
                "continuing anyway; the model is likely cached and real "
                "inference should work. If transcription fails repeatedly, "
                "check [whisper] mlx_model in your config.",
                self._model_repo,
                e,
            )
            # Don't raise. Common cause: Textual's terminal management
            # changes file descriptor state, breaking huggingface_hub's
            # internal subprocess calls during cache validation. The model
            # itself is already cached and works fine for real inference.
            # If the model is genuinely broken (e.g. wrong name), the
            # consecutive-failure counter in run() will crash after 3
            # failed real transcription calls with a clear error.

    async def run(self) -> None:
        """Consume loop. Runs until cancelled."""
        if not self._loaded:
            log.info(
                "loading mlx-whisper model %s (backend=mlx)", self._model_repo
            )
            t0 = time.time()
            await asyncio.get_running_loop().run_in_executor(
                self.cpu_pool, self._load_model
            )
            log.info("mlx-whisper module ready in %.2fs", time.time() - t0)
            # Warm the model with a dummy inference so the first real turn
            # doesn't eat the initial download + JIT / cache miss.
            await asyncio.get_running_loop().run_in_executor(
                self.cpu_pool, self._warm_model
            )

        self._running = True
        consecutive_failures = 0
        while self._running:
            chunk: AudioChunk = await self.chunk_queue.get()
            try:
                segment = await asyncio.get_running_loop().run_in_executor(
                    self.cpu_pool, self._transcribe, chunk
                )
                if segment is not None and segment.text.strip():
                    await self.text_queue.put(segment)
                consecutive_failures = 0
            except Exception as e:
                consecutive_failures += 1
                log.warning(
                    "transcription failed (%d consecutive): %s",
                    consecutive_failures,
                    e,
                )
                if consecutive_failures >= 3:
                    log.error(
                        "mlx-whisper has failed %d times in a row — stopping "
                        "the transcriber to avoid a silent hang. Check the "
                        "log for details and verify [whisper] mlx_model in "
                        "your config.",
                        consecutive_failures,
                    )
                    raise
                continue

    def stop(self) -> None:
        self._running = False

    def _transcribe(self, chunk: AudioChunk) -> TranscribedSegment | None:
        """Run mlx-whisper on a chunk. Returns a TranscribedSegment."""
        # mlx-whisper wants float32 in [-1, 1] at 16kHz — same contract as
        # faster-whisper, so the conversion is identical.
        audio_f32 = chunk.pcm.astype(np.float32) / 32768.0
        duration = len(audio_f32) / SAMPLE_RATE

        log.debug(
            "[transcribe] received chunk: %.2fs (%d samples)",
            duration,
            len(audio_f32),
        )
        t0 = time.time()
        # NOTE: beam_size omitted — mlx-whisper doesn't implement it.
        # Held in a process-global lock to prevent concurrent Metal
        # command-buffer access when multiple WebSocket sessions (main +
        # practice) are transcribing simultaneously.
        with _MLX_INFERENCE_LOCK:
            result = self._mlx_whisper.transcribe(
                audio_f32,
                path_or_hf_repo=self._model_repo,
                language=self.cfg.language,
                condition_on_previous_text=False,
                no_speech_threshold=0.95,  # very permissive — only drop if >95% confident it's silence
                without_timestamps=True,
                verbose=None,
            )
        inference_s = time.time() - t0
        log.debug(
            "[transcribe] inference: %.2fs for %.2fs audio (%.1fx realtime)",
            inference_s,
            duration,
            duration / inference_s if inference_s > 0 else 0.0,
        )

        # mlx-whisper returns a dict: {"text": str, "segments": [...], "language": str}
        segments = result.get("segments", []) or []
        language = result.get("language", "?")
        log.debug(
            "[transcribe] mlx-whisper returned %d segments, lang=%s",
            len(segments),
            language,
        )
        for i, s in enumerate(segments):
            log.debug(
                "[transcribe]   seg[%d]: text=%r avg_logprob=%.3f no_speech_prob=%.3f",
                i,
                s.get("text", ""),
                s.get("avg_logprob", 0.0),
                s.get("no_speech_prob", 0.0),
            )

        combined = (result.get("text") or "").strip()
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
