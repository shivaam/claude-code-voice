import json
import os
from pathlib import Path
from uuid import uuid4

import pytest


def make_session_jsonl(
    dir: Path,
    uuid: str,
    first_user_text: str,
    mtime: float | None = None,
) -> Path:
    """Create a fake Claude Code session JSONL file for testing."""
    dir.mkdir(parents=True, exist_ok=True)
    path = dir / f"{uuid}.jsonl"
    lines = [
        json.dumps({
            "type": "user",
            "message": {"role": "user", "content": first_user_text},
            "uuid": str(uuid4()),
        }),
        json.dumps({
            "type": "assistant",
            "message": {"role": "assistant", "content": "response"},
            "uuid": str(uuid4()),
        }),
    ]
    path.write_text("\n".join(lines) + "\n")
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


@pytest.fixture
def fake_claude_projects(tmp_path: Path) -> Path:
    """Return a temp dir that mimics ~/.claude/projects/ layout."""
    root = tmp_path / "projects"
    root.mkdir()
    return root
