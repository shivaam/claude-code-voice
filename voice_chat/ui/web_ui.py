"""UIBackend that sends JSON events over WebSocket for browser rendering.

Each UI method (set_state, commit_user_turn, etc.) serializes to a JSON
message and sends it to the connected browser. The browser renders these
events into React components.

Implements voice_chat.interfaces.UIBackend via duck typing.
"""
from __future__ import annotations

import asyncio
import logging

from fastapi import WebSocket

from voice_chat.state import State

log = logging.getLogger(__name__)


class WebUI:
    """Sends UI events as JSON over WebSocket."""

    def __init__(self, ws: WebSocket) -> None:
        self.ws = ws

    def _send(self, msg: dict) -> None:
        """Send a JSON message. Fire-and-forget from sync context."""
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self.ws.send_json(msg))
        except RuntimeError:
            log.warning("[ui-web] no running loop, dropping message: %s", msg.get("type"))

    def start(self) -> None:
        self._send({"type": "state", "state": "IDLE"})

    def stop(self) -> None:
        pass

    def set_state(self, state: State) -> None:
        self._send({"type": "state", "state": state.name})

    def update_user_draft(self, text: str) -> None:
        self._send({"type": "draft", "text": text})

    def commit_user_turn(self, text: str) -> None:
        if text.strip():
            self._send({"type": "user_turn", "text": text})

    def commit_claude_turn(self, text: str) -> None:
        if text.strip():
            self._send({"type": "claude_turn", "text": text})

    def show_code_block(self, language: str, code: str) -> None:
        self._send({"type": "code_block", "language": language, "code": code})

    def show_error(self, message: str) -> None:
        self._send({"type": "error", "message": message})

    def clear_error(self) -> None:
        self._send({"type": "clear_error"})
