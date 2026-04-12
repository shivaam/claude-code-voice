"""Textual-based full-screen TUI for voice-chat.

Replaces the v1 rich.Live UI with a proper terminal application that
supports scrollable conversation history, keyboard shortcuts, and
better error display. Implements ``voice_chat.interfaces.UIBackend``.

Layout:
    ┌── voice-chat ─────── state: LISTENING ──┐
    │                                          │
    │  [scrollable RichLog — PgUp/PgDn/mouse] │
    │  You: first turn text                    │
    │  Claude: response text                   │
    │  ┌ python ──────────┐                    │
    │  │ def foo(): ...   │                    │
    │  └──────────────────┘                    │
    │  You: live draft (dim italic)            │
    │                                          │
    ├──────────────────────────────────────────┤
    │ Ctrl+C Quit   PgUp/PgDn Scroll          │
    └──────────────────────────────────────────┘

The app runs on its own event loop via ``run_async()``. The caller
(main.py) must integrate by either:
  - Running TextualUI.run_app() as the main task and scheduling worker
    tasks inside it, OR
  - Running the app in a background thread (not recommended, Textual
    prefers to own the loop)

Current approach: the app is created but **not started** via ``start()``.
Instead, it exposes a ``run_app(workers_coro)`` async method that starts
the app AND the worker coroutine (audio, transcriber, conversation loop)
as concurrent tasks inside the app's own event loop. This way Textual
owns the loop and workers run cleanly inside it.

For the v1 compatibility contract: ``start()`` / ``stop()`` are
implemented as simple lifecycle hooks. If the caller uses ``run_app()``,
``start()`` / ``stop()`` happen automatically.
"""
from __future__ import annotations

import asyncio
import logging

from rich.panel import Panel
from rich.syntax import Syntax
from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.widgets import Footer, Header, RichLog, Static

from voice_chat.state import State

log = logging.getLogger(__name__)


_STATE_STYLES = {
    State.IDLE: ("dim", "voice-chat — IDLE"),
    State.LISTENING: ("green", "voice-chat — LISTENING 🎙"),
    State.SENDING: ("yellow", "voice-chat — SENDING ⏳"),
    State.SPEAKING: ("cyan", "voice-chat — SPEAKING 🔊"),
    State.INTERRUPTED: ("magenta", "voice-chat — INTERRUPTED"),
}


