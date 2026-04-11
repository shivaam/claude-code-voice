# voice-chat Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a terminal voice-chat tool that wraps `claude -p --resume` as a subprocess per turn, letting the user speak with an existing Claude Code session via Whisper STT and Kokoro TTS, with verbal trigger keywords for turn-end and barge-in.

**Architecture:** Single Python 3.11+ process, asyncio event loop, three cooperating async tasks (audio capture, transcription, state machine), CPU-heavy ML inference offloaded to a thread pool executor, `claude` CLI invoked as a subprocess per user turn. Eleven focused modules with protocol-based swappability for STT/TTS/backend.

**Tech Stack:** Python 3.11+, uv, asyncio, faster-whisper, silero-vad, sounddevice, kokoro-onnx, rapidfuzz, mistune, rich, pytest, pytest-asyncio.

**Reference:** See spec at `docs/superpowers/specs/2026-04-11-voice-chat-design.md` for full design rationale.

---

## File Structure

| File | Responsibility | LOC estimate |
|---|---|---|
| `pyproject.toml` | uv project config, dependencies | 40 |
| `voice_chat/__init__.py` | package marker | 1 |
| `voice_chat/state.py` | State enum, Event enum, ConversationState dataclass | 60 |
| `voice_chat/config.py` | TOML loading, defaults, config dataclass | 120 |
| `voice_chat/keyword_watcher.py` | Fuzzy keyword detection on transcript tail | 80 |
| `voice_chat/response_parser.py` | Markdown → (narration, code blocks) | 100 |
| `voice_chat/session_manager.py` | Pointer file + session UUID resolution | 140 |
| `voice_chat/claude_runner.py` | `claude -p --resume` subprocess wrapper | 120 |
| `voice_chat/ui.py` | Rich terminal UI | 140 |
| `voice_chat/audio_capture.py` | sounddevice + silero-VAD audio chunk producer | 140 |
| `voice_chat/transcriber.py` | faster-whisper consumer/producer | 90 |
| `voice_chat/tts_player.py` | Kokoro + cancelable audio playback | 180 |
| `voice_chat/main.py` | Entry point, argparse, wiring | 150 |
| `prompts/voice_mode.txt` | System prompt text | 4 lines |
| `tests/test_state.py` | State enums sanity | 30 |
| `tests/test_config.py` | Config loading | 80 |
| `tests/test_keyword_watcher.py` | Fuzzy match cases | 120 |
| `tests/test_response_parser.py` | Markdown parsing cases | 120 |
| `tests/test_session_manager.py` | Session resolution with fixtures | 140 |
| `tests/test_claude_runner.py` | Subprocess with mocks | 140 |
| `tests/test_transcriber.py` | Smoke test with WAV fixture | 40 |
| `tests/conftest.py` | Shared fixtures | 80 |
| `README.md` | Install, configure, run, troubleshoot | 200 |

---

## Pre-flight: Environment check

Before Task 1, verify tooling. Run these and confirm the output shape:

```bash
# Python 3.11+
python3 --version   # expect: Python 3.11.x or 3.12.x or 3.13.x

# uv installed
uv --version        # expect: uv 0.x.x

# Claude CLI installed and authenticated
claude --version    # expect: 2.x.x (Claude Code)
claude -p "say the word pong" --output-format json 2>&1 | head -20
# expect: a JSON blob with a "result" field containing "pong"
```

If any of these fail, stop and install/fix before starting. The plan assumes all three work.

---

## Task 1: Project scaffold

**Files:**
- Create: `/Users/randomblueberries/workspace/voice-chat/pyproject.toml`
- Create: `/Users/randomblueberries/workspace/voice-chat/voice_chat/__init__.py`
- Create: `/Users/randomblueberries/workspace/voice-chat/tests/__init__.py`
- Create: `/Users/randomblueberries/workspace/voice-chat/.gitignore`
- Create: `/Users/randomblueberries/workspace/voice-chat/prompts/voice_mode.txt`

- [ ] **Step 1: Write pyproject.toml**

```toml
[project]
name = "voice-chat"
version = "0.1.0"
description = "Voice interface for Claude Code Socratic learning sessions"
requires-python = ">=3.11"
dependencies = [
    "faster-whisper>=1.0.0",
    "silero-vad>=5.0.0",
    "sounddevice>=0.4.6",
    "numpy>=1.26.0",
    "rapidfuzz>=3.6.0",
    "mistune>=3.0.0",
    "rich>=13.7.0",
    "kokoro-onnx>=0.3.0",
]

[project.optional-dependencies]
dev = [
    "pytest>=8.0.0",
    "pytest-asyncio>=0.23.0",
]

[project.scripts]
voice-chat = "voice_chat.main:main"

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]
```

- [ ] **Step 2: Write `.gitignore`**

```gitignore
# Python
__pycache__/
*.py[cod]
*$py.class
*.egg-info/
build/
dist/
.venv/
venv/
.pytest_cache/
.ruff_cache/

# Models (downloaded at runtime)
models/
*.onnx
*.bin

# Logs
*.log
voice-chat.log

# OS
.DS_Store
```

- [ ] **Step 3: Write `voice_chat/__init__.py`**

```python
"""Voice interface for Claude Code Socratic learning."""
__version__ = "0.1.0"
```

- [ ] **Step 4: Write `tests/__init__.py` (empty file)**

```python
```

- [ ] **Step 5: Write `prompts/voice_mode.txt`**

```
You are in a voice conversation with a user who is learning Socratically. They speak their thoughts aloud and hear your responses through text-to-speech; they cannot see formatting. Help them think — don't lecture them. If code genuinely matters, you may emit a short code block; the user's terminal will show it and TTS will narrate around it.
```

- [ ] **Step 6: Verify layout**

```bash
cd /Users/randomblueberries/workspace/voice-chat
ls -la voice_chat/ tests/ prompts/
```
Expected: `__init__.py` in each Python dir, `voice_mode.txt` in prompts/.

- [ ] **Step 7: Initialize uv environment**

```bash
cd /Users/randomblueberries/workspace/voice-chat
uv venv
uv pip install -e ".[dev]"
```
Expected: succeeds, creates `.venv/`. If `kokoro-onnx` fails to install on this platform, proceed with `uv pip install -e .[dev] --no-deps` and install deps individually; `kokoro-onnx` is optional at runtime (the tool falls back to macOS `say`).

- [ ] **Step 8: Run pytest to confirm scaffold works**

```bash
cd /Users/randomblueberries/workspace/voice-chat
uv run pytest
```
Expected: "no tests ran" (0 collected), exit code 5 — this is fine at scaffold time.

- [ ] **Step 9: Commit**

```bash
cd /Users/randomblueberries/workspace/voice-chat
git add pyproject.toml .gitignore voice_chat/ tests/ prompts/
git commit -m "scaffold: uv project, dirs, system prompt, gitignore"
```

---

## Task 2: State and event enums

**Files:**
- Create: `/Users/randomblueberries/workspace/voice-chat/voice_chat/state.py`
- Create: `/Users/randomblueberries/workspace/voice-chat/tests/test_state.py`

- [ ] **Step 1: Write the test first**

Create `tests/test_state.py`:
```python
import asyncio
from voice_chat.state import State, Event, ConversationState, TranscribedSegment

def test_states_are_distinct():
    assert State.IDLE != State.LISTENING
    assert len({s for s in State}) == 5

def test_events_are_distinct():
    assert len({e for e in Event}) == 8

def test_conversation_state_defaults():
    cs = ConversationState(session_id="abc-123")
    assert cs.state == State.IDLE
    assert cs.transcript_buffer == []
    assert cs.session_id == "abc-123"
    assert cs.tts_task is None

def test_transcribed_segment_fields():
    seg = TranscribedSegment(text="hello world", start=0.0, end=1.2)
    assert seg.text == "hello world"
    assert seg.end > seg.start
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd /Users/randomblueberries/workspace/voice-chat
uv run pytest tests/test_state.py -v
```
Expected: FAIL with ImportError on `voice_chat.state`.

- [ ] **Step 3: Implement `voice_chat/state.py`**

```python
"""State enums and shared conversation state dataclass.

This module defines the vocabulary of the state machine. No logic lives
here — only types other modules depend on.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Optional


class State(Enum):
    """Finite state machine states for the conversation loop."""
    IDLE = auto()         # mic open, no user speech yet
    LISTENING = auto()    # user speaking, buffer growing
    SENDING = auto()      # `claude -p` subprocess in flight
    SPEAKING = auto()     # TTS playing Claude's response
    INTERRUPTED = auto()  # transient: TTS canceled, falling into LISTENING


class Event(Enum):
    """Events that drive state machine transitions."""
    SPEECH_STARTED = auto()
    SPEECH_SEGMENT = auto()
    TRIGGER_DETECTED = auto()
    INTERRUPT_DETECTED = auto()
    CLAUDE_RESPONSE = auto()
    CLAUDE_ERROR = auto()
    TTS_FINISHED = auto()
    TTS_ERROR = auto()


@dataclass
class TranscribedSegment:
    """One chunk of transcribed speech emitted by the STT engine."""
    text: str
    start: float  # seconds from stream start
    end: float


@dataclass
class ConversationState:
    """Shared mutable state for the conversation loop.

    Guarded by an asyncio.Lock held in the state machine. All mutations
    from outside the state machine must acquire the lock first.
    """
    session_id: str
    state: State = State.IDLE
    transcript_buffer: list[TranscribedSegment] = field(default_factory=list)
    tts_task: Optional[asyncio.Task] = None
    claude_task: Optional[asyncio.Task] = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
```

