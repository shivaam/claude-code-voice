"""Rich-based terminal UI (the original v1 backend).

Uses ``rich.live.Live`` to paint a single panel at the bottom of the
terminal that updates in place. Simple and dependency-light, but has
no real scrollback — content that leaves the top of the live region
is not recoverable by the user's terminal scrollback.

Implements ``voice_chat.interfaces.UIBackend``.
"""
from __future__ import annotations

import logging
from collections import deque
from typing import Deque

from rich.console import Console, Group
from rich.live import Live
from rich.panel import Panel
from rich.syntax import Syntax
from rich.text import Text

from voice_chat.state import State

log = logging.getLogger(__name__)


_STATE_COLORS = {
    State.IDLE: "dim",
    State.LISTENING: "green",
    State.SENDING: "yellow",
    State.SPEAKING: "cyan",
    State.INTERRUPTED: "magenta",
}


class RichLiveUI:
    """Rich Live-based terminal UI. Implements ``UIBackend`` via duck typing."""

    def __init__(self, max_lines: int = 40) -> None:
        self.console = Console()
        self._live: Live | None = None
        self._state: State = State.IDLE
        self._lines: Deque = deque(maxlen=max_lines)
        self._current_user_draft: str = ""
        self._error_banner: str | None = None

    def start(self) -> None:
        self._live = Live(
            self._render(),
            console=self.console,
            refresh_per_second=8,
            transient=False,
        )
        self._live.start()

    def stop(self) -> None:
        if self._live:
            self._live.stop()
            self._live = None

    def set_state(self, state: State) -> None:
        self._state = state
        self._refresh()

    def update_user_draft(self, text: str) -> None:
        """Live-updating user transcript during LISTENING."""
        self._current_user_draft = text
        self._refresh()

    def commit_user_turn(self, text: str) -> None:
        """Finalize the current user turn into the scrollback."""
        if text.strip():
            self._lines.append(("user", Text(text, style="bold green")))
        self._current_user_draft = ""
        self._refresh()

    def commit_claude_turn(self, text: str) -> None:
        if text.strip():
            self._lines.append(("claude", Text(text, style="cyan")))
        self._refresh()

    def show_code_block(self, language: str, code: str) -> None:
        syntax = Syntax(
            code,
            language or "text",
            theme="monokai",
            line_numbers=False,
            word_wrap=False,
        )
        panel = Panel(syntax, border_style="dim", padding=(0, 1))
        self._lines.append(("code", panel))
        self._refresh()

    def show_error(self, message: str) -> None:
        self._error_banner = message
        self._refresh()

    def clear_error(self) -> None:
        self._error_banner = None
        self._refresh()

    def _refresh(self) -> None:
        if self._live is not None:
            self._live.update(self._render())

    def _render(self) -> Group:
        state_style = _STATE_COLORS.get(self._state, "white")
        state_line = Text(f"state: {self._state.name}", style=state_style)
        header = Panel(
            state_line,
            title="[bold]voice-chat[/bold]",
            border_style=state_style,
        )

        body_parts: list = []
        for kind, content in self._lines:
            if kind == "user":
                body_parts.append(Text("You: ", style="bold green") + content)
            elif kind == "claude":
                body_parts.append(Text("Claude: ", style="bold cyan") + content)
            elif kind == "code":
                body_parts.append(content)

        # Live drafts
        if self._current_user_draft:
            body_parts.append(
                Text("You: ", style="bold green dim")
                + Text(self._current_user_draft, style="green dim italic")
            )

        body = (
            Group(*body_parts)
            if body_parts
            else Text("(waiting for speech…)", style="dim")
        )

        parts: list = [header, body]
        if self._error_banner:
            parts.append(
                Panel(
                    Text(self._error_banner, style="bold red"),
                    title="[red]error[/red]",
                    border_style="red",
                )
            )

        return Group(*parts)
