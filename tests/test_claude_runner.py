import asyncio
import json
from unittest.mock import AsyncMock, patch

import pytest

from voice_chat.llm.claude_code import (
    ClaudeRunner,
    ClaudeResponse,
    ClaudeError,
    ClaudeTimeout,
)


class FakeProcess:
    def __init__(self, stdout: bytes, stderr: bytes = b"", returncode: int = 0):
        self._stdout = stdout
        self._stderr = stderr
        self.returncode = returncode

    async def communicate(self):
        return self._stdout, self._stderr

    def kill(self):
        pass

    async def wait(self):
        return self.returncode


@pytest.fixture
def runner():
    return ClaudeRunner(
        session_id="test-uuid",
        model="sonnet",
        system_prompt="voice mode",
        timeout_seconds=5,
    )


async def test_success_returns_parsed_response(runner):
    payload = {
        "type": "result",
        "result": "Hello, how can I help?",
        "session_id": "test-uuid",
        "total_cost_usd": 0.0001,
    }
    fake = FakeProcess(stdout=json.dumps(payload).encode("utf-8"))
    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=fake)):
        response = await runner.send("hi")
    assert isinstance(response, ClaudeResponse)
    assert response.text == "Hello, how can I help?"
    assert response.session_id == "test-uuid"


async def test_nonzero_exit_raises_claude_error(runner):
    fake = FakeProcess(stdout=b"", stderr=b"authentication failed", returncode=1)
    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=fake)):
        with pytest.raises(ClaudeError) as exc_info:
            await runner.send("hi")
    assert "authentication" in str(exc_info.value).lower()


async def test_malformed_json_raises_claude_error(runner):
    fake = FakeProcess(stdout=b"not json at all")
    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=fake)):
        with pytest.raises(ClaudeError) as exc_info:
            await runner.send("hi")
    err = str(exc_info.value).lower()
    assert "parse" in err or "json" in err


async def test_timeout_raises_claude_timeout(runner):
    class SlowProcess(FakeProcess):
        async def communicate(self):
            await asyncio.sleep(10)
            return b"", b""

    slow = SlowProcess(stdout=b"")
    runner.timeout_seconds = 0.1
    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=slow)):
        with pytest.raises(ClaudeTimeout):
            await runner.send("hi")


async def test_command_includes_required_flags(runner):
    payload = {"type": "result", "result": "ok", "session_id": "test-uuid"}
    fake = FakeProcess(stdout=json.dumps(payload).encode("utf-8"))
    captured_args = []

    async def fake_exec(*args, **kwargs):
        captured_args.extend(args)
        return fake

    with patch("asyncio.create_subprocess_exec", fake_exec):
        await runner.send("what is airflow")

    assert "claude" in captured_args
    assert "-p" in captured_args
    assert "what is airflow" in captured_args
    assert "--resume" in captured_args
    assert "test-uuid" in captured_args
    assert "--output-format" in captured_args
    assert "json" in captured_args
    assert "--model" in captured_args
    assert "sonnet" in captured_args
    assert "--append-system-prompt" in captured_args
    assert "voice mode" in captured_args


async def test_usage_limit_error_parsed(runner):
    fake = FakeProcess(
        stdout=b"",
        stderr=b"Claude usage limit reached. Try again later.",
        returncode=1,
    )
    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=fake)):
        with pytest.raises(ClaudeError) as exc_info:
            await runner.send("hi")
    assert "usage limit" in str(exc_info.value).lower()