class VoiceChatApp(App):
    """Full-screen Textual TUI for voice-chat sessions."""

    CSS = """
    Screen {
        background: $surface;
    }

    #conversation {
        height: 1fr;
        border: solid $primary;
        padding: 0 1;
        scrollbar-size: 1 1;
    }

    #draft {
        height: auto;
        max-height: 4;
        padding: 0 1;
        color: green 30%;
    }

    #error-banner {
        display: none;
        height: auto;
        max-height: 6;
        background: $error;
        color: $text;
        padding: 0 1;
        border: solid red;
    }

    #error-banner.visible {
        display: block;
    }
    """

    BINDINGS = [
        Binding("ctrl+c", "quit", "Quit", priority=True),
        Binding("pageup", "scroll_up", "Scroll Up", show=False),
        Binding("pagedown", "scroll_down", "Scroll Down", show=False),
    ]

    def __init__(self, workers_factory=None) -> None:
        super().__init__()
        self._state = State.IDLE
        self._current_user_draft = ""
        self._draft_line_count = 0
        # Callable that returns an awaitable — launched as a Textual worker
        # from on_mount. Set by TextualUI.run_app() before run_async().
        self._workers_factory = workers_factory

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        yield RichLog(
            highlight=True,
            markup=True,
            wrap=True,
            max_lines=2000,
            id="conversation",
        )
        # Live draft — a Static widget that updates in place (no accumulation).
        # Separate from RichLog because RichLog.lines.pop() doesn't trigger
        # proper re-renders, causing the "a, a b, a b c" repetition bug.
        yield Static("", id="draft")
        # Error banner — hidden by default, shown via add_class("visible")
        yield RichLog(
            highlight=False,
            markup=True,
            wrap=True,
            max_lines=20,
            id="error-banner",
        )
        yield Footer()

    def on_mount(self) -> None:
        self.title = "voice-chat — IDLE"
        self._conversation = self.query_one("#conversation", RichLog)
        self._draft = self.query_one("#draft", Static)
        self._error_log = self.query_one("#error-banner", RichLog)
        # Launch the voice workers (audio, transcriber, conversation loop)
        # as a Textual worker so they share the event loop with the app.
        if self._workers_factory is not None:
            log.debug("[ui] launching voice workers from on_mount")
            self.run_worker(
                self._workers_factory(),
                exclusive=True,
                name="voice-workers",
            )

    # ---- Thread-safe dispatch ----

    def _safe_call(self, method, *args) -> None:
        """Call *method* from any thread — works from the app thread (async
        workers sharing the event loop) and from external threads (PortAudio
        callback, CPU thread pool via run_in_executor).

        ``call_from_thread`` raises RuntimeError if called from the app's
        own thread. In that case we fall back to a direct call since we're
        already on the right thread.
        """
        try:
            self.call_from_thread(method, *args)
        except RuntimeError:
            method(*args)

    # ---- UIBackend protocol implementation ----

    def set_state(self, state: State) -> None:
        self._state = state
        # Don't set self.title here — App.title is a Textual reactive
        # property. Setting it from the worker thread triggers a reactive
        # update on the wrong thread → RuntimeError. _refresh_title sets
        # it from the correct thread via _safe_call.
        self._safe_call(self._refresh_title)

    def _refresh_title(self) -> None:
        _, title = _STATE_STYLES.get(self._state, ("white", f"voice-chat — {self._state.name}"))
        self.title = title

    def update_user_draft(self, text: str) -> None:
        """Show live-updating user transcript in dim italic.

        Uses a separate Static widget (not RichLog) so it replaces in place
        on every update instead of appending a new line each time.
        """
        self._current_user_draft = text
        self._safe_call(self._render_draft)

    def _render_draft(self) -> None:
        if self._current_user_draft:
            draft = Text("You: ", style="bold green dim") + Text(
                self._current_user_draft, style="green dim italic"
            )
            self._draft.update(draft)
        else:
            self._draft.update("")
        self._conversation.scroll_end(animate=False)

    def commit_user_turn(self, text: str) -> None:
        if not text.strip():
            return
        self._current_user_draft = ""
        self._safe_call(self._write_user_turn, text)

    def _write_user_turn(self, text: str) -> None:
        # Clear the draft widget — the committed text goes into RichLog
        self._draft.update("")
        turn = Text("You: ", style="bold green") + Text(text, style="green")
        self._conversation.write(turn)
        self._conversation.write(Text(""))  # spacer
        self._conversation.scroll_end(animate=False)

    def commit_claude_turn(self, text: str) -> None:
        if not text.strip():
            return
        self._safe_call(self._write_claude_turn, text)

    def _write_claude_turn(self, text: str) -> None:
        turn = Text("Claude: ", style="bold cyan") + Text(text, style="cyan")
        self._conversation.write(turn)
        self._conversation.write(Text(""))  # spacer
        self._conversation.scroll_end(animate=False)

    def show_code_block(self, language: str, code: str) -> None:
        self._safe_call(self._write_code_block, language, code)

    def _write_code_block(self, language: str, code: str) -> None:
        syntax = Syntax(
            code.strip(),
            language or "text",
            theme="monokai",
            line_numbers=True,
            word_wrap=False,
        )
        panel = Panel(
            syntax,
            border_style="dim",
            title=f"[dim]{language or 'code'}[/dim]",
            padding=(0, 1),
        )
        self._conversation.write(panel)
        self._conversation.scroll_end(animate=False)

    def show_error(self, message: str) -> None:
        self._safe_call(self._write_error, message)

    def _write_error(self, message: str) -> None:
        self._error_log.clear()
        self._error_log.write(
            Text(f"ERROR: {message}", style="bold red")
        )
        self._error_log.add_class("visible")

    def clear_error(self) -> None:
        self._safe_call(self._clear_error_inner)

    def _clear_error_inner(self) -> None:
        self._error_log.remove_class("visible")
        self._error_log.clear()

    # ---- Lifecycle ----

    def start(self) -> None:
        """No-op for compatibility. If using run_app(), lifecycle is automatic."""
        pass

    def stop(self) -> None:
        """Request app shutdown."""
        try:
            self.exit()
        except Exception:
            pass


class TextualUI:
    """Wrapper that integrates VoiceChatApp with the voice-chat lifecycle.

    Implements the ``UIBackend`` protocol. Internally creates a ``VoiceChatApp``
    and delegates all UI calls to it.

    The key integration point is ``run_app(workers_coro)`` — starts the Textual
    app and the worker coroutine (audio, transcriber, conversation loop) as
    concurrent tasks. Textual owns the event loop.
    """

    def __init__(self) -> None:
        self._app = VoiceChatApp()

    # ---- UIBackend protocol ----

    def start(self) -> None:
        pass  # App started via run_app()

    def stop(self) -> None:
        self._app.stop()

    def set_state(self, state: State) -> None:
        self._app.set_state(state)

    def update_user_draft(self, text: str) -> None:
        self._app.update_user_draft(text)

    def commit_user_turn(self, text: str) -> None:
        self._app.commit_user_turn(text)

    def commit_claude_turn(self, text: str) -> None:
        self._app.commit_claude_turn(text)

    def show_code_block(self, language: str, code: str) -> None:
        self._app.show_code_block(language, code)

    def show_error(self, message: str) -> None:
        self._app.show_error(message)

    def clear_error(self) -> None:
        self._app.clear_error()

    # ---- Integration ----

    async def run_app(self, workers_coro) -> None:
        """Start the Textual app with workers running inside its event loop.

        ``workers_coro`` is an async callable that receives the app as its
        first argument. It will be launched as a Textual worker so it shares
        the event loop. When the app exits (Ctrl+C or .exit()), the worker
        is cancelled.

        Usage from main.py:
            async def start_workers(app):
                audio.start()
                trans_task = asyncio.create_task(transcriber.run())
                driver_task = asyncio.create_task(loop_driver.run())
                stop = asyncio.Event()
                await stop.wait()  # runs until app exits

            await textual_ui.run_app(start_workers)
        """
        # Set the factory that on_mount() will call to start workers.
        # We don't monkey-patch on_mount — Textual resolves event handlers
        # from the class, not the instance, so monkey-patching is silently
        # ignored.
        self._app._workers_factory = lambda: workers_coro(self._app)
        await self._app.run_async()
