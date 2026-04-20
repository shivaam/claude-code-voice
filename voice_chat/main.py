"""ccvoice CLI entry point.

Parses args, resolves the session. Default mode launches the browser UI
(FastAPI + WebSocket + React SPA); ``--tui`` falls back to the original
terminal interface (Textual/Rich) which runs the three cooperating asyncio
tasks (audio capture → transcriber → state machine) in-process.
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
from voice_chat.audio import create_audio_source
from voice_chat.config import Config, load_config
from voice_chat.keyword_watcher import KeywordHit, KeywordKind, KeywordWatcher
from voice_chat.llm import (
    ClaudeContextTooLong,
    ClaudeError,
    ClaudeResponse,
    ClaudeRunner,
    ClaudeTimeout,
    create_llm,
)
from voice_chat.response_parser import parse as parse_response
from voice_chat.session_manager import SessionManager, SessionNotFound
from voice_chat.state import (
    ConversationState,
    State,
    TranscribedSegment,
)
from voice_chat.stt import create_stt
from voice_chat.tts import create_tts
from voice_chat.ui import create_ui

log = logging.getLogger(__name__)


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
        prog="ccvoice",
        description="Browser + terminal voice interface for Claude Code.",
    )
    p.add_argument(
        "session_arg",
        nargs="?",
        help="Session UUID or search term (default: launch the picker in the browser)",
    )
    p.add_argument(
        "--list", action="store_true", help="List 10 recent sessions and exit"
    )
    p.add_argument(
        "--tui", action="store_true",
        help="Use the terminal UI instead of the browser (advanced)",
    )
    p.add_argument(
        "--no-open", action="store_true",
        help="Don't auto-open the browser when starting the web server",
    )
    p.add_argument(
        "--verbose", "-v", action="store_true", help="Debug logging"
    )
    p.add_argument(
        "--version", action="version", version=f"ccvoice {__version__}"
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
        ui,  # UIBackend — duck-typed
        keyword_watcher: KeywordWatcher,
        claude_runner,  # LLMBackend — duck-typed
        tts_player,  # TTSBackend — duck-typed
        text_queue: asyncio.Queue,
        cpu_pool: ThreadPoolExecutor,
        audio_capture=None,  # AudioSource — duck-typed
        commit_mode: str = "trigger",       # "trigger" | "silence" | "both"
        silence_seconds: float = 15.0,
    ) -> None:
        self.ui = ui
        self.kw = keyword_watcher
        self.claude = claude_runner
        self.tts = tts_player
        self.text_queue = text_queue
        self.cpu_pool = cpu_pool
        self.audio_capture = audio_capture
        self.commit_mode = commit_mode
        self.silence_seconds = max(1.0, float(silence_seconds))
        self.conv = ConversationState(session_id=claude_runner.session_id)
        # Wall-clock time at which the last TTS playback ended. Segments
        # whose audio was captured before this are echoes of Claude's own
        # voice leaking through the mic; we drop them regardless of what
        # state the machine is in when they arrive.
        self.tts_ended_at: float = 0.0

    async def run(self) -> None:
        """Main consume loop: pull transcribed segments, check keywords,
        drive the state machine.

        Commit behavior depends on ``self.commit_mode``:
          - "trigger" — wait indefinitely; only keyword match commits.
          - "silence" — after any segment lands, wait up to ``silence_seconds``
             for the next one; on timeout, auto-commit whatever's buffered.
          - "both"    — either fires first.

        Interrupts (barge-in) always require the interrupt keyword regardless
        of mode — we never want silence to accidentally barge in on Claude.
        """
        self.ui.set_state(State.IDLE)
        log.debug("[loop] ConversationLoop started, state=IDLE, commit_mode=%s", self.commit_mode)
        while True:
            use_silence = (
                self.commit_mode in ("silence", "both")
                and self.conv.state == State.LISTENING
                and len(self.conv.transcript_buffer) > 0
            )
            if use_silence:
                try:
                    seg: TranscribedSegment = await asyncio.wait_for(
                        self.text_queue.get(), timeout=self.silence_seconds
                    )
                except asyncio.TimeoutError:
                    async with self.conv.lock:
                        # Re-check state/buffer under the lock — a TTS callback or
                        # barge-in might have drained the buffer in the meantime.
                        if (
                            self.conv.state == State.LISTENING
                            and self.conv.transcript_buffer
                        ):
                            log.debug(
                                "[loop] silence timeout (%.1fs) — auto-committing turn",
                                self.silence_seconds,
                            )
                            await self._handle_silence_commit()
                    continue
            else:
                seg = await self.text_queue.get()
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
                    # In "silence"-only mode, the commit word is not active —
                    # the user expects only the silence timer to fire. Strip
                    # any accidental phrase from the buffer and keep listening.
                    if self.commit_mode == "silence":
                        log.debug("[loop] COMMIT keyword ignored in silence mode")
                        self.conv.transcript_buffer = self.kw.strip_phrase(
                            self.conv.transcript_buffer, hit
                        )
                        self._render_user_draft()
                    else:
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

    async def _handle_silence_commit(self) -> None:
        """Commit the buffer as-is — no trigger word to strip."""
        user_text = " ".join(s.text for s in self.conv.transcript_buffer).strip()
        log.debug("[loop] silence-commit: %r", user_text)
        self.conv.transcript_buffer = []
        self.ui.commit_user_turn(user_text)

        if not user_text:
            self.conv.state = State.IDLE
            self.ui.set_state(State.IDLE)
            return

        self.conv.state = State.SENDING
        self.ui.set_state(State.SENDING)
        task = asyncio.create_task(self._run_claude_and_tts(user_text))
        self.conv.tts_task = task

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
        print("\nTry: ccvoice --list", file=sys.stderr)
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
    cpu_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ccvoice-cpu")
    loop = asyncio.get_running_loop()

    # All backends are instantiated via factories based on config. Each
    # factory knows how to read the relevant config section, handle
    # fallbacks for missing optional dependencies, and return a duck-typed
    # backend that conforms to the matching Protocol in interfaces.py.
    ui = create_ui(cfg.ui)
    keyword_watcher = KeywordWatcher(
        commit=cfg.triggers.commit,
        interrupt=cfg.triggers.interrupt,
        max_edits=cfg.triggers.fuzzy_max_edits,
    )
    claude_runner = create_llm(
        cfg.claude,
        session_id=session_id,
        system_prompt=system_prompt,
        cwd=session_cwd,
    )
    tts_player = create_tts(cfg.tts, cpu_pool=cpu_pool)
    transcriber = create_stt(
        cfg.whisper,
        chunk_queue=audio_q,
        text_queue=text_q,
        cpu_pool=cpu_pool,
    )
    audio_capture = create_audio_source(
        cfg.vad, chunk_queue=audio_q, loop=loop
    )

    loop_driver = ConversationLoop(
        ui=ui,
        keyword_watcher=keyword_watcher,
        claude_runner=claude_runner,
        tts_player=tts_player,
        text_queue=text_q,
        cpu_pool=cpu_pool,
        audio_capture=audio_capture,
        commit_mode=cfg.triggers.mode,
        silence_seconds=cfg.triggers.silence_seconds,
    )

    # PRE-WARM the STT model BEFORE Textual takes over the terminal.
    # Textual's raw/alternate-screen mode changes file descriptor state,
    # which breaks huggingface_hub's internal subprocess calls (used for
    # cache validation on every mlx_whisper.transcribe() call). Once the
    # model is loaded into memory here, the worker's run() sees _loaded=True
    # and skips the load/warm step entirely — no more FD issues.
    if hasattr(transcriber, '_load_model') and hasattr(transcriber, '_warm_model'):
        print("loading STT model (one moment)...", file=sys.stderr)
        await loop.run_in_executor(cpu_pool, transcriber._load_model)
        try:
            await loop.run_in_executor(cpu_pool, transcriber._warm_model)
        except Exception as e:
            log.warning("pre-warmup failed (%s); will retry inside worker", e)

    # Show Claude's last message so the user has context for what was said
    # last (useful when resuming a conversation from hours/days ago).
    last_msg = session_mgr.last_assistant_message(session_id)

    async def _show_last_message():
        if last_msg:
            parsed_last = parse_response(last_msg)
            for cb in parsed_last.code_blocks:
                ui.show_code_block(cb.language, cb.code)
            # Show full text — Textual's RichLog handles long content with
            # scrollback. Prefix so it's clearly from the previous session.
            ui.commit_claude_turn("─── previous turn ───\n" + parsed_last.narration)

    async def _run_voice_workers():
        """Start audio → transcriber → conversation loop. Runs until cancelled."""
        # Prevent huggingface_hub from spawning subprocesses for cache
        # validation while Textual owns the terminal (FD breakage).
        # The model is already loaded in memory from the pre-warmup above.
        import os
        os.environ["HF_HUB_OFFLINE"] = "1"

        await _show_last_message()
        audio_capture.start()
        trans_task = asyncio.create_task(transcriber.run())
        driver_task = asyncio.create_task(loop_driver.run())
        try:
            await asyncio.Event().wait()  # run forever until cancelled
        except asyncio.CancelledError:
            pass
        finally:
            driver_task.cancel()
            trans_task.cancel()
            audio_capture.stop()
            for t in (driver_task, trans_task):
                try:
                    await t
                except (asyncio.CancelledError, Exception):
                    pass
            cpu_pool.shutdown(wait=False, cancel_futures=True)

    # Route based on UI backend type. Textual owns the event loop and
    # manages its own Ctrl+C handling; rich-live uses a plain stop_event.
    from voice_chat.ui.textual_ui import TextualUI
    if isinstance(ui, TextualUI):
        print(
            f"ccvoice ready. Resuming session {session_id[:8]}…",
            file=sys.stderr,
        )
        await ui.run_app(lambda app: _run_voice_workers())
    else:
        ui.start()
        print(
            f"ccvoice ready. Resuming session {session_id[:8]}…",
            file=sys.stderr,
        )
        stop_event = asyncio.Event()

        def on_signal():
            stop_event.set()

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, on_signal)
            except NotImplementedError:
                pass

        worker_task = asyncio.create_task(_run_voice_workers())
        try:
            await stop_event.wait()
        finally:
            worker_task.cancel()
            try:
                await worker_task
            except (asyncio.CancelledError, Exception):
                pass
            ui.stop()

    return 0


def main() -> int:
    # Browser is the default UI. ``--tui`` opts into the terminal interface.
    # The web path short-circuits before asyncio.run() because uvicorn.run()
    # starts its own event loop; nesting them raises "asyncio.run() cannot be
    # called from a running event loop".
    args = parse_args()

    # --list short-circuits in both modes — it's a stdout dump, no UI needed.
    if args.list and not args.tui:
        cfg = load_config()
        setup_logging(cfg, args.verbose)
        sm = SessionManager(pointer_path=Path(cfg.session.pointer_file).expanduser())
        sessions = sm.list_recent(limit=10)
        if not sessions:
            print("No Claude Code sessions found under ~/.claude/projects/")
            return 1
        print("Most recent sessions:")
        for i, s in enumerate(sessions, 1):
            preview = s.preview[:60].replace("\n", " ")
            print(f"  {i:2d}. {s.uuid}  {preview}")
        return 0

    if not args.tui:
        from voice_chat.web.server import start_server
        cfg = load_config()
        setup_logging(cfg, args.verbose)
        port = cfg.web.port
        host = cfg.web.host
        print(
            f"ccvoice web server at http://{host}:{port}",
            file=sys.stderr,
        )
        # CLI flag wins over config; otherwise fall back to config preference.
        should_open = (not args.no_open) and cfg.web.open_browser
        if should_open:
            import webbrowser
            webbrowser.open(f"http://{host}:{port}")
        try:
            start_server(host=host, port=port)
        except KeyboardInterrupt:
            return 130
        return 0

    try:
        return asyncio.run(async_main())
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
