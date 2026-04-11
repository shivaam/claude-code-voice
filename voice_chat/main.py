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

    async def run(self) -> None:
        """Main consume loop: pull transcribed segments, check keywords,
        drive the state machine."""
        self.ui.set_state(State.IDLE)
        log.debug("[loop] ConversationLoop started, state=IDLE")
        while True:
            seg: TranscribedSegment = await self.text_queue.get()
            log.debug("[loop] received segment: %r (state=%s)", seg.text, self.conv.state.name)
            async with self.conv.lock:
                # Any arriving segment means user is speaking
                if self.conv.state == State.IDLE:
                    self.conv.state = State.LISTENING
                    self.ui.set_state(State.LISTENING)
                    log.debug("[loop] state transition IDLE -> LISTENING")

                self.conv.transcript_buffer.append(seg)
                buf_text = " ".join(s.text for s in self.conv.transcript_buffer)
                log.debug("[loop] buffer now (%d segs): %r", len(self.conv.transcript_buffer), buf_text)
                self._render_user_draft()

                hit = self.kw.check(self.conv.transcript_buffer)
                if hit is None:
                    continue

                if hit.kind == KeywordKind.INTERRUPT:
                    log.debug("[loop] handling INTERRUPT")
                    await self._handle_interrupt(hit)
                elif hit.kind == KeywordKind.COMMIT:
                    log.debug("[loop] handling COMMIT")
                    await self._handle_commit(hit)

    def _render_user_draft(self) -> None:
        joined = " ".join(s.text for s in self.conv.transcript_buffer).strip()
        self.ui.update_user_draft(joined)

    async def _handle_commit(self, hit: KeywordHit) -> None:
        # Strip trigger words from buffer
        cleaned = self.kw.strip_phrase(self.conv.transcript_buffer, hit)
        user_text = " ".join(s.text for s in cleaned).strip()
        log.debug("[loop] committing turn: %r (stripped %d trigger words)", user_text, hit.matched_words)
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

        try:
            response: ClaudeResponse = await self.claude.send(user_text)
            log.debug("[loop] claude returned: %d chars", len(response.text))
        except ClaudeTimeout as e:
            log.error("claude timeout: %s", e)
            self.ui.show_error("Claude timed out. Try again.")
            self.conv.state = State.IDLE
            self.ui.set_state(State.IDLE)
            return
        except ClaudeError as e:
            log.error("claude error: %s", e)
            self.ui.show_error(str(e)[:300])
            self.conv.state = State.IDLE
            self.ui.set_state(State.IDLE)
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

        self.conv.state = State.SPEAKING
        self.ui.set_state(State.SPEAKING)

        # Mute mic during TTS playback so Claude's voice isn't picked up and
        # re-transcribed as user input (audio feedback loop).
        if self.audio_capture is not None:
            self.audio_capture.mute()

        tts_task = asyncio.create_task(self.tts.speak(parsed.narration))
        self.conv.tts_task = tts_task

        try:
            await tts_task
        except asyncio.CancelledError:
            log.info("tts cancelled (barge-in)")
        finally:
            if self.audio_capture is not None:
                self.audio_capture.unmute()
            # Drain any stray segments that snuck in before the mute took effect
            while not self.text_queue.empty():
                try:
                    self.text_queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
            self.conv.tts_task = None
            self.conv.state = State.IDLE
            self.ui.set_state(State.IDLE)
            self.ui.clear_error()

    async def _handle_interrupt(self, hit: KeywordHit) -> None:
        # Strip the interrupt phrase from the buffer and cancel TTS
        cleaned = self.kw.strip_phrase(self.conv.transcript_buffer, hit)
        self.conv.transcript_buffer = cleaned  # keep speech said before "tiger stop"
        if self.conv.tts_task and not self.conv.tts_task.done():
            self.conv.tts_task.cancel()
        self.conv.state = State.LISTENING
        self.ui.set_state(State.LISTENING)
        self._render_user_draft()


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
        session_id = session_mgr.resolve(args.session_arg)
    except SessionNotFound as e:
        print(f"error: {e}", file=sys.stderr)
        print("\nTry: voice-chat --list", file=sys.stderr)
        return 1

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
    )
    tts_player = TtsPlayer(cfg=cfg.tts, cpu_pool=cpu_pool)
    transcriber = Transcriber(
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
