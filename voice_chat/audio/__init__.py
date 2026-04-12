"""Audio source factory.

Selects which ``AudioSource`` to instantiate based on config.
"""
from __future__ import annotations

import asyncio
import logging

from voice_chat.config import VadCfg
from voice_chat.interfaces import AudioSource

log = logging.getLogger(__name__)


def create_audio_source(
    cfg: VadCfg,
    chunk_queue: asyncio.Queue,
    loop: asyncio.AbstractEventLoop,
) -> AudioSource:
    """Return the audio source selected by config.

    Currently only 'microphone' is supported. Future options:
        - 'wav-file': read from a pre-recorded WAV (for integration tests)
        - 'network': receive audio over a socket from a remote source
    """
    from voice_chat.audio.microphone import AudioCapture
    log.info("[audio] using microphone source")
    return AudioCapture(cfg=cfg, chunk_queue=chunk_queue, loop=loop)
