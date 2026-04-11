"""voice-chat CLI entry point.

Parses args, resolves the session, starts the three cooperating asyncio tasks
(audio capture → transcriber → state machine), runs until Ctrl+C.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import logging.handlers
import signal
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from voice_chat import __version__
from voice_chat.audio_capture import AudioCapture
from voice_chat.claude_runner import (
    ClaudeContextTooLong,
    ClaudeError,
    ClaudeResponse,
    ClaudeRunner,
    ClaudeTimeout,
)
from voice_chat.config import Config, load_config
from voice_chat.keyword_watcher import KeywordHit, KeywordKind, KeywordWatcher
from voice_chat.response_parser import parse as parse_response
from voice_chat.session_manager import SessionManager, SessionNotFound
from voice_chat.state import (
    ConversationState,
    State,
    TranscribedSegment,
)
from voice_chat.transcriber import Transcriber
from voice_chat.tts_player import TtsPlayer
from voice_chat.ui import UI

log = logging.getLogger(__name__)


def _select_transcriber_cls(backend: str):
    """Return the Transcriber class to instantiate, based on config.

    ``backend="mlx"`` uses the Apple Silicon GPU / Neural Engine via
    mlx-whisper (optional dep: ``pip install 'voice-chat[mlx]'``). Any
    other value, or a failed mlx-whisper import, falls back to the
    default faster-whisper implementation so voice-chat still works.
    """
    if backend == "mlx":
        try:
            from voice_chat.transcriber_mlx import Transcriber as MlxTranscriber
            log.info("[transcribe] using mlx-whisper backend (Apple GPU)")
            return MlxTranscriber
        except ImportError as e:
            log.error(
                "[transcribe] backend=mlx requested but mlx-whisper not "
                "installed (%s); falling back to faster-whisper. Install "
                "with: pip install 'voice-chat[mlx]'",
                e,
            )
            return Transcriber
    log.info("[transcribe] using faster-whisper backend (CPU)")
    return Transcriber


def setup_logging(cfg: Config, verbose: bool) -> None:
    level = logging.DEBUG if verbose else getattr(
        logging, cfg.logging.level.upper(), logging.INFO
    )
    log_path = Path(cfg.logging.file).expanduser()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        log_path, maxBytes=5_000_000, backupCount=3
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(name)s %(levelname)s: %(message)s")
    )
    root = logging.getLogger()
    root.setLevel(level)
    # Clear any existing handlers so we don't double-log from repeated runs
    root.handlers = []
    root.addHandler(handler)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="voice-chat",
        description="Voice interface for Claude Code Socratic sessions.",
    )
    p.add_argument(
        "session_arg",
        nargs="?",
        help="Session UUID or search term (default: use pointer)",
    )
    p.add_argument(
        "--list", action="store_true", help="List 10 recent sessions and exit"
    )
    p.add_argument(
        "--verbose", "-v", action="store_true", help="Debug logging"
    )
    p.add_argument(
        "--version", action="version", version=f"voice-chat {__version__}"
    )
    return p.parse_args()


def read_system_prompt(path_str: str) -> str:
    path = Path(path_str)
    if not path.is_absolute():
        # Resolve relative to project root (voice_chat package parent)
        path = Path(__file__).resolve().parent.parent / path_str
    if path.exists():
        return path.read_text().strip()
    return (
        "You are in a voice conversation with a user who is learning Socratically. "
        "They speak their thoughts aloud and hear your responses through text-to-speech; "
        "they cannot see formatting. Help them think — don't lecture them."
    )


class ConversationLoop:
    """The state machine driver. Holds references to all peripherals."""

    def __init__(
        self,
        ui: UI,
        keyword_watcher: KeywordWatcher,
        claude_runner: ClaudeRunner,
        tts_player: TtsPlayer,
        text_queue: asyncio.Queue,
        cpu_pool: ThreadPoolExecutor,
        audio_capture: "AudioCapture | None" = None,
    ) -> None:
        self.ui = ui
        self.kw = keyword_watcher
        self.claude = claude_runner
        self.tts = tts_player
        self.text_queue = text_queue
        self.cpu_pool = cpu_pool
        self.audio_capture = audio_capture
        self.conv = ConversationState(session_id=claude_runner.session_id)
        # Wall-clock time at which the last TTS playback ended. Segments
        # whose audio was captured before this are echoes of Claude's own
        # voice leaking through the mic; we drop them regardless of what
        # state the machine is in when they arrive.
        self.tts_ended_at: float = 0.0

    async def run(self) -> None:
        """Main consume loop: pull transcribed segments, check keywords,
        drive the state machine."""
        self.ui.set_state(State.IDLE)
        log.debug("[loop] ConversationLoop started, state=IDLE")
        while True:
            seg: TranscribedSegment = await self.text_queue.get()
            log.debug(
                "[loop] received segment: %r (state=%s, captured_at=%.3f)",
                seg.text,
                self.conv.state.name,
                seg.captured_at,
            )
            async with self.conv.lock:
                state = self.conv.state

                # PRIMARY ECHO GUARD: if the audio for this segment was captured
                # before the last TTS playback ended, it's an echo of Claude's
                # voice picked up by the mic. Drop it regardless of state —
                # this is independent of transcription latency so it works
                # even when MLX takes 2+ seconds to process a long chunk.
                if seg.captured_at and seg.captured_at < self.tts_ended_at:
                    log.debug(
                        "[loop] dropped echo segment (captured %.2fs before tts_ended): %r",
                        self.tts_ended_at - seg.captured_at,
                        seg.text[:80],
                    )
                    continue

                # During SPEAKING or SENDING, we're receiving echoes of Claude's
                # own TTS (captured by the mic). We drop everything EXCEPT an
                # interrupt-keyword match, which fires barge-in.
                if state in (State.SPEAKING, State.SENDING):
                    if self.kw.check_interrupt_anywhere(seg):
                        log.debug("[loop] interrupt detected during %s", state.name)
                        await self._barge_in()
                    else:
                        log.debug("[loop] dropped segment during %s (echo)", state.name)
                    continue

                # IDLE or LISTENING: normal path
                if state == State.IDLE:
                    self.conv.state = State.LISTENING
                    self.ui.set_state(State.LISTENING)
                    log.debug("[loop] state transition IDLE -> LISTENING")

                self.conv.transcript_buffer.append(seg)
                buf_text = " ".join(s.text for s in self.conv.transcript_buffer)
                log.debug(
                    "[loop] buffer now (%d segs): %r",
                    len(self.conv.transcript_buffer),
                    buf_text,
                )
                self._render_user_draft()

                hit = self.kw.check(self.conv.transcript_buffer)
                if hit is None:
                    continue

                if hit.kind == KeywordKind.INTERRUPT:
                    # INTERRUPT keyword in LISTENING state is a no-op (nothing
                    # to interrupt). Strip it and keep listening.
                    log.debug("[loop] INTERRUPT in LISTENING (no-op)")
                    self.conv.transcript_buffer = self.kw.strip_phrase(
                        self.conv.transcript_buffer, hit
                    )
                    self._render_user_draft()
                elif hit.kind == KeywordKind.COMMIT:
                    log.debug("[loop] handling COMMIT")
                    await self._handle_commit(hit)

    async def _barge_in(self) -> None:
        """Cancel in-flight TTS task, reset to LISTENING for the user's new turn."""
        if self.conv.tts_task and not self.conv.tts_task.done():
            log.debug("[loop] cancelling tts_task")
            self.conv.tts_task.cancel()
        # Mark TTS as ended now so any still-in-flight echo segments get
        # dropped by the captured_at guard in the main loop.
        import time as _time
        self.tts_ended_at = _time.time()
        # Don't wait for it to finish — fire-and-forget. Its finally block
        # handles state cleanup.
        self.conv.state = State.LISTENING
        self.ui.set_state(State.LISTENING)
        self.conv.transcript_buffer = []
        # Drain any queued segments so the new turn starts clean
        while not self.text_queue.empty():
            try:
                self.text_queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        self._render_user_draft()

    def _render_user_draft(self) -> None:
        joined = " ".join(s.text for s in self.conv.transcript_buffer).strip()
        self.ui.update_user_draft(joined)

    async def _handle_commit(self, hit: KeywordHit) -> None:
        # Strip trigger words from buffer
        cleaned = self.kw.strip_phrase(self.conv.transcript_buffer, hit)
        user_text = " ".join(s.text for s in cleaned).strip()
        log.debug(
            "[loop] committing turn: %r (stripped %d trigger words)",
            user_text,
            hit.matched_words,
        )
        self.conv.transcript_buffer = []
        self.ui.commit_user_turn(user_text)

        if not user_text:
            log.debug("[loop] user_text empty after strip, back to IDLE")
            self.conv.state = State.IDLE
            self.ui.set_state(State.IDLE)
            return

        self.conv.state = State.SENDING
        self.ui.set_state(State.SENDING)
        log.debug("[loop] state transition LISTENING -> SENDING, calling claude...")

        # Fire the claude+TTS pipeline as a background task. The main loop
        # continues consuming segments so barge-in works. State transitions
        # and error handling live inside _run_claude_and_tts.
        task = asyncio.create_task(self._run_claude_and_tts(user_text))
        self.conv.tts_task = task
        # DO NOT await. Return to main loop immediately.

    async def _run_claude_and_tts(self, user_text: str) -> None:
        """Background task: send to claude, parse response, play TTS.

        Handles cancellation (barge-in), errors, and state cleanup. Must
        leave state in IDLE when it exits normally.
        """
        try:
            try:
                response: ClaudeResponse = await self.claude.send(user_text)
                log.debug("[loop] claude returned: %d chars", len(response.text))
            except ClaudeTimeout as e:
                log.error("claude timeout: %s", e)
                self.ui.show_error("Claude timed out. Try again.")
                return
            except ClaudeContextTooLong as e:
                log.error("claude context too long: %s", e)
                # Surface the full multi-line recovery instructions — this
                # is a "session is done, you need to take action" message.
                self.ui.show_error(str(e))
                return
            except ClaudeError as e:
                log.error("claude error: %s", e)
                self.ui.show_error(str(e)[:300])
                return

            # Update session ID in case it changed (fork)
            if response.session_id != self.conv.session_id:
                self.conv.session_id = response.session_id
                self.claude.session_id = response.session_id

            parsed = parse_response(response.text)

            # Show code blocks on screen first
            for cb in parsed.code_blocks:
                self.ui.show_code_block(cb.language, cb.code)

            self.ui.commit_claude_turn(parsed.narration)

            # Only transition to SPEAKING if we haven't already been barged out.
            # _barge_in may have set state to LISTENING while we were awaiting.
            if self.conv.state != State.SENDING:
                log.debug("[loop] skipping TTS; state changed during SEND: %s",
                          self.conv.state.name)
                return

            self.conv.state = State.SPEAKING
            self.ui.set_state(State.SPEAKING)
            log.debug("[loop] state transition SENDING -> SPEAKING")

            await self.tts.speak(parsed.narration)
            log.debug("[loop] TTS finished normally")

            # Mark the wall-clock time at which TTS playback ended. The main
            # loop will drop any arriving segment whose audio was captured
            # before this — those are echoes of Claude's own voice that the
            # mic picked up during TTS, being transcribed and delivered late.
            # This works regardless of transcription latency (unlike a
            # grace-period sleep).
            import time as _time
            self.tts_ended_at = _time.time()
            log.debug("[loop] tts_ended_at = %.3f", self.tts_ended_at)
        except asyncio.CancelledError:
            log.info("[loop] task cancelled (barge-in)")
            raise
        finally:
            # Only reset to IDLE if _barge_in didn't already move us to LISTENING.
            if self.conv.state in (State.SENDING, State.SPEAKING):
                self.conv.state = State.IDLE
                self.ui.set_state(State.IDLE)
                self.ui.clear_error()
                log.debug("[loop] task cleanup: state -> IDLE")
            # Clear the task handle only if it's still us
            if self.conv.tts_task is asyncio.current_task():
                self.conv.tts_task = None