- [ ] **Step 4: Run test to verify pass**

```bash
cd /Users/randomblueberries/workspace/voice-chat
uv run pytest tests/test_state.py -v
```
Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add voice_chat/state.py tests/test_state.py
git commit -m "feat(state): State/Event enums and ConversationState dataclass"
```

---

## Task 3: Config loading with TOML and defaults

**Files:**
- Create: `/Users/randomblueberries/workspace/voice-chat/voice_chat/config.py`
- Create: `/Users/randomblueberries/workspace/voice-chat/tests/test_config.py`

- [ ] **Step 1: Write the test first**

Create `tests/test_config.py`:
```python
import tomllib
from pathlib import Path

from voice_chat.config import Config, DEFAULT_CONFIG_TOML, load_config


def test_default_config_parses():
    data = tomllib.loads(DEFAULT_CONFIG_TOML)
    cfg = Config.from_dict(data)
    assert cfg.triggers.commit == "tiger go"
    assert cfg.triggers.interrupt == "tiger stop"
    assert cfg.triggers.fuzzy_max_edits == 2
    assert cfg.whisper.model == "large-v3"
    assert cfg.claude.model == "sonnet"


def test_load_config_missing_file_returns_defaults(tmp_path):
    missing = tmp_path / "does_not_exist.toml"
    cfg = load_config(missing)
    assert cfg.triggers.commit == "tiger go"


def test_load_config_merges_with_defaults(tmp_path):
    custom = tmp_path / "custom.toml"
    custom.write_text(
        '[triggers]\ncommit = "hey claude"\n'
    )
    cfg = load_config(custom)
    assert cfg.triggers.commit == "hey claude"
    # other defaults preserved
    assert cfg.triggers.interrupt == "tiger stop"
    assert cfg.whisper.model == "large-v3"


def test_load_config_malformed_falls_back_to_defaults(tmp_path, caplog):
    bad = tmp_path / "bad.toml"
    bad.write_text("this is not valid toml {{{")
    cfg = load_config(bad)
    assert cfg.triggers.commit == "tiger go"  # fell back
    assert "malformed" in caplog.text.lower() or "parse" in caplog.text.lower()
```

- [ ] **Step 2: Run test to verify it fails**

```bash
uv run pytest tests/test_config.py -v
```
Expected: ImportError on `voice_chat.config`.

- [ ] **Step 3: Implement `voice_chat/config.py`**

```python
"""Config loading. TOML file at ~/.config/voice-chat/config.toml merged over defaults."""
from __future__ import annotations

import logging
import tomllib
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


DEFAULT_CONFIG_TOML = """\
[triggers]
commit = "tiger go"
interrupt = "tiger stop"
quit = "quit session"
fuzzy_max_edits = 2

[whisper]
model = "large-v3"
device = "auto"
language = "en"

[vad]
aggressiveness = 2
min_speech_ms = 250
min_silence_ms = 500

[tts]
engine = "kokoro"
voice = "af_bella"
speed = 1.0

[claude]
model = "sonnet"
append_system_prompt_file = "prompts/voice_mode.txt"
timeout_seconds = 120
fork_on_start = false

[session]
pointer_file = "~/.config/voice-chat/current_session"

[ui]
show_live_transcript = true
show_state = true
code_block_style = "terminal"

[logging]
level = "INFO"
file = "~/.local/share/voice-chat/voice-chat.log"
"""


@dataclass
class TriggersCfg:
    commit: str = "tiger go"
    interrupt: str = "tiger stop"
    quit: str = "quit session"
    fuzzy_max_edits: int = 2


@dataclass
class WhisperCfg:
    model: str = "large-v3"
    device: str = "auto"
    language: str = "en"


@dataclass
class VadCfg:
    aggressiveness: int = 2
    min_speech_ms: int = 250
    min_silence_ms: int = 500


@dataclass
class TtsCfg:
    engine: str = "kokoro"
    voice: str = "af_bella"
    speed: float = 1.0


@dataclass
class ClaudeCfg:
    model: str = "sonnet"
    append_system_prompt_file: str = "prompts/voice_mode.txt"
    timeout_seconds: int = 120
    fork_on_start: bool = False


@dataclass
class SessionCfg:
    pointer_file: str = "~/.config/voice-chat/current_session"


@dataclass
class UiCfg:
    show_live_transcript: bool = True
    show_state: bool = True
    code_block_style: str = "terminal"


@dataclass
class LoggingCfg:
    level: str = "INFO"
    file: str = "~/.local/share/voice-chat/voice-chat.log"


@dataclass
class Config:
    triggers: TriggersCfg = field(default_factory=TriggersCfg)
    whisper: WhisperCfg = field(default_factory=WhisperCfg)
    vad: VadCfg = field(default_factory=VadCfg)
    tts: TtsCfg = field(default_factory=TtsCfg)
    claude: ClaudeCfg = field(default_factory=ClaudeCfg)
    session: SessionCfg = field(default_factory=SessionCfg)
    ui: UiCfg = field(default_factory=UiCfg)
    logging: LoggingCfg = field(default_factory=LoggingCfg)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Config":
        """Build a Config by merging a dict over defaults."""
        cfg = cls()
        for f in fields(cls):
            section_data = data.get(f.name)
            if not section_data:
                continue
            section_cls = type(getattr(cfg, f.name))
            if is_dataclass(section_cls):
                known_keys = {sf.name for sf in fields(section_cls)}
                filtered = {k: v for k, v in section_data.items() if k in known_keys}
                setattr(cfg, f.name, section_cls(**filtered))
        return cfg


def load_config(path: Path | None = None) -> Config:
    """Load config from path, falling back to defaults on any error.

    Args:
        path: config file path. If None, uses ~/.config/voice-chat/config.toml.

    Returns:
        Config populated from file (merged over defaults), or pure defaults
        on missing/malformed file.
    """
    if path is None:
        path = Path("~/.config/voice-chat/config.toml").expanduser()

    if not path.exists():
        log.info("config file %s not found; using defaults", path)
        return Config.from_dict(tomllib.loads(DEFAULT_CONFIG_TOML))

    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        log.warning("config file %s malformed (%s); using defaults", path, e)
        return Config.from_dict(tomllib.loads(DEFAULT_CONFIG_TOML))
    except OSError as e:
        log.warning("config file %s unreadable (%s); using defaults", path, e)
        return Config.from_dict(tomllib.loads(DEFAULT_CONFIG_TOML))

    default_data = tomllib.loads(DEFAULT_CONFIG_TOML)
    # Deep merge file over defaults
    for section, section_data in data.items():
        if section in default_data and isinstance(default_data[section], dict):
            default_data[section].update(section_data)
        else:
            default_data[section] = section_data

    return Config.from_dict(default_data)
```

- [ ] **Step 4: Run test to verify pass**

```bash
uv run pytest tests/test_config.py -v
```
Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add voice_chat/config.py tests/test_config.py
git commit -m "feat(config): TOML config loader with defaults and graceful fallback"
```

---

## Task 4: Keyword watcher — exact match core

**Files:**
- Create: `/Users/randomblueberries/workspace/voice-chat/voice_chat/keyword_watcher.py`
- Create: `/Users/randomblueberries/workspace/voice-chat/tests/test_keyword_watcher.py`

- [ ] **Step 1: Write tests for exact-match cases**

Create `tests/test_keyword_watcher.py`:
```python
from voice_chat.keyword_watcher import KeywordWatcher, KeywordKind
from voice_chat.state import TranscribedSegment


def seg(text: str) -> TranscribedSegment:
    return TranscribedSegment(text=text, start=0.0, end=1.0)


def test_exact_commit_at_tail():
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger stop", max_edits=2)
    buf = [seg("I'm thinking about this problem"), seg("tiger go")]
    hit = kw.check(buf)
    assert hit is not None
    assert hit.kind == KeywordKind.COMMIT


def test_exact_interrupt_at_tail():
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger stop", max_edits=2)
    buf = [seg("wait tiger stop")]
    hit = kw.check(buf)
    assert hit is not None
    assert hit.kind == KeywordKind.INTERRUPT


def test_no_keyword_returns_none():
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger stop", max_edits=2)
    buf = [seg("the scheduler handles retries by")]
    assert kw.check(buf) is None


def test_commit_in_middle_not_matched():
    # Only match at the tail — if the phrase appears in the middle, ignore it.
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger stop", max_edits=2)
    buf = [seg("tiger go is my keyword"), seg("but I am still thinking")]
    assert kw.check(buf) is None


def test_case_insensitive():
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger stop", max_edits=2)
    buf = [seg("Tiger Go")]
    hit = kw.check(buf)
    assert hit is not None
    assert hit.kind == KeywordKind.COMMIT


def test_strip_punctuation():
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger stop", max_edits=2)
    buf = [seg("okay, tiger go!")]
    hit = kw.check(buf)
    assert hit is not None
    assert hit.kind == KeywordKind.COMMIT


def test_strip_commit_phrase_from_buffer():
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger stop", max_edits=2)
    buf = [seg("so my question is what happens next tiger go")]
    hit = kw.check(buf)
    assert hit is not None
    cleaned = kw.strip_phrase(buf, hit)
    joined = " ".join(s.text for s in cleaned).strip()
    assert joined == "so my question is what happens next"
```

