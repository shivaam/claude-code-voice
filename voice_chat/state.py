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
    start: float  # seconds from stream start
    end: float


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
