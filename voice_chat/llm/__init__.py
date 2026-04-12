"""LLM backend factory.

Selects which concrete ``LLMBackend`` to instantiate based on config.
Currently ships one backend (Claude Code subprocess). The protocol is
designed so that an Anthropic API key backend (or any other LLM provider)
can be added as a new file under ``voice_chat/llm/`` without touching
``main.py`` or any other module.
"""
from __future__ import annotations

import logging

from voice_chat.config import ClaudeCfg
from voice_chat.interfaces import LLMBackend

log = logging.getLogger(__name__)


def create_llm(
    cfg: ClaudeCfg,
    session_id: str,
    system_prompt: str,
    cwd: str | None = None,
) -> LLMBackend:
    """Return the LLM backend selected by config.

    Currently supports:
        "claude-code" (default) — subprocess wrapper around the
                                   ``claude -p --resume`` CLI. Uses
                                   the user's Claude Pro/Max subscription
                                   auth. No API key required.

    Future backends (not yet implemented, but the protocol supports them):
        "anthropic-api" — direct API via the anthropic Python SDK.
                          Requires ``ANTHROPIC_API_KEY`` in env. Would
                          manage its own session storage.
    """
    backend = getattr(cfg, "backend", "claude-code")

    if backend == "claude-code":
        from voice_chat.llm.claude_code import ClaudeRunner
        log.info("[llm] using claude-code subprocess backend")
        return ClaudeRunner(
            session_id=session_id,
            model=cfg.model,
            system_prompt=system_prompt,
            timeout_seconds=cfg.timeout_seconds,
            cwd=cwd,
            append_prompt_mode=cfg.append_system_prompt_mode,
        )

    # Unknown backend — warn and fall back
    log.warning("[llm] unknown backend %r; falling back to claude-code", backend)
    from voice_chat.llm.claude_code import ClaudeRunner
    return ClaudeRunner(
        session_id=session_id,
        model=cfg.model,
        system_prompt=system_prompt,
        timeout_seconds=cfg.timeout_seconds,
        cwd=cwd,
        append_prompt_mode=cfg.append_system_prompt_mode,
    )


# Re-export common exception types for convenience so callers can catch
# them without knowing which backend is in use. New backends should raise
# these same exception classes (or subclasses) for consistency.
from voice_chat.llm.claude_code import (  # noqa: E402
    ClaudeContextTooLong,
    ClaudeError,
    ClaudeResponse,
    ClaudeRunner,
    ClaudeTimeout,
)

__all__ = [
    "create_llm",
    "ClaudeError",
    "ClaudeTimeout",
    "ClaudeContextTooLong",
    "ClaudeResponse",
    "ClaudeRunner",
]