- [ ] **Step 2: Run tests to verify fail**

```bash
uv run pytest tests/test_keyword_watcher.py -v
```
Expected: ImportError on `voice_chat.keyword_watcher`.

- [ ] **Step 3: Implement minimal `voice_chat/keyword_watcher.py` (exact match only for now)**

```python
"""Keyword detection on the rolling transcript buffer.

Matches only at the tail of the buffer, with normalization (lowercase,
punctuation stripped) and a configurable Levenshtein distance tolerance.
"""
from __future__ import annotations

import re
import string
from dataclasses import dataclass
from enum import Enum, auto

from rapidfuzz.distance import Levenshtein

from voice_chat.state import TranscribedSegment


class KeywordKind(Enum):
    COMMIT = auto()
    INTERRUPT = auto()


@dataclass(frozen=True)
class KeywordHit:
    kind: KeywordKind
    phrase: str           # the phrase we were looking for
    matched_words: int    # number of words at the tail consumed by the match


_PUNCT_RE = re.compile(f"[{re.escape(string.punctuation)}]")


def _normalize(text: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace."""
    text = text.lower()
    text = _PUNCT_RE.sub(" ", text)
    return " ".join(text.split())


class KeywordWatcher:
    def __init__(self, commit: str, interrupt: str, max_edits: int) -> None:
        self.commit = _normalize(commit)
        self.interrupt = _normalize(interrupt)
        self.max_edits = max_edits
        self._commit_words = self.commit.split()
        self._interrupt_words = self.interrupt.split()

    def check(self, buffer: list[TranscribedSegment]) -> KeywordHit | None:
        """Return a KeywordHit if the tail of the buffer matches either phrase.

        Checks the interrupt phrase first (it's semantically more urgent).
        """
        tail_text = _normalize(" ".join(s.text for s in buffer))
        if not tail_text:
            return None
        tail_words = tail_text.split()

        # Check interrupt first (higher priority)
        hit = self._match_at_tail(tail_words, self._interrupt_words)
        if hit is not None:
            return KeywordHit(
                kind=KeywordKind.INTERRUPT,
                phrase=self.interrupt,
                matched_words=hit,
            )

        hit = self._match_at_tail(tail_words, self._commit_words)
        if hit is not None:
            return KeywordHit(
                kind=KeywordKind.COMMIT,
                phrase=self.commit,
                matched_words=hit,
            )

        return None

    def _match_at_tail(
        self, tail_words: list[str], phrase_words: list[str]
    ) -> int | None:
        """Check if the last len(phrase_words) words of tail match the phrase.

        Returns the number of tail words consumed if matched, else None.
        Uses Levenshtein distance on the joined string form.
        """
        n = len(phrase_words)
        if len(tail_words) < n:
            return None
        candidate = " ".join(tail_words[-n:])
        target = " ".join(phrase_words)
        distance = Levenshtein.distance(candidate, target)
        if distance <= self.max_edits:
            return n
        return None

    def strip_phrase(
        self, buffer: list[TranscribedSegment], hit: KeywordHit
    ) -> list[TranscribedSegment]:
        """Return a new buffer with the matched phrase removed from the tail.

        Works at whole-word granularity. The last N normalized words are
        removed (where N = hit.matched_words). Because segments are distinct
        TranscribedSegment objects, we may need to trim the final segment's
        text or drop it entirely.
        """
        # Walk segments from the end, accumulating words in reverse until we
        # have consumed hit.matched_words worth of normalized words.
        words_to_remove = hit.matched_words
        result = [s for s in buffer]

        while words_to_remove > 0 and result:
            last = result[-1]
            last_words = _normalize(last.text).split()
            if len(last_words) <= words_to_remove:
                # Drop the whole segment
                words_to_remove -= len(last_words)
                result.pop()
            else:
                # Trim the segment: keep all but the last `words_to_remove` words
                # We use the original (unnormalized) text and split on whitespace.
                orig_words = last.text.split()
                kept = orig_words[: len(orig_words) - words_to_remove]
                trimmed_text = " ".join(kept)
                result[-1] = TranscribedSegment(
                    text=trimmed_text,
                    start=last.start,
                    end=last.end,
                )
                words_to_remove = 0
        return result
```

- [ ] **Step 4: Run tests to verify pass**

```bash
uv run pytest tests/test_keyword_watcher.py -v
```
Expected: 7 passed.

- [ ] **Step 5: Commit**

```bash
git add voice_chat/keyword_watcher.py tests/test_keyword_watcher.py
git commit -m "feat(keyword_watcher): exact match + normalization + strip_phrase"
```

---

## Task 5: Keyword watcher — fuzzy match cases

**Files:**
- Modify: `/Users/randomblueberries/workspace/voice-chat/tests/test_keyword_watcher.py`

- [ ] **Step 1: Add fuzzy match test cases**

Append to `tests/test_keyword_watcher.py`:
```python
def test_fuzzy_one_edit_hit():
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger stop", max_edits=2)
    # "tyger go" — one substitution
    buf = [seg("okay tyger go")]
    hit = kw.check(buf)
    assert hit is not None
    assert hit.kind == KeywordKind.COMMIT


def test_fuzzy_two_edits_hit():
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger stop", max_edits=2)
    # "tiger gp" — one substitution, well within budget
    buf = [seg("tiger gp")]
    hit = kw.check(buf)
    assert hit is not None


def test_fuzzy_too_many_edits_miss():
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger stop", max_edits=2)
    # "lager grow" — too many edits from "tiger go"
    buf = [seg("the lager grow")]
    assert kw.check(buf) is None


def test_fuzzy_boundary_zero_edits():
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger stop", max_edits=0)
    # No edit budget; fuzzy becomes exact
    assert kw.check([seg("tiger go")]) is not None
    assert kw.check([seg("tyger go")]) is None


def test_interrupt_higher_priority_than_commit():
    # If both would match, interrupt wins (semantic urgency)
    kw = KeywordWatcher(commit="tiger go", interrupt="tiger go", max_edits=2)
    hit = kw.check([seg("tiger go")])
    assert hit is not None
    assert hit.kind == KeywordKind.INTERRUPT
```

- [ ] **Step 2: Run the new tests**

```bash
uv run pytest tests/test_keyword_watcher.py -v
```
Expected: 12 passed. The fuzzy logic from Task 4 already handles these because we used `Levenshtein.distance` with the configured threshold.

- [ ] **Step 3: If any fail, inspect and fix**

Most likely: test_fuzzy_boundary_zero_edits might fail if there's an off-by-one in our `<=` comparison. Fix by verifying the condition is `distance <= self.max_edits` (inclusive).

- [ ] **Step 4: Commit**

```bash
git add tests/test_keyword_watcher.py
git commit -m "test(keyword_watcher): fuzzy match cases, interrupt priority"
```

---

## Task 6: Response parser — basic markdown split

**Files:**
- Create: `/Users/randomblueberries/workspace/voice-chat/voice_chat/response_parser.py`
- Create: `/Users/randomblueberries/workspace/voice-chat/tests/test_response_parser.py`

- [ ] **Step 1: Write the test first**

Create `tests/test_response_parser.py`:
```python
from voice_chat.response_parser import parse, ParsedResponse, CodeBlock


def test_plain_text_no_code():
    r = parse("Good question. What do you think happens next?")
    assert r.code_blocks == []
    assert "Good question" in r.narration
    assert "think happens next" in r.narration


def test_single_fenced_code_block():
    markdown = (
        "Here's the function:\n\n"
        "```python\n"
        "def hello():\n"
        "    return 1\n"
        "```\n\n"
        "What does it return?"
    )
    r = parse(markdown)
    assert len(r.code_blocks) == 1
    assert r.code_blocks[0].language == "python"
    assert "def hello()" in r.code_blocks[0].code
    # Code should NOT be in narration
    assert "def hello()" not in r.narration
    # Narration should still have the surrounding prose
    assert "Here's the function" in r.narration
    assert "What does it return" in r.narration


def test_inline_code_stays_in_narration_unwrapped():
    r = parse("Call `task.retry()` to retry the task.")
    assert r.code_blocks == []
    # Backticks stripped
    assert "task.retry()" in r.narration
    assert "`" not in r.narration


def test_code_block_marker_injected():
    markdown = (
        "Consider this:\n\n```python\nx = 1\n```\n\nThat's the simplest case."
    )
    r = parse(markdown)
    # Some marker was injected where the code block was
    assert "code" in r.narration.lower() or "snippet" in r.narration.lower() or "screen" in r.narration.lower()
    # Code not in narration
    assert "x = 1" not in r.narration


def test_multiple_code_blocks():
    markdown = (
        "First:\n\n```python\na = 1\n```\n\n"
        "Then:\n\n```python\nb = 2\n```\n\nDone."
    )
    r = parse(markdown)
    assert len(r.code_blocks) == 2
    assert r.code_blocks[0].code.strip() == "a = 1"
    assert r.code_blocks[1].code.strip() == "b = 2"
    assert "First" in r.narration
    assert "Then" in r.narration
    assert "Done" in r.narration


