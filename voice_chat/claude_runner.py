"""Wrapper for `claude -p --resume` subprocess calls.

This is the ONLY module that knows about subprocess details. Everything
else talks to `ClaudeRunner.send(text)` and gets back a `ClaudeResponse`.
"""
from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from typing import Optional

log = logging.getLogger(__name__)


class ClaudeError(RuntimeError):
    """claude subprocess failed (non-zero exit, parse error, usage limit)."""


class ClaudeTimeout(ClaudeError):
    """claude subprocess exceeded timeout."""


@dataclass
class ClaudeResponse:
    text: str                              # the "result" field
    session_id: str                        # possibly changed if fork
    cost_usd: Optional[float] = None


class ClaudeRunner:
    """One-shot `claude -p --resume` wrapper.

    Not thread-safe. Only one send() should be in flight at a time.
    """

    def __init__(
        self,
        session_id: str,
        model: str,
        system_prompt: str,
        timeout_seconds: int = 120,
        claude_bin: str = "claude",
        cwd: str | None = None,
    ) -> None:
        self.session_id = session_id
        self.model = model
        self.system_prompt = system_prompt
        self.timeout_seconds = timeout_seconds
        self.claude_bin = claude_bin
        self.cwd = cwd  # if set, spawn `claude` from this directory

    async def send(self, user_text: str) -> ClaudeResponse:
        """Send one user turn to Claude and return the parsed response.

        Raises:
            ClaudeError on non-zero exit, missing/malformed output.
            ClaudeTimeout on subprocess timeout.
        """
        args = [
            self.claude_bin,
            "-p",
            user_text,
            "--resume",
            self.session_id,
            "--output-format",
            "json",
            "--model",
            self.model,
            "--append-system-prompt",
            self.system_prompt,
        ]
        log.debug("spawning claude (cwd=%s): %s ...", self.cwd, args[:4])

        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=self.cwd,
        )

        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=self.timeout_seconds
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise ClaudeTimeout(
                f"claude subprocess exceeded {self.timeout_seconds}s timeout"
            )

        if proc.returncode != 0:
            stderr_text = stderr.decode("utf-8", errors="replace").strip()
            stdout_text = stdout.decode("utf-8", errors="replace").strip()
            msg = stderr_text or stdout_text or f"exit code {proc.returncode}"
            # Detect rate-limit / usage-limit errors for friendlier messaging
            low = msg.lower()
            if "usage limit" in low or "rate limit" in low:
                raise ClaudeError(
                    f"Claude usage limit reached. Wait a bit and try again. "
                    f"Original message: {msg}"
                )
            raise ClaudeError(f"claude subprocess failed: {msg}")

        stdout_text = stdout.decode("utf-8", errors="replace")
        try:
            payload = json.loads(stdout_text)
        except json.JSONDecodeError as e:
            raise ClaudeError(
                f"could not parse claude JSON output: {e}\n{stdout_text[:200]}"
            )

        result_text = payload.get("result", "")
        session_id = payload.get("session_id", self.session_id)
        cost = payload.get("total_cost_usd")

        return ClaudeResponse(
            text=result_text,
            session_id=session_id,
            cost_usd=cost,
        )
