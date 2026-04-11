"""State enums and shared conversation state dataclass.

This module defines the vocabulary of the state machine. No logic lives
here — only types other modules depend on.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Optional


class State(Enum):
    """Finite state machine states for the conversation loop."""
    IDLE = auto()         # mic open, no user speech yet
    LISTENING = auto()    # user speaking, buffer growing
    SENDING = auto()      # `claude -p` subprocess in flight
    SPEAKING = auto()     # TTS playing Claude's response
    INTERRUPTED = auto()  # transient: TTS canceled, falling into LISTENING


class Event(Enum):
    """Events that drive state machine transitions."""
    SPEECH_STARTED = auto()
    SPEECH_SEGMENT = auto()
    TRIGGER_DETECTED = auto()
    INTERRUPT_DETECTED = auto()
    CLAUDE_RESPONSE = auto()
    CLAUDE_ERROR = auto()
    TTS_FINISHED = auto()
    TTS_ERROR = auto()


@dataclass
class TranscribedSegment:
    """One chunk of transcribed speech emitted by the STT engine."""
    text: str
    start: float  # seconds from stream start (cumulative audio seconds)
    end: float
    # Wall-clock time at which the audio was captured (propagated from the
    # AudioChunk). The state machine uses this to drop echo segments whose
    # audio was captured before TTS finished, regardless of transcription
    # latency.
    captured_at: float = 0.0


def is_hallucination(text: str, min_words: int = 6, min_variety: float = 0.3) -> bool:
    """Heuristic: classify a Whisper output as hallucination.

    Whisper's well-known failure mode on quiet/ambiguous audio is to emit
    a long string of the same filler word (``you you you ...``, ``. . .``,
    ``Thank you. Thank you.``). We detect this as "many words with very
    low unique-word ratio".

    Args:
        text: the transcribed text
        min_words: only apply the check if there are at least this many words
            (short utterances are never classified as hallucination because
            they may be legitimate single-word interjections)
        min_variety: minimum acceptable ratio of unique words to total words;
            below this we flag as hallucination

    Returns:
        True if text looks like a hallucination.
    """
    # Normalize: lowercase, keep only alphanumerics and spaces
    import re as _re
    cleaned = _re.sub(r"[^a-z0-9\s]", " ", text.lower())
    words = cleaned.split()
    if len(words) < min_words:
        return False
    unique = len(set(words))
    variety = unique / len(words)
    return variety < min_variety


@dataclass
class ConversationState:
    """Shared mutable state for the conversation loop.

    Guarded by an asyncio.Lock held in the state machine. All mutations
    from outside the state machine must acquire the lock first.
    """
    session_id: str
    state: State = State.IDLE
    transcript_buffer: list[TranscribedSegment] = field(default_factory=list)
    tts_task: Optional[asyncio.Task] = None
    claude_task: Optional[asyncio.Task] = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