def test_code_block_without_language():
    markdown = "Look:\n\n```\nplain text\n```\n\nSee?"
    r = parse(markdown)
    assert len(r.code_blocks) == 1
    assert r.code_blocks[0].language == ""


def test_headers_stripped_from_narration():
    markdown = "# Title\n\nSome thought here."
    r = parse(markdown)
    # The narration should contain the body but not markdown # syntax
    assert "Some thought" in r.narration
    assert "#" not in r.narration


def test_bullet_lists_flattened():
    markdown = (
        "Here are some reasons:\n"
        "- first reason\n"
        "- second reason\n"
        "- third reason"
    )
    r = parse(markdown)
    # All content preserved, but no bullet markers
    assert "first reason" in r.narration
    assert "second reason" in r.narration
    assert "third reason" in r.narration
    assert "- " not in r.narration
```

- [ ] **Step 2: Run test to verify fail**

```bash
uv run pytest tests/test_response_parser.py -v
```
Expected: ImportError.

- [ ] **Step 3: Implement `voice_chat/response_parser.py`**

```python
"""Parse Claude's markdown response into (narration, code_blocks).

Narration goes to TTS. Code blocks are rendered to the terminal. Inline
code is unwrapped and kept in the narration. Markdown structural syntax
(headers, bullets, bold, etc.) is stripped so TTS reads natural prose.
"""
from __future__ import annotations

from dataclasses import dataclass

import mistune

from mistune import BlockParser, BlockState, InlineParser, InlineState


@dataclass
class CodeBlock:
    language: str
    code: str


@dataclass
class ParsedResponse:
    narration: str
    code_blocks: list[CodeBlock]


_CODE_MARKER = "  here's a snippet you can see on screen.  "


def _render_ast_to_text(tokens: list, code_blocks: list[CodeBlock]) -> str:
    """Walk mistune's AST, producing plain narration text.

    Code blocks are extracted to `code_blocks` (mutated in place) and
    replaced with a short spoken marker in the narration.
    """
    parts: list[str] = []
    for token in tokens:
        ttype = token.get("type", "")
        if ttype == "block_code" or ttype == "fenced_code":
            lang = token.get("attrs", {}).get("info", "") or ""
            # mistune stores code in either "raw" or "children" field
            code = token.get("raw", "")
            if not code and "children" in token:
                code = "".join(
                    child.get("raw", "") for child in token.get("children", [])
                )
            code_blocks.append(CodeBlock(language=lang.strip(), code=code))
            parts.append(_CODE_MARKER)
        elif ttype in ("paragraph", "heading"):
            parts.append(
                _render_ast_to_text(token.get("children", []), code_blocks)
            )
            parts.append("\n")
        elif ttype == "text":
            parts.append(token.get("raw", ""))
        elif ttype == "codespan":
            # Inline code: unwrap backticks, keep content
            parts.append(token.get("raw", ""))
        elif ttype == "emphasis" or ttype == "strong":
            parts.append(
                _render_ast_to_text(token.get("children", []), code_blocks)
            )
        elif ttype == "list":
            parts.append(
                _render_ast_to_text(token.get("children", []), code_blocks)
            )
        elif ttype == "list_item":
            # flatten list items: just their text, separated by periods
            inner = _render_ast_to_text(token.get("children", []), code_blocks)
            parts.append(inner.strip())
            parts.append(". ")
        elif ttype == "block_text":
            parts.append(
                _render_ast_to_text(token.get("children", []), code_blocks)
            )
        elif ttype == "linebreak" or ttype == "softbreak":
            parts.append(" ")
        elif ttype == "link":
            parts.append(
                _render_ast_to_text(token.get("children", []), code_blocks)
            )
        elif "children" in token:
            parts.append(
                _render_ast_to_text(token.get("children", []), code_blocks)
            )
    return "".join(parts)


def parse(markdown: str) -> ParsedResponse:
    """Parse Claude's markdown response.

    Returns:
        ParsedResponse with .narration (speakable text) and .code_blocks
        (list of CodeBlock to print to terminal).
    """
    md = mistune.create_markdown(renderer="ast")
    tokens = md(markdown)
    code_blocks: list[CodeBlock] = []
    narration = _render_ast_to_text(tokens, code_blocks)
    # Tidy whitespace
    narration = " ".join(narration.split())
    return ParsedResponse(narration=narration, code_blocks=code_blocks)
```

- [ ] **Step 4: Run tests to verify pass**

```bash
uv run pytest tests/test_response_parser.py -v
```
Expected: 8 passed. If any fail, inspect the mistune AST for that specific test case:
```bash
uv run python -c "import mistune; md = mistune.create_markdown(renderer='ast'); print(md('### Title\n\nbody'))"
```

- [ ] **Step 5: Commit**

```bash
git add voice_chat/response_parser.py tests/test_response_parser.py
git commit -m "feat(response_parser): markdown → narration + code blocks"
```

---

## Task 7: Session manager — list + UUID resolution

**Files:**
- Create: `/Users/randomblueberries/workspace/voice-chat/voice_chat/session_manager.py`
- Create: `/Users/randomblueberries/workspace/voice-chat/tests/conftest.py`
- Create: `/Users/randomblueberries/workspace/voice-chat/tests/test_session_manager.py`

- [ ] **Step 1: Write shared test fixture**

Create `tests/conftest.py`:
```python
import json
from pathlib import Path
from uuid import uuid4

import pytest


def make_session_jsonl(dir: Path, uuid: str, first_user_text: str, mtime: float | None = None) -> Path:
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
        import os
        os.utime(path, (mtime, mtime))
    return path


@pytest.fixture
def fake_claude_projects(tmp_path: Path) -> Path:
    """Return a temp dir that mimics ~/.claude/projects/ layout."""
    root = tmp_path / "projects"
    root.mkdir()
    return root
```

- [ ] **Step 2: Write session manager tests**

Create `tests/test_session_manager.py`:
```python
from pathlib import Path

import pytest

from voice_chat.session_manager import (
    SessionManager,
    SessionNotFound,
    SessionInfo,
)
from tests.conftest import make_session_jsonl


def test_resolve_by_uuid_hit(fake_claude_projects, tmp_path):
    proj = fake_claude_projects / "-Users-me-workspace-foo"
    uuid = "abc-123-def"
    make_session_jsonl(proj, uuid, "tell me about airflow")
    sm = SessionManager(
        pointer_path=tmp_path / "ptr",
        claude_projects_dir=fake_claude_projects,
    )
    resolved = sm.resolve(uuid)
    assert resolved == uuid


def test_resolve_by_uuid_miss(fake_claude_projects, tmp_path):
    sm = SessionManager(
        pointer_path=tmp_path / "ptr",
        claude_projects_dir=fake_claude_projects,
    )
    with pytest.raises(SessionNotFound):
        sm.resolve("nonexistent-uuid")


def test_resolve_from_pointer_file(fake_claude_projects, tmp_path):
    proj = fake_claude_projects / "-Users-me-workspace-foo"
    uuid = "pointer-uuid-999"
    make_session_jsonl(proj, uuid, "hello")
    pointer = tmp_path / "ptr"
    pointer.write_text(uuid)
    sm = SessionManager(
        pointer_path=pointer,
        claude_projects_dir=fake_claude_projects,
    )
    resolved = sm.resolve(None)
    assert resolved == uuid


def test_resolve_no_arg_no_pointer_raises(fake_claude_projects, tmp_path):
    sm = SessionManager(
        pointer_path=tmp_path / "ptr_missing",
        claude_projects_dir=fake_claude_projects,
    )
    with pytest.raises(SessionNotFound):
        sm.resolve(None)


def test_list_recent_sorts_by_mtime(fake_claude_projects, tmp_path):
    proj = fake_claude_projects / "-Users-me-workspace-foo"
    make_session_jsonl(proj, "old-uuid", "old conversation", mtime=1000.0)
    make_session_jsonl(proj, "new-uuid", "new conversation", mtime=2000.0)
    make_session_jsonl(proj, "mid-uuid", "middle conversation", mtime=1500.0)
    sm = SessionManager(
        pointer_path=tmp_path / "ptr",
        claude_projects_dir=fake_claude_projects,
    )
    sessions = sm.list_recent(limit=10)
    uuids = [s.uuid for s in sessions]
    assert uuids == ["new-uuid", "mid-uuid", "old-uuid"]


def test_list_recent_respects_limit(fake_claude_projects, tmp_path):
    proj = fake_claude_projects / "-Users-me-workspace-foo"
    for i in range(5):
        make_session_jsonl(proj, f"uuid-{i}", f"conv {i}", mtime=float(i))
    sm = SessionManager(
        pointer_path=tmp_path / "ptr",
        claude_projects_dir=fake_claude_projects,
    )
    sessions = sm.list_recent(limit=3)
    assert len(sessions) == 3
    assert [s.uuid for s in sessions] == ["uuid-4", "uuid-3", "uuid-2"]


def test_session_info_has_preview(fake_claude_projects, tmp_path):
    proj = fake_claude_projects / "-Users-me-workspace-foo"
    make_session_jsonl(proj, "x", "tell me about airflow scheduler", mtime=1.0)
    sm = SessionManager(
        pointer_path=tmp_path / "ptr",
        claude_projects_dir=fake_claude_projects,
    )
    sessions = sm.list_recent()
    assert len(sessions) == 1
    assert "airflow" in sessions[0].preview.lower()


