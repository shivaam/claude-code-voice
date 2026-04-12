"""Microphone capture with silero-VAD-based speech segmentation.

Continuously reads 16kHz mono audio from the default input device,
runs silero-VAD on 30ms frames, and emits speech segments to an
asyncio queue whenever a run of voiced frames is followed by
`min_silence_ms` of silence.

The PortAudio callback runs in its own thread; we use
`loop.call_soon_threadsafe` to hand frames to asyncio.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass

import numpy as np
import sounddevice as sd

from voice_chat.config import VadCfg

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
FRAME_SAMPLES = 512  # silero-vad's required frame size at 16kHz (~32ms)


@dataclass
class AudioChunk:
    """A speech segment ready to be transcribed."""
    pcm: np.ndarray  # int16 mono PCM at SAMPLE_RATE
    # Wall-clock time at which the chunk was captured (end of speech +
    # trailing silence). Used by the state machine to distinguish "this
    # audio was captured while Claude's TTS was playing" from "this audio
    # was captured after". Transcription latency doesn't matter.
    captured_at: float = 0.0


class AudioCapture:
    """Captures mic audio and emits speech chunks to a queue."""

    def __init__(
        self,
        cfg: VadCfg,
        chunk_queue: asyncio.Queue,
        loop: asyncio.AbstractEventLoop,
    ) -> None:
        self.cfg = cfg
        self.chunk_queue = chunk_queue
        self.loop = loop
        self._vad = None  # lazy-loaded
        self._stream: sd.InputStream | None = None
        self._voiced_frames: list[np.ndarray] = []
        self._silence_frames: int = 0
        self._in_speech: bool = False
        self._muted: bool = False  # when True, callback discards all audio

        # Silence frame count needed to end a segment
        frame_ms = (FRAME_SAMPLES / SAMPLE_RATE) * 1000
        self._silence_threshold_frames = max(1, int(cfg.min_silence_ms / frame_ms))
        self._min_speech_frames = max(1, int(cfg.min_speech_ms / frame_ms))

    def _load_vad(self):
        """Load silero-vad lazily (downloads model on first run)."""
        from silero_vad import load_silero_vad
        self._vad = load_silero_vad()

    def start(self) -> None:
        if self._vad is None:
            log.debug("loading silero-vad model")
            self._load_vad()

        self._stream = sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="int16",
            blocksize=FRAME_SAMPLES,
            callback=self._callback,
        )
        self._stream.start()
        log.debug(
            "audio capture started (%d Hz, %d-sample frames)",
            SAMPLE_RATE,
            FRAME_SAMPLES,
        )

    def stop(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception as e:
                log.debug("error stopping input stream: %s", e)
            self._stream = None

    def mute(self) -> None:
        """Temporarily discard all incoming audio (used during TTS playback
        to prevent Claude's own voice from being captured and re-transcribed)."""
        self._muted = True
        # Drop any in-flight speech state so unmute starts clean
        self._voiced_frames = []
        self._silence_frames = 0
        self._in_speech = False
        log.debug("[audio] muted")

    def unmute(self) -> None:
        self._muted = False
        log.debug("[audio] unmuted")

    def _callback(self, indata, frames, time_info, status):
        if status:
            log.debug("sounddevice status: %s", status)
        if self._muted:
            return
        # indata is int16 shape (frames, 1)
        frame = indata[:, 0].copy()
        # Run VAD; since this is the PortAudio thread, keep it fast.
        is_voiced = self._is_voiced(frame)

        if is_voiced:
            self._voiced_frames.append(frame)
            self._silence_frames = 0
            self._in_speech = True
        else:
            if self._in_speech:
                # Include trailing silence for context
                self._voiced_frames.append(frame)
                self._silence_frames += 1
                if self._silence_frames >= self._silence_threshold_frames:
                    # End of a speech segment
                    n_frames = len(self._voiced_frames)
                    if n_frames >= self._min_speech_frames:
                        pcm = np.concatenate(self._voiced_frames)
                        duration_s = len(pcm) / SAMPLE_RATE
                        log.debug(
                            "[audio] emitting speech chunk: %d frames, %.2fs",
                            n_frames,
                            duration_s,
                        )
                        chunk = AudioChunk(pcm=pcm, captured_at=time.time())
                        # Hand off to asyncio queue from this thread
                        try:
                            self.loop.call_soon_threadsafe(
                                self.chunk_queue.put_nowait, chunk
                            )
                        except RuntimeError as e:
                            log.warning("[audio] dropped chunk: %s", e)
                    else:
                        log.debug(
                            "[audio] speech too short (%d frames < %d min), discarding",
                            n_frames,
                            self._min_speech_frames,
                        )
                    self._voiced_frames = []
                    self._silence_frames = 0
                    self._in_speech = False

    def _is_voiced(self, frame: np.ndarray) -> bool:
        """Run silero-vad on one frame. Returns True if voiced."""
        import torch

        # silero expects float32 in [-1, 1]
        f = frame.astype(np.float32) / 32768.0
        tensor = torch.from_numpy(f)
        with torch.no_grad():
            score = self._vad(tensor, SAMPLE_RATE).item()
        # silero score is 0-1; threshold at 0.5
        return score >= 0.5
