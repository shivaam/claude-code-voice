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
    # Claude Code writes these as JSONL events inside the session file:
    #   {"type": "custom-title", "customTitle": "..."}   — user-set, preferred
    #   {"type": "ai-title",     "aiTitle":     "..."}   — AI-generated fallback
    custom_title: str = ""
    ai_title: str = ""
    # Count of non-empty user messages. Lets the UI hide "empty" sessions
    # (created by CLI tools that never actually sent a message).
    user_message_count: int = 0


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
                preview, custom_title, ai_title, user_count = self._scan_session_metadata(jsonl)
                yield SessionInfo(
                    uuid=uuid,
                    path=jsonl,
                    mtime=mtime,
                    preview=preview or "",
                    project_dir=project_dir.name,
                    custom_title=custom_title,
                    ai_title=ai_title,
                    user_message_count=user_count,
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
        preview, _, _, _ = self._scan_session_metadata(jsonl)
        return preview

    def _scan_session_metadata(self, jsonl: Path) -> tuple[str, str, str, int]:
        """Single-pass scan of a session JSONL.

        Returns (preview, custom_title, ai_title, user_message_count). Claude
        Code interleaves several event types:

          - {"type": "user",         "message": {"content": ...}}  — counted; first is preview
          - {"type": "custom-title", "customTitle": "..."}         — user-set title (preferred)
          - {"type": "ai-title",     "aiTitle":     "..."}         — AI-generated title

        We can't early-exit because we need the full user-message count to
        distinguish "empty" sessions from real ones, but the read is cheap
        even on long sessions (JSONL lines are small).

        A "user message" here means a type:"user" line whose content is
        non-empty, non-tool-result text. Claude Code writes bookkeeping
        entries (tool results, system pings) as type:"user" too, so we
        require actual text content before counting.
        """
        preview = ""
        custom_title = ""
        ai_title = ""
        user_count = 0
        try:
            with open(jsonl, "r", encoding="utf-8") as f:
                for line in f:
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    t = obj.get("type")
                    if t == "custom-title" and not custom_title:
                        custom_title = str(obj.get("customTitle") or "").strip()
                    elif t == "ai-title" and not ai_title:
                        ai_title = str(obj.get("aiTitle") or "").strip()
                    elif t == "user":
                        msg = obj.get("message", {})
                        content = msg.get("content")
                        text = ""
                        if isinstance(content, str):
                            text = content
                        elif isinstance(content, list):
                            for block in content:
                                if isinstance(block, dict) and block.get("type") == "text":
                                    text = str(block.get("text", ""))
                                    break
                        text = text.strip()
                        if text:
                            user_count += 1
                            if not preview:
                                preview = text[:400]
        except OSError as e:
            log.warning("couldn't read %s: %s", jsonl, e)
        return preview, custom_title, ai_title, user_count

    def _read_cwd_for_uuid(self, uuid: str) -> str:
        """Find the JSONL for this uuid and return the cwd to spawn
        `claude --resume` from.

        IMPORTANT: prefer the **project directory** (filesystem location of
        the JSONL file) over the 'cwd' field written inside the JSONL. The
        two can disagree in fork scenarios — Claude Code indexes sessions
        by the project dir (cwd at fork-time), but the messages inside a
        forked session may still carry the parent's cwd field. `claude
        --resume` resolves sessions by project dir, so that's what we must
        match.

        Strategy:
          1. Locate the JSONL via _iter_sessions
          2. Try to decode the project dir name to a real filesystem path
             (handles dashes in directory names via filesystem probing)
          3. If decoding fails (directory no longer exists), fall back to
             the cwd field written inside the JSONL
        """
        for info in self._iter_sessions():
            if info.uuid != uuid:
                continue

            # Primary: decode the project dir name. Most reliable because
            # it's what `claude --resume` uses for session resolution.
            decoded = self._decode_project_dir(info.project_dir)
            if decoded:
                log.debug(
                    "[session] resolved cwd from project_dir: %r -> %r",
                    info.project_dir,
                    decoded,
                )
                return decoded

            # Fallback: read cwd from the JSONL messages
            cwd_in_jsonl = self._read_cwd_from_jsonl(info.path)
            if cwd_in_jsonl:
                log.warning(
                    "[session] project dir %r not on filesystem; falling "
                    "back to cwd from JSONL: %r",
                    info.project_dir,
                    cwd_in_jsonl,
                )
                return cwd_in_jsonl

            log.error(
                "[session] could not determine cwd for session %s "
                "(project_dir=%r)",
                uuid,
                info.project_dir,
            )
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
        """Decode a Claude Code project dir name back to a filesystem path.

        Claude Code encodes the cwd by replacing ``/`` with ``-``, producing
        e.g. ``-Users-me-workspace-airflow-task-sdk``. Decoding is ambiguous
        when directory names themselves contain dashes, so we probe the
        filesystem: try every possible splitting of the dash-separated
        parts into segments and return the first one that is a real
        directory. Prefer MORE splits (simpler paths) over fewer to match
        the common case.

        Returns an empty string if no matching directory exists.
        """
        if not encoded.startswith("-"):
            return ""

        parts = encoded[1:].split("-")
        n = len(parts)
        if n == 0:
            return ""

        # Enumerate all 2^(n-1) ways to group adjacent parts. A bit=0 means
        # "parts[i] and parts[i+1] are separate segments"; bit=1 means "they
        # are joined by a dash within the same segment".
        # Prefer fewer merges (bit count) — i.e. start with the fully-split
        # path and only reach for merged variants if it doesn't exist.
        candidates: list[tuple[int, str]] = []
        for mask in range(2 ** (n - 1)):
            segments: list[str] = [parts[0]]
            for i in range(n - 1):
                if mask & (1 << i):
                    segments[-1] = segments[-1] + "-" + parts[i + 1]
                else:
                    segments.append(parts[i + 1])
            candidate = "/" + "/".join(segments)
            merge_count = bin(mask).count("1")
            candidates.append((merge_count, candidate))

        # Sort by merge count ascending (prefer simple splits)
        candidates.sort(key=lambda t: t[0])
        from pathlib import Path as _Path
        for _, candidate in candidates:
            if _Path(candidate).is_dir():
                return candidate
        return ""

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