def test_resolve_updates_pointer(fake_claude_projects, tmp_path):
    proj = fake_claude_projects / "-Users-me-workspace-foo"
    uuid = "new-pointer-uuid"
    make_session_jsonl(proj, uuid, "hi")
    pointer = tmp_path / "ptr"
    sm = SessionManager(
        pointer_path=pointer,
        claude_projects_dir=fake_claude_projects,
    )
    sm.resolve(uuid)
    assert pointer.read_text().strip() == uuid
```

- [ ] **Step 3: Run tests to verify fail**

```bash
uv run pytest tests/test_session_manager.py -v
```
Expected: ImportError.

- [ ] **Step 4: Implement `voice_chat/session_manager.py`**

```python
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

# Claude Code session UUIDs look like 8-4-4-4-12 hex, but we accept
# anything that looks roughly like a UUID: only treat arg as UUID if
# it has dashes. Otherwise it's a search term.
UUID_HINT_CHARS = set("-")


class SessionNotFound(Exception):
    """Raised when no matching session UUID can be resolved."""


@dataclass
class SessionInfo:
    uuid: str
    path: Path
    mtime: float
    preview: str
    project_dir: str  # e.g. "-Users-me-workspace-airflow"


class SessionManager:
    def __init__(
        self,
        pointer_path: Path,
        claude_projects_dir: Path = Path("~/.claude/projects").expanduser(),
    ) -> None:
        self.pointer_path = pointer_path
        self.claude_projects_dir = claude_projects_dir

    # -------- public API --------

    def resolve(self, arg: Optional[str]) -> str:
        """Given a CLI arg, return a session UUID to resume.

        Args:
            arg: None (use pointer file), a UUID (direct lookup), or
                 a search term (match against first user messages).

        Raises:
            SessionNotFound: if no matching session exists.
        """
        if arg is None:
            return self._resolve_from_pointer()

        if self._looks_like_uuid(arg):
            uuid = self._find_uuid(arg)
            if uuid is None:
                raise SessionNotFound(
                    f"No session with UUID {arg!r} found under {self.claude_projects_dir}"
                )
            self._write_pointer(uuid)
            return uuid

        # Treat as search term
        match = self._search_first_user_messages(arg)
        if match is None:
            raise SessionNotFound(
                f"No session matching search term {arg!r} found"
            )
        self._write_pointer(match.uuid)
        return match.uuid

    def list_recent(self, limit: int = 10) -> list[SessionInfo]:
        """Return the N most-recently-modified sessions, newest first."""
        sessions = list(self._iter_sessions())
        sessions.sort(key=lambda s: s.mtime, reverse=True)
        return sessions[:limit]

    # -------- internals --------

    def _looks_like_uuid(self, s: str) -> bool:
        return (
            len(s) >= 32
            and any(c in UUID_HINT_CHARS for c in s)
            and all(c.isalnum() or c == "-" for c in s)
        )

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
```

- [ ] **Step 5: Run tests to verify pass**

```bash
uv run pytest tests/test_session_manager.py -v
```
Expected: 8 passed. If `_looks_like_uuid` heuristic rejects test UUIDs like "abc-123-def" (only 11 chars), adjust the heuristic — lower the length threshold to 5 or make it purely "contains a dash".

Fix if needed:
```python
def _looks_like_uuid(self, s: str) -> bool:
    return "-" in s and all(c.isalnum() or c == "-" for c in s)
```

- [ ] **Step 6: Commit**

```bash
git add voice_chat/session_manager.py tests/conftest.py tests/test_session_manager.py
git commit -m "feat(session_manager): pointer file + UUID/search resolution"
```

---

## Task 8: Claude subprocess runner

**Files:**
- Create: `/Users/randomblueberries/workspace/voice-chat/voice_chat/claude_runner.py`
- Create: `/Users/randomblueberries/workspace/voice-chat/tests/test_claude_runner.py`

- [ ] **Step 1: Write the test first**

Create `tests/test_claude_runner.py`:
```python
import asyncio
import json
from unittest.mock import AsyncMock, patch

import pytest

from voice_chat.claude_runner import (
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
    assert "parse" in str(exc_info.value).lower() or "json" in str(exc_info.value).lower()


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
```

- [ ] **Step 2: Run test to verify fail**

```bash
uv run pytest tests/test_claude_runner.py -v
```
Expected: ImportError.

- [ ] **Step 3: Implement `voice_chat/claude_runner.py`**

```python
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
    ) -> None:
        self.session_id = session_id
        self.model = model
        self.system_prompt = system_prompt
        self.timeout_seconds = timeout_seconds
        self.claude_bin = claude_bin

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
        log.debug("spawning claude: %s", args[:4] + ["..."])

        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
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
                    f"Claude usage limit reached. Wait a bit and try again.\n"
                    f"Original message: {msg}"
                )
            raise ClaudeError(f"claude subprocess failed: {msg}")

        stdout_text = stdout.decode("utf-8", errors="replace")
        try:
            payload = json.loads(stdout_text)
        except json.JSONDecodeError as e:
            raise ClaudeError(f"could not parse claude JSON output: {e}\n{stdout_text[:200]}")

        result_text = payload.get("result", "")
        session_id = payload.get("session_id", self.session_id)
        cost = payload.get("total_cost_usd")

        return ClaudeResponse(
            text=result_text,
            session_id=session_id,
            cost_usd=cost,
        )
```

- [ ] **Step 4: Run tests to verify pass**

```bash
uv run pytest tests/test_claude_runner.py -v
```
Expected: 5 passed.

- [ ] **Step 5: Commit**

```bash
git add voice_chat/claude_runner.py tests/test_claude_runner.py
git commit -m "feat(claude_runner): subprocess wrapper with timeout and error parsing"
```

---

## Task 9: Rich terminal UI

**Files:**
- Create: `/Users/randomblueberries/workspace/voice-chat/voice_chat/ui.py`

- [ ] **Step 1: Implement UI directly (no TDD — rich output is better tested manually)**

Create `voice_chat/ui.py`:
```python
"""Rich-based terminal UI.

Shows current state, live transcript of both sides, extracted code blocks,
and error banners. Uses rich.live.Live to update in place.
"""
from __future__ import annotations

import logging
from collections import deque
from datetime import datetime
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


class UI:
    """Terminal UI that renders conversation state + transcript in place."""

    def __init__(self, max_lines: int = 40) -> None:
        self.console = Console()
        self._live: Live | None = None
        self._state: State = State.IDLE
        self._lines: Deque[tuple[str, Text]] = deque(maxlen=max_lines)
        self._current_user_draft: str = ""
        self._current_claude_draft: str = ""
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
        self._current_claude_draft = ""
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
        self._lines.append(("code", panel))  # type: ignore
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

        body = Group(*body_parts) if body_parts else Text("(waiting for speech…)", style="dim")

        parts = [header, body]
        if self._error_banner:
            parts.append(
                Panel(
                    Text(self._error_banner, style="bold red"),
                    title="[red]error[/red]",
                    border_style="red",
                )
            )

        return Group(*parts)
```

- [ ] **Step 2: Smoke-test UI manually**

```bash
cd /Users/randomblueberries/workspace/voice-chat
uv run python -c "
import time
from voice_chat.ui import UI
from voice_chat.state import State

ui = UI()
ui.start()
try:
    ui.set_state(State.IDLE)
    time.sleep(0.5)
    ui.update_user_draft('hello I am thinking')
    time.sleep(0.5)
    ui.commit_user_turn('hello, I am thinking about airflow')
    ui.set_state(State.SENDING)
    time.sleep(0.5)
    ui.commit_claude_turn('What about airflow interests you?')
    ui.set_state(State.SPEAKING)
    time.sleep(0.5)
    ui.show_code_block('python', 'def hello():\n    return 1')
    time.sleep(1.0)
    ui.set_state(State.IDLE)
finally:
    ui.stop()
