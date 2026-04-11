"""Session UUID resolution.

Resolves a CLI arg (search term or UUID) or a stored pointer into a
Claude Code session UUID that `claude --resume` can load.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional

log = logging.getLogger(__name__)


class SessionNotFound(Exception):
    """Raised when no matching session UUID can be resolved."""


@dataclass
class SessionInfo:
    uuid: str
    path: Path
    mtime: float
    preview: str
    project_dir: str  # e.g. "-Users-me-workspace-airflow"
    cwd: str = ""     # the working directory the session was created from


@dataclass
class ResolvedSession:
    """Everything needed to resume a session: UUID and the working directory
    that `claude --resume` must be invoked from (sessions are scoped to cwd)."""
    uuid: str
    cwd: str


class SessionManager:
    def __init__(
        self,
        pointer_path: Path,
        claude_projects_dir: Path | None = None,
    ) -> None:
        self.pointer_path = pointer_path
        if claude_projects_dir is None:
            claude_projects_dir = Path("~/.claude/projects").expanduser()
        self.claude_projects_dir = claude_projects_dir

    # -------- public API --------

    def resolve(self, arg: Optional[str]) -> str:
        """Legacy: return just the UUID. Prefer resolve_full() for new code."""
        return self.resolve_full(arg).uuid

    def resolve_full(self, arg: Optional[str]) -> ResolvedSession:
        """Given a CLI arg, return the session UUID AND the cwd to run
        `claude --resume` from.

        Claude Code scopes sessions by project, where project is derived from
        the cwd at session creation time. To resume a session, the `claude`
        subprocess must be run with that same cwd. We read the cwd from the
        first message in the JSONL file (Claude Code writes it there).

        Args:
            arg: None (use pointer file), a UUID-like string (direct lookup),
                 or a search term (match against first user messages).

        Raises:
            SessionNotFound: if no matching session exists.
        """
        if arg is None:
            uuid = self._resolve_from_pointer()
            return ResolvedSession(uuid=uuid, cwd=self._read_cwd_for_uuid(uuid))

        if self._looks_like_uuid(arg):
            uuid = self._find_uuid(arg)
            if uuid is None:
                raise SessionNotFound(
                    f"No session with UUID {arg!r} found under {self.claude_projects_dir}"
                )
            self._write_pointer(uuid)
            return ResolvedSession(uuid=uuid, cwd=self._read_cwd_for_uuid(uuid))

        # Treat as search term
        match = self._search_first_user_messages(arg)
        if match is None:
            raise SessionNotFound(
                f"No session matching search term {arg!r} found"
            )
        self._write_pointer(match.uuid)
        return ResolvedSession(
            uuid=match.uuid,
            cwd=self._read_cwd_for_uuid(match.uuid) or match.cwd or "",
        )

    def list_recent(self, limit: int = 10) -> list[SessionInfo]:
        """Return the N most-recently-modified sessions, newest first."""
        sessions = list(self._iter_sessions())
        sessions.sort(key=lambda s: s.mtime, reverse=True)
        return sessions[:limit]

    def last_assistant_message(self, uuid: str) -> str | None:
        """Return the text of the most recent assistant message in a session,
        or None if the session has no assistant messages yet.

        Used on startup to show the user what Claude said last, so resuming
        into a conversation you left hours ago has context.
        """
        for info in self._iter_sessions():
            if info.uuid != uuid:
                continue
            return self._read_last_assistant_message(info.path)
        return None

    def _read_last_assistant_message(self, jsonl: Path) -> str | None:
        """Scan the JSONL from the end for the last 'assistant' entry
        and extract its text content.

        Handles both string-content and content-blocks formats. Skips
        tool_use / tool_result blocks; returns only the narrative text.
        """
        try:
            lines = jsonl.read_text(encoding="utf-8").splitlines()
        except OSError as e:
            log.warning("couldn't read %s: %s", jsonl, e)
            return None
        for line in reversed(lines):
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if obj.get("type") != "assistant":
                continue
            msg = obj.get("message", {})
            content = msg.get("content")
            if isinstance(content, str):
                return content.strip() or None
            if isinstance(content, list):
                parts: list[str] = []
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "text":
                        txt = str(block.get("text", "")).strip()
                        if txt:
                            parts.append(txt)
                if parts:
                    return "\n".join(parts)
        return None

    # -------- internals --------

    def _looks_like_uuid(self, s: str) -> bool:
        """Heuristic: a UUID-like string has dashes and only alnum/dashes.

        We accept any length because test UUIDs and real UUIDs differ.
        Search terms typically contain spaces or other non-dash punctuation.
        """
        return "-" in s and all(c.isalnum() or c == "-" for c in s)

    def _iter_sessions(self) -> Iterator[SessionInfo]:
        if not self.claude_projects_dir.exists():
            return
        for project_dir in self.claude_projects_dir.iterdir():
            if not project_dir.is_dir():
                continue
            for jsonl in project_dir.glob("*.jsonl"):
                uuid = jsonl.stem
                mtime = jsonl.stat().st_mtime
                preview = self._read_first_user_message(jsonl)
                yield SessionInfo(
                    uuid=uuid,
                    path=jsonl,
                    mtime=mtime,
                    preview=preview or "",
                    project_dir=project_dir.name,
                )

    def _find_uuid(self, uuid: str) -> str | None:
        for s in self._iter_sessions():
            if s.uuid == uuid:
                return uuid
        return None

    def _search_first_user_messages(self, term: str) -> SessionInfo | None:
        term_lower = term.lower()
        matches = [
            s for s in self._iter_sessions()
            if term_lower in s.preview.lower()
        ]
        matches.sort(key=lambda s: s.mtime, reverse=True)
        return matches[0] if matches else None

    def _read_first_user_message(self, jsonl: Path) -> str:
        """Read the first line of type 'user' and extract its text content."""
        try:
            with open(jsonl, "r", encoding="utf-8") as f:
                for line in f:
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if obj.get("type") != "user":
                        continue
                    msg = obj.get("message", {})
                    content = msg.get("content")
                    if isinstance(content, str):
                        return content[:200]
                    if isinstance(content, list):
                        # Anthropic content-blocks format
                        for block in content:
                            if isinstance(block, dict) and block.get("type") == "text":
                                return str(block.get("text", ""))[:200]
                    return ""
        except OSError as e:
            log.warning("couldn't read %s: %s", jsonl, e)
        return ""

    def _read_cwd_for_uuid(self, uuid: str) -> str:
        """Find the JSONL for this uuid and extract its 'cwd' field.

        Claude Code writes 'cwd' on most message records. We scan from the top
        and return the first one we find. Falls back to decoding the project
        dir name if no cwd field exists in the file.
        """
        for info in self._iter_sessions():
            if info.uuid != uuid:
                continue
            cwd = self._read_cwd_from_jsonl(info.path)
            if cwd:
                return cwd
            # Fallback: decode the project dir name (best-effort)
            return self._decode_project_dir(info.project_dir)
        return ""

    def _read_cwd_from_jsonl(self, jsonl: Path) -> str:
        try:
            with open(jsonl, "r", encoding="utf-8") as f:
                for line in f:
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if "cwd" in obj and isinstance(obj["cwd"], str):
                        return obj["cwd"]
        except OSError as e:
            log.warning("couldn't read cwd from %s: %s", jsonl, e)
        return ""

    @staticmethod
    def _decode_project_dir(encoded: str) -> str:
        """Best-effort decode of a project dir name like
        '-Users-me-workspace-airflow' -> '/Users/me/workspace/airflow'.

        Ambiguous when directory names themselves contain dashes
        (e.g. 'airflow-fork' becomes indistinguishable from 'airflow/fork').
        Used only as fallback when the JSONL has no 'cwd' field.
        """
        if not encoded.startswith("-"):
            return ""
        return "/" + encoded[1:].replace("-", "/")

    def _resolve_from_pointer(self) -> str:
        if not self.pointer_path.exists():
            raise SessionNotFound(
                f"No session pointer at {self.pointer_path}. "
                "Pass a session UUID or search term as argument, or run with --list."
            )
        uuid = self.pointer_path.read_text().strip()
        if not uuid:
            raise SessionNotFound(f"Pointer file {self.pointer_path} is empty.")
        # Verify it still exists
        if self._find_uuid(uuid) is None:
            raise SessionNotFound(
                f"Pointer file references UUID {uuid!r} which no longer exists."
            )
        return uuid

    def _write_pointer(self, uuid: str) -> None:
        self.pointer_path.parent.mkdir(parents=True, exist_ok=True)
        self.pointer_path.write_text(uuid)
