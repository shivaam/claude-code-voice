"""Protocol definitions for voice-chat's swappable backends.

Each major component (STT, TTS, LLM, UI, AudioSource) has a Protocol here.
Concrete backends live under their respective subfolder (e.g. stt/, tts/)
and implement the matching protocol via duck typing. The factories in each
subfolder's ``__init__.py`` instantiate the right backend based on config.

Adding a new backend:
    1. Create a new file in the appropriate subfolder
    2. Implement the matching protocol (no nominal subclassing required)
    3. Register it in the subfolder's factory
    4. Expose it via a config option

The protocols here are intentionally minimal — they document the contract
between main.py and the concrete implementations, nothing more. Backend-
specific details (configuration, lifecycle, tuning) stay inside each
implementation.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Protocol, runtime_checkable

from voice_chat.state import State


# ---------- STT ---------------------------------------------------------


@runtime_checkable
class STTBackend(Protocol):
    """Speech-to-text backend.

    Runs a long-lived consumer loop that reads AudioChunks from an input
    queue and pushes TranscribedSegments to an output queue. Inference
    implementation (CPU vs GPU, model size, streaming) is the backend's
    choice; the interface is purely queue in / queue out.
    """

    async def run(self) -> None:
        """Main consumer loop. Returns when stop() is called or on cancel."""
        ...

    def stop(self) -> None:
        """Signal the consumer loop to exit on the next iteration."""
        ...


# ---------- TTS ---------------------------------------------------------


@runtime_checkable
class TTSBackend(Protocol):
    """Text-to-speech backend.

    Must be cancel-safe: asyncio.CancelledError during ``speak()`` should
    stop audio playback cleanly and drop any unplayed synthesis output.
    This is what makes barge-in work.
    """

    async def speak(self, text: str) -> None:
        """Synthesize and play `text` through the default audio output.

        Raises asyncio.CancelledError cleanly on interruption.
        """
        ...


# ---------- LLM ---------------------------------------------------------


@dataclass
class LLMResponse:
    """Shared response shape across all LLM backends."""
    text: str
    session_id: str
    cost_usd: Optional[float] = None


class LLMBackend(Protocol):
    """Large language model backend.

    Manages a session (series of turns) and exposes a single ``send()``
    method that accepts a user turn and returns the model's response.
    Session persistence, auth, model selection, and system prompt handling
    are all the backend's responsibility.

    NOTE: not @runtime_checkable because the protocol has a data attribute
    (``session_id``) which Python's runtime Protocol check doesn't support.
    Duck typing works at call time regardless.
    """

    session_id: str

    async def send(self, user_text: str) -> LLMResponse:
        """Send one user turn and return the response.

        Raises on failure. Specific exception classes (ClaudeError,
        ClaudeTimeout, ClaudeContextTooLong) are defined by each backend
        but main.py catches the common ones (timeout, context-too-long,
        generic error) as documented in the error-handling table of the
        spec.
        """
        ...


# ---------- UI ----------------------------------------------------------


@runtime_checkable
class UIBackend(Protocol):
    """Conversation UI backend.

    Receives lifecycle signals from the ConversationLoop (state changes,
    new turns, code blocks, errors) and renders them however it chooses.
    Must support concurrent updates (the loop may call multiple methods
    in quick succession).
    """

    def start(self) -> None:
        """Initialize the UI and take control of the terminal (if any)."""
        ...

    def stop(self) -> None:
        """Restore the terminal and release any display resources."""
        ...

    def set_state(self, state: State) -> None:
        """Update the visible state indicator."""
        ...

    def update_user_draft(self, text: str) -> None:
        """Show a live-updating user transcript while they're still speaking.

        Called repeatedly during LISTENING as new segments arrive.
        """
        ...

    def commit_user_turn(self, text: str) -> None:
        """Finalize the user's current turn — called when the commit
        keyword is detected. The draft should be replaced by this
        committed text in the display."""
        ...

    def commit_claude_turn(self, text: str) -> None:
        """Display Claude's response narration (code blocks excluded)."""
        ...

    def show_code_block(self, language: str, code: str) -> None:
        """Render a code block extracted from Claude's response."""
        ...

    def show_error(self, message: str) -> None:
        """Surface an error to the user. Should be visible and persistent
        until clear_error() or the next state change."""
        ...

    def clear_error(self) -> None:
        """Remove any active error banner."""
        ...


# ---------- Audio source ------------------------------------------------


@runtime_checkable
class AudioSource(Protocol):
    """Audio capture backend.

    Produces AudioChunks on an internal loop (thread, async task, etc.)
    and feeds them to a shared queue. Can be muted/unmuted at runtime
    for tests that want to gate capture. The queue itself is passed in
    at construction, not returned from a method.
    """

    def start(self) -> None:
        """Begin producing audio chunks. May spawn threads."""
        ...

    def stop(self) -> None:
        """Stop producing audio and release any hardware resources."""
        ...

    def mute(self) -> None:
        """Temporarily discard all incoming audio without stopping capture."""
        ...

    def unmute(self) -> None:
        """Resume producing chunks after a mute()."""
        ...