print('UI smoke test OK')
"
```
Expected: live-updating panel flashes through states, then prints "UI smoke test OK". No traceback.

- [ ] **Step 3: Commit**

```bash
git add voice_chat/ui.py
git commit -m "feat(ui): rich terminal UI with live transcripts and code blocks"
```

---

## Task 10: Audio capture with silero-VAD

**Files:**
- Create: `/Users/randomblueberries/workspace/voice-chat/voice_chat/audio_capture.py`

**Note:** No unit tests for this module — it requires real audio hardware. Verified manually.

- [ ] **Step 1: Implement `voice_chat/audio_capture.py`**

```python
"""Microphone capture with silero-VAD-based speech segmentation.

Continuously reads 16kHz mono audio from the default input device,
runs silero-VAD on 30ms frames, and emits speech segments to an
asyncio queue whenever a run of voiced frames is followed by
`min_silence_ms` of silence.

The PortAudio callback runs in its own thread; we use
`loop.call_soon_threadsafe` to hand frames to asyncio.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

import numpy as np
import sounddevice as sd

from voice_chat.config import VadCfg

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
FRAME_SAMPLES = 512  # ~32ms at 16kHz (silero-vad's required frame size)


@dataclass
class AudioChunk:
    """A speech segment ready to be transcribed."""
    pcm: np.ndarray  # int16 mono PCM at SAMPLE_RATE


class AudioCapture:
    """Captures mic audio and emits speech chunks to a queue."""

    def __init__(
        self,
        cfg: VadCfg,
        chunk_queue: asyncio.Queue,
        loop: asyncio.AbstractEventLoop,
    ) -> None:
        self.cfg = cfg
        self.chunk_queue = chunk_queue
        self.loop = loop
        self._vad = None  # lazy-loaded
        self._stream: sd.InputStream | None = None
        self._frame_buffer: list[np.ndarray] = []
        self._voiced_frames: list[np.ndarray] = []
        self._silence_frames: int = 0
        self._in_speech: bool = False

        # Silence frame count needed to end a segment
        frame_ms = (FRAME_SAMPLES / SAMPLE_RATE) * 1000
        self._silence_threshold_frames = max(1, int(cfg.min_silence_ms / frame_ms))
        self._min_speech_frames = max(1, int(cfg.min_speech_ms / frame_ms))

    def _load_vad(self):
        """Load silero-vad lazily (downloads model on first run)."""
        from silero_vad import load_silero_vad
        self._vad = load_silero_vad(onnx=False)

    def start(self) -> None:
        if self._vad is None:
            log.info("loading silero-vad model")
            self._load_vad()

        self._stream = sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="int16",
            blocksize=FRAME_SAMPLES,
            callback=self._callback,
        )
        self._stream.start()
        log.info("audio capture started (%d Hz, %d-sample frames)", SAMPLE_RATE, FRAME_SAMPLES)

    def stop(self) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None

    def _callback(self, indata, frames, time_info, status):
        if status:
            log.warning("sounddevice status: %s", status)
        # indata is int16 shape (frames, 1)
        frame = indata[:, 0].copy()
        # Run VAD; since this is the PortAudio thread, keep it fast.
        is_voiced = self._is_voiced(frame)

        if is_voiced:
            self._voiced_frames.append(frame)
            self._silence_frames = 0
            self._in_speech = True
        else:
            if self._in_speech:
                self._voiced_frames.append(frame)  # include trailing silence for context
                self._silence_frames += 1
                if self._silence_frames >= self._silence_threshold_frames:
                    # End of a speech segment
                    if len(self._voiced_frames) >= self._min_speech_frames:
                        pcm = np.concatenate(self._voiced_frames)
                        chunk = AudioChunk(pcm=pcm)
                        # Hand off to asyncio queue from this thread
                        try:
                            self.loop.call_soon_threadsafe(
                                self.chunk_queue.put_nowait, chunk
                            )
                        except RuntimeError as e:
                            # event loop might be closing
                            log.debug("dropped audio chunk: %s", e)
                    self._voiced_frames = []
                    self._silence_frames = 0
                    self._in_speech = False

    def _is_voiced(self, frame: np.ndarray) -> bool:
        """Run silero-vad on one frame. Returns True if voiced."""
        import torch
        # silero expects float32 in [-1, 1]
        f = frame.astype(np.float32) / 32768.0
        tensor = torch.from_numpy(f)
        with torch.no_grad():
            score = self._vad(tensor, SAMPLE_RATE).item()
        # silero score is 0-1; threshold at 0.5
        return score >= 0.5
```

- [ ] **Step 2: Manual smoke test**

```bash
cd /Users/randomblueberries/workspace/voice-chat
uv run python -c "
import asyncio
import logging
logging.basicConfig(level=logging.INFO)

from voice_chat.audio_capture import AudioCapture
from voice_chat.config import VadCfg

async def main():
    q = asyncio.Queue()
    loop = asyncio.get_running_loop()
    cap = AudioCapture(cfg=VadCfg(), chunk_queue=q, loop=loop)
    cap.start()
    print('Speak into your mic for ~5 seconds, then wait…')
    try:
        async def drain():
            while True:
                chunk = await q.get()
                print(f'got speech chunk: {len(chunk.pcm)} samples ({len(chunk.pcm)/16000:.2f}s)')
        task = asyncio.create_task(drain())
        await asyncio.sleep(10)
        task.cancel()
    finally:
        cap.stop()

asyncio.run(main())
"
```
Expected: After speaking, at least one line like `got speech chunk: 32000 samples (2.00s)` appears. If silero-vad model download fails, check `~/.cache/torch/hub/` permissions. If sounddevice says "Default input device unavailable," check macOS microphone permissions in System Settings → Privacy.

- [ ] **Step 3: Commit**

```bash
git add voice_chat/audio_capture.py
git commit -m "feat(audio_capture): silero-vad-based mic capture producing speech chunks"
```

---

## Task 11: Transcriber (faster-whisper)

**Files:**
- Create: `/Users/randomblueberries/workspace/voice-chat/voice_chat/transcriber.py`

- [ ] **Step 1: Implement `voice_chat/transcriber.py`**

```python
"""faster-whisper wrapper.

Consumes AudioChunks from one asyncio queue, produces TranscribedSegments
on another. Inference runs in a thread pool to avoid blocking the event loop.
"""
from __future__ import annotations

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor

from voice_chat.audio_capture import AudioChunk, SAMPLE_RATE
from voice_chat.config import WhisperCfg
from voice_chat.state import TranscribedSegment

log = logging.getLogger(__name__)


class Transcriber:
    def __init__(
        self,
        cfg: WhisperCfg,
        chunk_queue: asyncio.Queue,
        text_queue: asyncio.Queue,
        cpu_pool: ThreadPoolExecutor,
    ) -> None:
        self.cfg = cfg
        self.chunk_queue = chunk_queue
        self.text_queue = text_queue
        self.cpu_pool = cpu_pool
        self._model = None
        self._running = False
        self._stream_clock: float = 0.0

    def _load_model(self):
        from faster_whisper import WhisperModel
        device = self.cfg.device
        if device == "auto":
            # faster-whisper auto on Apple Silicon: use "cpu" with int8 compute type
            # (it doesn't currently support MPS well)
            device = "cpu"
        self._model = WhisperModel(
            self.cfg.model,
            device=device,
            compute_type="int8",
        )

    async def run(self) -> None:
        """Consume loop. Runs until cancelled."""
        if self._model is None:
            log.info("loading faster-whisper model %s", self.cfg.model)
            await asyncio.get_running_loop().run_in_executor(
                self.cpu_pool, self._load_model
            )
            log.info("faster-whisper model ready")

        self._running = True
        while self._running:
            chunk: AudioChunk = await self.chunk_queue.get()
            try:
                segment = await asyncio.get_running_loop().run_in_executor(
                    self.cpu_pool, self._transcribe, chunk
                )
                if segment is not None and segment.text.strip():
                    await self.text_queue.put(segment)
            except Exception as e:
                log.warning("transcription failed: %s", e)
                continue

    def stop(self) -> None:
        self._running = False

    def _transcribe(self, chunk: AudioChunk) -> TranscribedSegment | None:
        """Run faster-whisper on a chunk. Returns a TranscribedSegment."""
        import numpy as np

        # faster-whisper wants float32 in [-1, 1]
        audio_f32 = chunk.pcm.astype(np.float32) / 32768.0
        duration = len(audio_f32) / SAMPLE_RATE

        segments, _info = self._model.transcribe(
            audio_f32,
            language=self.cfg.language,
            beam_size=1,
            vad_filter=False,  # we already VAD'd upstream
        )
        texts = [s.text for s in segments]
        combined = " ".join(t.strip() for t in texts).strip()
        if not combined:
            return None

        start = self._stream_clock
        end = start + duration
        self._stream_clock = end
        return TranscribedSegment(text=combined, start=start, end=end)
```

- [ ] **Step 2: Manual smoke test**

```bash
cd /Users/randomblueberries/workspace/voice-chat
uv run python -c "
import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor

logging.basicConfig(level=logging.INFO)

from voice_chat.audio_capture import AudioCapture
from voice_chat.transcriber import Transcriber
from voice_chat.config import VadCfg, WhisperCfg

async def main():
    audio_q = asyncio.Queue()
    text_q = asyncio.Queue()
    pool = ThreadPoolExecutor(max_workers=2)
    loop = asyncio.get_running_loop()

    cap = AudioCapture(cfg=VadCfg(), chunk_queue=audio_q, loop=loop)
    # Use a small model for smoke test speed
    transcriber = Transcriber(
        cfg=WhisperCfg(model='small.en', device='auto', language='en'),
        chunk_queue=audio_q,
        text_queue=text_q,
        cpu_pool=pool,
    )

    cap.start()
    trans_task = asyncio.create_task(transcriber.run())

    print('Say something. You have 20 seconds.')
    try:
        async def show():
            while True:
                seg = await text_q.get()
                print(f'[{seg.start:.1f}-{seg.end:.1f}] {seg.text}')
        show_task = asyncio.create_task(show())
        await asyncio.sleep(20)
        show_task.cancel()
    finally:
        cap.stop()
        trans_task.cancel()

asyncio.run(main())
"
```
Expected: after you speak, one or more `[0.0-2.1] hello this is a test` lines print. Small model means model download ~250MB on first run.

- [ ] **Step 3: Commit**

```bash
git add voice_chat/transcriber.py
git commit -m "feat(transcriber): faster-whisper wrapper with thread-pool offload"
```

---

## Task 12: TTS player with Kokoro + say fallback

**Files:**
- Create: `/Users/randomblueberries/workspace/voice-chat/voice_chat/tts_player.py`

- [ ] **Step 1: Implement `voice_chat/tts_player.py`**

```python
"""Kokoro TTS + sounddevice playback, cancelable.

