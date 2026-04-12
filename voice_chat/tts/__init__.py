"""TTS backend factory.

Selects which concrete ``TTSBackend`` to instantiate based on config.
Currently ships one backend (Kokoro, with macOS ``say`` fallback).
Additional backends (ElevenLabs, Piper, Azure, etc.) can be added as
new files and registered here.
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor

from voice_chat.config import TtsCfg
from voice_chat.interfaces import TTSBackend

log = logging.getLogger(__name__)


def create_tts(cfg: TtsCfg, cpu_pool: ThreadPoolExecutor) -> TTSBackend:
    """Return the TTS backend selected by config.

    Current supported engines (via ``cfg.engine``):
        "kokoro" — kokoro-onnx. Falls back to macOS ``say`` if the
                   Kokoro model isn't found on disk.
        "say"    — always use macOS ``say`` (skip Kokoro loading)

    Unknown engines fall back to kokoro (which itself falls back to say).
    """
    from voice_chat.tts.kokoro import TtsPlayer
    log.info("[tts] using %s backend", cfg.engine)
    return TtsPlayer(cfg=cfg, cpu_pool=cpu_pool)