async def async_main() -> int:
    args = parse_args()
    cfg = load_config()
    setup_logging(cfg, args.verbose)

    session_mgr = SessionManager(
        pointer_path=Path(cfg.session.pointer_file).expanduser(),
    )

    if args.list:
        sessions = session_mgr.list_recent(limit=10)
        if not sessions:
            print("No Claude Code sessions found under ~/.claude/projects/")
            return 1
        print("Most recent sessions:")
        for i, s in enumerate(sessions, 1):
            preview = s.preview[:60].replace("\n", " ")
            print(f"  {i:2d}. {s.uuid}  {preview}")
        return 0

    try:
        resolved = session_mgr.resolve_full(args.session_arg)
    except SessionNotFound as e:
        print(f"error: {e}", file=sys.stderr)
        print("\nTry: voice-chat --list", file=sys.stderr)
        return 1

    session_id = resolved.uuid
    session_cwd = resolved.cwd or None
    if session_cwd:
        print(
            f"(session's original cwd: {session_cwd})",
            file=sys.stderr,
        )

    system_prompt = read_system_prompt(cfg.claude.append_system_prompt_file)

    # Build runtime pieces
    audio_q: asyncio.Queue = asyncio.Queue()
    text_q: asyncio.Queue = asyncio.Queue()
    cpu_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="voice-chat-cpu")
    loop = asyncio.get_running_loop()

    ui = UI()
    keyword_watcher = KeywordWatcher(
        commit=cfg.triggers.commit,
        interrupt=cfg.triggers.interrupt,
        max_edits=cfg.triggers.fuzzy_max_edits,
    )
    claude_runner = ClaudeRunner(
        session_id=session_id,
        model=cfg.claude.model,
        system_prompt=system_prompt,
        timeout_seconds=cfg.claude.timeout_seconds,
        cwd=session_cwd,
        append_prompt_mode=cfg.claude.append_system_prompt_mode,
    )
    tts_player = TtsPlayer(cfg=cfg.tts, cpu_pool=cpu_pool)
    TranscriberImpl = _select_transcriber_cls(cfg.whisper.backend)
    transcriber = TranscriberImpl(
        cfg=cfg.whisper,
        chunk_queue=audio_q,
        text_queue=text_q,
        cpu_pool=cpu_pool,
    )
    audio_capture = AudioCapture(cfg=cfg.vad, chunk_queue=audio_q, loop=loop)

    loop_driver = ConversationLoop(
        ui=ui,
        keyword_watcher=keyword_watcher,
        claude_runner=claude_runner,
        tts_player=tts_player,
        text_queue=text_q,
        cpu_pool=cpu_pool,
        audio_capture=audio_capture,
    )

    ui.start()
    print(f"voice-chat ready. Resuming session {session_id[:8]}…", file=sys.stderr)

    # Show Claude's last message so the user has context for what was said
    # last (useful when resuming a conversation from hours/days ago).
    last_msg = session_mgr.last_assistant_message(session_id)
    if last_msg:
        parsed_last = parse_response(last_msg)
        for cb in parsed_last.code_blocks:
            ui.show_code_block(cb.language, cb.code)
        # Trim very long previous turns to ~500 chars for the header view
        display = parsed_last.narration
        if len(display) > 500:
            display = display[:500].rstrip() + " …"
        ui.commit_claude_turn(display)

    audio_capture.start()
    trans_task = asyncio.create_task(transcriber.run())
    driver_task = asyncio.create_task(loop_driver.run())

    stop_event = asyncio.Event()

    def on_signal():
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, on_signal)
        except NotImplementedError:
            # Windows / some containers
            pass

    try:
        await stop_event.wait()
    finally:
        driver_task.cancel()
        trans_task.cancel()
        audio_capture.stop()
        ui.stop()
        for t in (driver_task, trans_task):
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass
        cpu_pool.shutdown(wait=False, cancel_futures=True)

    return 0


def main() -> int:
    try:
        return asyncio.run(async_main())
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