Synthesis runs in a thread pool. Playback uses sounddevice.OutputStream
with an explicit buffer so we can abort cleanly on interruption.

Falls back to macOS `say` command if Kokoro fails to import or synthesize.
"""
from __future__ import annotations

import asyncio
import logging
import shutil
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import sounddevice as sd

from voice_chat.config import TtsCfg

log = logging.getLogger(__name__)


class TtsPlayer:
    """Narration synthesizer + player, cancel-safe."""

    def __init__(self, cfg: TtsCfg, cpu_pool: ThreadPoolExecutor) -> None:
        self.cfg = cfg
        self.cpu_pool = cpu_pool
        self._kokoro = None
        self._kokoro_available = False
        self._try_load_kokoro()
        self._current_stream: sd.OutputStream | None = None

    def _try_load_kokoro(self) -> None:
        if self.cfg.engine != "kokoro":
            return
        try:
            from kokoro_onnx import Kokoro
            # Kokoro-onnx needs a model and voices file
            # Users download them; we search common locations
            import os
            search_dirs = [
                os.path.expanduser("~/.cache/kokoro-onnx"),
                os.path.expanduser("~/models/kokoro"),
                "./models",
            ]
            model_path = None
            voices_path = None
            for d in search_dirs:
                if os.path.isdir(d):
                    for f in os.listdir(d):
                        if f.endswith(".onnx") and "kokoro" in f:
                            model_path = os.path.join(d, f)
                        if f.endswith(".bin") and "voices" in f:
                            voices_path = os.path.join(d, f)
            if model_path and voices_path:
                self._kokoro = Kokoro(model_path, voices_path)
                self._kokoro_available = True
                log.info("kokoro-onnx loaded from %s", model_path)
            else:
                log.warning(
                    "kokoro model/voices not found in %s — falling back to macOS 'say'. "
                    "Download kokoro-v*.onnx and voices-v*.bin to ~/.cache/kokoro-onnx/",
                    search_dirs,
                )
        except Exception as e:
            log.warning("failed to load kokoro-onnx (%s); falling back to macOS 'say'", e)

    async def speak(self, text: str) -> None:
        """Synthesize `text` and play it through default output.

        Raises asyncio.CancelledError cleanly if interrupted — stops the
        output stream and drops unplayed audio.
        """
        text = text.strip()
        if not text:
            return

        if self._kokoro_available:
            try:
                await self._speak_kokoro(text)
                return
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("kokoro synthesis failed (%s); falling back to 'say' for this turn", e)

        await self._speak_say(text)

    async def _speak_kokoro(self, text: str) -> None:
        loop = asyncio.get_running_loop()

        def synth() -> tuple[np.ndarray, int]:
            samples, sr = self._kokoro.create(
                text, voice=self.cfg.voice, speed=self.cfg.speed, lang="en-us"
            )
            return samples.astype(np.float32), int(sr)

        samples, sample_rate = await loop.run_in_executor(self.cpu_pool, synth)

        # Play via OutputStream so we can abort cleanly
        await self._play_numpy(samples, sample_rate)

    async def _play_numpy(self, samples: np.ndarray, sample_rate: int) -> None:
        """Play a numpy array through the default output device, cancel-safe."""
        loop = asyncio.get_running_loop()
        finished = asyncio.Event()
        idx = 0
        blocksize = 1024

        def callback(outdata, frames, time_info, status):
            nonlocal idx
            if status:
                log.debug("playback status: %s", status)
            end = idx + frames
            out = samples[idx:end]
            if len(out) < frames:
                outdata[:len(out), 0] = out
                outdata[len(out):, 0] = 0
                idx = len(samples)
                loop.call_soon_threadsafe(finished.set)
                raise sd.CallbackStop
            else:
                outdata[:, 0] = out
                idx = end

        stream = sd.OutputStream(
            samplerate=sample_rate,
            channels=1,
            dtype="float32",
            blocksize=blocksize,
            callback=callback,
        )
        self._current_stream = stream
        try:
            stream.start()
            try:
                await finished.wait()
            except asyncio.CancelledError:
                stream.abort()
                raise
        finally:
            if stream.active:
                stream.stop()
            stream.close()
            self._current_stream = None

    async def _speak_say(self, text: str) -> None:
        """Fallback: use macOS `say` command."""
        if not shutil.which("say"):
            log.error("no TTS engine available: kokoro failed and `say` not found")
            return

        proc = await asyncio.create_subprocess_exec(
            "say",
            "-r",
            str(int(180 * self.cfg.speed)),  # base rate 180 wpm * speed multiplier
            text,
        )
        try:
            await proc.wait()
        except asyncio.CancelledError:
            proc.kill()
            await proc.wait()
            raise
```

- [ ] **Step 2: Manual smoke test**

```bash
cd /Users/randomblueberries/workspace/voice-chat
uv run python -c "
import asyncio
from concurrent.futures import ThreadPoolExecutor
import logging
logging.basicConfig(level=logging.INFO)

from voice_chat.tts_player import TtsPlayer
from voice_chat.config import TtsCfg

async def main():
    pool = ThreadPoolExecutor(max_workers=2)
    player = TtsPlayer(cfg=TtsCfg(), cpu_pool=pool)
    await player.speak('Hello, this is a test of the voice chat TTS system. Testing cancellation next.')

    # Test cancellation
    task = asyncio.create_task(player.speak('This is a long message that I will cancel halfway through so we can verify that interruption works cleanly without leaving audio playing in the background.'))
    await asyncio.sleep(1.5)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        print('cancelled cleanly')

asyncio.run(main())
"
```
Expected: you hear the first line in full, then hear the second line cut off mid-sentence after ~1.5s. If Kokoro model isn't installed, you'll hear macOS `say` voice instead (still works).

- [ ] **Step 3: Commit**

```bash
git add voice_chat/tts_player.py
git commit -m "feat(tts_player): Kokoro TTS with sounddevice playback and cancelation; say fallback"
```

---

## Task 13: Wire everything together in main.py

**Files:**
- Create: `/Users/randomblueberries/workspace/voice-chat/voice_chat/main.py`

- [ ] **Step 1: Implement `voice_chat/main.py`**

```python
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
from voice_chat.claude_runner import ClaudeError, ClaudeResponse, ClaudeRunner, ClaudeTimeout
from voice_chat.config import Config, load_config
from voice_chat.keyword_watcher import KeywordHit, KeywordKind, KeywordWatcher
from voice_chat.response_parser import parse as parse_response
from voice_chat.session_manager import SessionManager, SessionNotFound
from voice_chat.state import (
    ConversationState,
    Event,
    State,
    TranscribedSegment,
)
from voice_chat.transcriber import Transcriber
from voice_chat.tts_player import TtsPlayer
from voice_chat.ui import UI

log = logging.getLogger(__name__)


def setup_logging(cfg: Config, verbose: bool) -> None:
    level = logging.DEBUG if verbose else getattr(logging, cfg.logging.level.upper(), logging.INFO)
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
    root.addHandler(handler)
    # Keep stdout quiet; the rich UI owns the terminal
    root.addHandler(logging.NullHandler())


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="voice-chat",
        description="Voice interface for Claude Code Socratic sessions.",
    )
    p.add_argument("session_arg", nargs="?", help="Session UUID or search term (default: use pointer)")
    p.add_argument("--list", action="store_true", help="List 10 recent sessions and exit")
    p.add_argument("--verbose", "-v", action="store_true", help="Debug logging")
    p.add_argument("--version", action="version", version=f"voice-chat {__version__}")
    return p.parse_args()


def read_system_prompt(path_str: str) -> str:
    path = Path(path_str)
    if not path.is_absolute():
        # Resolve relative to project root (pyproject.toml location)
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
    ) -> None:
        self.ui = ui
        self.kw = keyword_watcher
        self.claude = claude_runner
        self.tts = tts_player
        self.text_queue = text_queue
        self.cpu_pool = cpu_pool
        self.conv = ConversationState(session_id=claude_runner.session_id)

    async def run(self) -> None:
        """Main consume loop: pull transcribed segments, check keywords,
        drive the state machine."""
        self.ui.set_state(State.IDLE)
        while True:
            seg: TranscribedSegment = await self.text_queue.get()
            async with self.conv.lock:
                # Any arriving segment means user is speaking
                if self.conv.state == State.IDLE:
                    self.conv.state = State.LISTENING
                    self.ui.set_state(State.LISTENING)

                self.conv.transcript_buffer.append(seg)
                self._render_user_draft()

                hit = self.kw.check(self.conv.transcript_buffer)
                if hit is None:
                    continue

                if hit.kind == KeywordKind.INTERRUPT:
                    await self._handle_interrupt(hit)
                elif hit.kind == KeywordKind.COMMIT:
                    await self._handle_commit(hit)

    def _render_user_draft(self) -> None:
        joined = " ".join(s.text for s in self.conv.transcript_buffer).strip()
        self.ui.update_user_draft(joined)

    async def _handle_commit(self, hit: KeywordHit) -> None:
        # Strip trigger words from buffer
        cleaned = self.kw.strip_phrase(self.conv.transcript_buffer, hit)
        user_text = " ".join(s.text for s in cleaned).strip()
        self.conv.transcript_buffer = []
        self.ui.commit_user_turn(user_text)

        if not user_text:
            self.conv.state = State.IDLE
            self.ui.set_state(State.IDLE)
            return

        self.conv.state = State.SENDING
        self.ui.set_state(State.SENDING)

        try:
            response: ClaudeResponse = await self.claude.send(user_text)
        except ClaudeTimeout as e:
            log.error("claude timeout: %s", e)
            self.ui.show_error(f"Claude timed out. Try again.")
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

        tts_task = asyncio.create_task(self.tts.speak(parsed.narration))
        self.conv.tts_task = tts_task

        try:
            await tts_task
        except asyncio.CancelledError:
            log.info("tts cancelled (barge-in)")
        finally:
            self.conv.tts_task = None
            self.conv.state = State.IDLE
            self.ui.set_state(State.IDLE)
            self.ui.clear_error()

    async def _handle_interrupt(self, hit: KeywordHit) -> None:
        # Strip the interrupt phrase from the buffer and cancel TTS
        cleaned = self.kw.strip_phrase(self.conv.transcript_buffer, hit)
        self.conv.transcript_buffer = cleaned  # keep anything said before "tiger stop"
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
        print(f"Most recent sessions:")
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
        loop.add_signal_handler(sig, on_signal)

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
```

- [ ] **Step 2: Smoke test — `--list` with real Claude Code sessions**

```bash
cd /Users/randomblueberries/workspace/voice-chat
uv run voice-chat --list
```
Expected: prints a numbered list of up to 10 recent Claude Code sessions with UUIDs and first-message previews.

- [ ] **Step 3: Smoke test — `--help`**

```bash
uv run voice-chat --help
```
Expected: argparse help output. No exceptions.

- [ ] **Step 4: Run the full test suite**

```bash
uv run pytest -v
```
Expected: all unit tests pass (state, config, keyword_watcher, response_parser, session_manager, claude_runner).

- [ ] **Step 5: Commit**

```bash
git add voice_chat/main.py
git commit -m "feat(main): wire audio→transcriber→state machine→claude→tts loop"
```

---

## Task 14: README and end-to-end verification

**Files:**
- Create: `/Users/randomblueberries/workspace/voice-chat/README.md`

- [ ] **Step 1: Write README**

Create `README.md`:
````markdown
# voice-chat

A terminal voice interface for Claude Code. Speak your thoughts to an existing Claude Code conversation; hear Claude's responses through text-to-speech. Designed for slow-paced Socratic learning where you think before you speak.

## What this is

- Wraps `claude -p --resume SESSION_ID` as a subprocess per turn
- Uses your existing Claude Pro/Max subscription auth (no API key)
- Whisper STT for voice input, Kokoro TTS for voice output
- Verbal trigger keyword ("tiger go") to end your turn
- Verbal interrupt keyword ("tiger stop") to cut Claude mid-response
- Shows live transcripts and extracted code blocks in a rich terminal UI

## Why it exists

Typing hurts your hands. Reading hurts your eyes. You're doing Socratic learning with Claude Code and you want to slow down, think, and speak your thoughts without a keyboard.

## Requirements

- macOS (Apple Silicon recommended)
- Python 3.11+
- `uv` (`brew install uv`)
- `claude` CLI installed and authenticated with your Claude Pro/Max subscription
- A working microphone and speakers

## Install

```bash
git clone <repo>
cd voice-chat
uv venv
uv pip install -e .
```

### Kokoro TTS model (optional but recommended)

Without Kokoro, the tool falls back to macOS `say`. To use Kokoro:

```bash
mkdir -p ~/.cache/kokoro-onnx
cd ~/.cache/kokoro-onnx
# Download the ONNX model + voices bundle (check kokoro-onnx releases)
# Typical files: kokoro-v0_19.onnx and voices-v1_0.bin
```

### Whisper model

The first run downloads `large-v3` (~3GB) automatically to `~/.cache/huggingface/`. For faster startup / less RAM, set `[whisper] model = "small.en"` in `~/.config/voice-chat/config.toml` — less accurate but ~250MB.

## Configure

Create `~/.config/voice-chat/config.toml` (or let the tool use defaults):

```toml
[triggers]
commit = "tiger go"
interrupt = "tiger stop"
fuzzy_max_edits = 2

[whisper]
model = "large-v3"

[tts]
engine = "kokoro"
voice = "af_bella"

[claude]
model = "sonnet"
```

See `voice_chat/config.py` for all keys.

## Use

```bash
# List recent Claude Code sessions
voice-chat --list

# Resume a session by UUID
voice-chat <uuid>

# Resume a session by search term (matches first user message)
voice-chat airflow

# Resume the last session you used with voice-chat
voice-chat
```

Then:

1. The tool starts and shows a rich terminal UI with state "IDLE".
2. Speak your turn — you can pause, think, restart sentences, as long as you want.
3. Say "tiger go" — your transcribed turn gets sent to Claude.
4. Claude responds; the tool speaks it via TTS. Code blocks appear in the terminal.
5. Say "tiger stop" to cut Claude off mid-response.
6. Ctrl+C to exit.

## Troubleshooting

- **"mic permission denied"** — System Settings → Privacy & Security → Microphone → enable Terminal (or your shell).
- **"silero-vad download failed"** — check `~/.cache/torch/hub/` is writable.
- **"claude subprocess failed"** — run `claude --version` and `claude -p "test"` to verify the CLI works standalone.
- **"kokoro model not found"** — falls back to `say` automatically; download models to `~/.cache/kokoro-onnx/` to enable.
- **Whisper mishears the trigger** — adjust `[triggers] fuzzy_max_edits` (try 3 or 4), or change the trigger phrase.

## Architecture

One Python process, asyncio event loop, three cooperating async tasks:

1. **Audio capture** — sounddevice → silero-VAD → speech chunks
2. **Transcriber** — faster-whisper in a thread pool → text segments
3. **State machine** — keyword watching, `claude -p` subprocess, TTS playback

See `docs/superpowers/specs/2026-04-11-voice-chat-design.md` for the full design.

## License

Private project, not yet licensed for redistribution.
````

- [ ] **Step 2: End-to-end manual test**

With your microphone ready:

```bash
cd /Users/randomblueberries/workspace/voice-chat
uv run voice-chat --list
# Pick any real session UUID from the list

uv run voice-chat <chosen-uuid>
```

Test script:
1. Wait for "voice-chat ready" and the rich UI to appear.
2. Say "hello, can you hear me" — watch it appear in the live transcript.
3. Say "tiger go" — watch state transition to SENDING, then SPEAKING.
4. Listen for Claude's response.
5. Say "tiger stop" during the response — Claude should cut off within ~300ms.
6. Say "I changed my mind, go ahead" then "tiger go" — new turn sends.
7. Ctrl+C to exit cleanly.

**Expected:** all six steps work. If any step fails, check `~/.local/share/voice-chat/voice-chat.log` for stack traces.

- [ ] **Step 3: Commit README**

```bash
git add README.md
git commit -m "docs: README with install/configure/use/troubleshoot"
```

- [ ] **Step 4: Final full test run**

```bash
uv run pytest -v
```
Expected: all tests pass.

- [ ] **Step 5: Final commit of any fixups**

```bash
git status
# If anything modified during E2E debugging, commit it here
```

---

## Self-review

After writing all tasks, verify:

1. **Spec coverage** — every decision in the spec maps to a task:
   - Subprocess-per-turn architecture → Task 8 (ClaudeRunner)
   - Verbal trigger keyword with fuzzy match → Tasks 4, 5
   - Barge-in with interrupt keyword → Tasks 4, 5 (detection) + Task 13 (handling)
   - Minimal system prompt, trust Claude → Task 1 (voice_mode.txt)
   - Session pointer + CLI arg → Task 7
   - Code block extraction → Task 6
   - Terminal CLI with live transcripts → Task 9
   - State machine with 5 states → Tasks 2, 13
   - Error handling table → Task 13 (main.py handles each in _handle_commit) + Task 8 (ClaudeRunner parses usage-limit errors)
   - Config file with defaults → Task 3
   - All 11 modules → Tasks 2, 3, 4, 6, 7, 8, 9, 10, 11, 12, 13
   - Testing strategy → Tasks 2, 3, 4, 5, 6, 7, 8

2. **Placeholder scan** — no TBD/TODO markers in any task.

3. **Type consistency** — method names are consistent:
   - `KeywordWatcher.check()` used in Tasks 4, 5, 13 ✓
   - `KeywordWatcher.strip_phrase()` used in Tasks 4, 13 ✓
   - `ClaudeRunner.send()` used in Tasks 8, 13 ✓
   - `TtsPlayer.speak()` used in Tasks 12, 13 ✓
   - `UI.set_state / commit_user_turn / commit_claude_turn / show_code_block / show_error / clear_error` used consistently between Tasks 9 and 13 ✓
   - `SessionManager.resolve / list_recent` used in Tasks 7, 13 ✓
   - `Transcriber.run()` used in Tasks 11, 13 ✓
   - `AudioCapture.start / stop` used in Tasks 10, 13 ✓
   - `TranscribedSegment(text, start, end)` used in Tasks 2, 4, 5, 11 ✓

4. **Scope check** — one focused project, 14 tasks total. Appropriate for one implementation plan.

All checks pass.
