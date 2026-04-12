"""STT (speech-to-text) backend factory.

Selects which concrete ``STTBackend`` to instantiate based on config.
"""
from __future__ import annotations

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor

from voice_chat.config import WhisperCfg
from voice_chat.interfaces import STTBackend

log = logging.getLogger(__name__)


def create_stt(
    cfg: WhisperCfg,
    chunk_queue: asyncio.Queue,
    text_queue: asyncio.Queue,
    cpu_pool: ThreadPoolExecutor,
) -> STTBackend:
    """Return the STT backend selected by config.

    Supported backends:
        "mlx"            — mlx-whisper on Apple Silicon GPU/ANE
                           (~4-6x realtime on M-series chips).
                           Requires optional 'mlx' extras installed.
        "faster-whisper" — faster-whisper on CPU (default)

    If "mlx" is requested but mlx-whisper isn't installed, we log an
    error and fall back to faster-whisper so voice-chat still works.
    """
    if cfg.backend == "mlx":
        try:
            from voice_chat.stt.mlx_whisper import Transcriber as MlxBackend
            log.info("[stt] using mlx-whisper backend (Apple GPU)")
            return MlxBackend(
                cfg=cfg,
                chunk_queue=chunk_queue,
                text_queue=text_queue,
                cpu_pool=cpu_pool,
            )
        except ImportError as e:
            log.error(
                "[stt] backend=mlx requested but mlx-whisper not installed "
                "(%s); falling back to faster-whisper. Install with: "
                "uv pip install '.[mlx]'",
                e,
            )
            # fall through

    from voice_chat.stt.faster_whisper import Transcriber as FasterWhisperBackend
    log.info("[stt] using faster-whisper backend (CPU)")
    return FasterWhisperBackend(
        cfg=cfg,
        chunk_queue=chunk_queue,
        text_queue=text_queue,
        cpu_pool=cpu_pool,
    )
