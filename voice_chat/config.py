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
backend = "faster-whisper"
mlx_model = "mlx-community/whisper-medium.en-mlx-4bit"

[vad]
aggressiveness = 2
min_speech_ms = 250
min_silence_ms = 500

[tts]
engine = "kokoro"
voice = "af_bella"
speed = 1.0

[claude]
model = "opus"
append_system_prompt_file = "prompts/voice_mode.txt"
# When to inject the voice-mode system prompt append:
#   "always"     — pass --append-system-prompt on every turn. Simple but
#                  can constrain deeper models (like Opus) by re-instructing
#                  them to "not lecture" on every single response.
#   "first_turn" — pass only on the first turn of this voice-chat launch,
#                  then rely on the session history (prior assistant turns
#                  already in voice format) to keep Claude in style.
#                  RECOMMENDED DEFAULT.
#   "never"      — never pass it. Appropriate if the session already has
#                  several turns in voice format so the pattern is set.
append_system_prompt_mode = "first_turn"
timeout_seconds = 120
fork_on_start = false

[session]
pointer_file = "~/.config/voice-chat/current_session"

[ui]
backend = "textual"            # "textual" | "rich-live"
show_live_transcript = true
show_state = true
code_block_style = "terminal"

[logging]
level = "INFO"
file = "~/.local/share/voice-chat/voice-chat.log"

[web]
port = 8765
host = "127.0.0.1"
open_browser = true
"""


@dataclass
class TriggersCfg:
    commit: str = "tiger go"
    interrupt: str = "tiger stop"
    quit: str = "quit session"
    fuzzy_max_edits: int = 2
    # How the user ends a turn:
    #   "trigger"  — they must say the commit phrase (default, original behavior)
    #   "silence"  — auto-commit after `silence_seconds` of no new speech
    #   "both"     — whichever fires first
    # Interrupt always requires the interrupt phrase regardless of mode.
    mode: str = "trigger"
    silence_seconds: float = 15.0


@dataclass
class WhisperCfg:
    model: str = "large-v3"
    device: str = "auto"
    language: str = "en"
    backend: str = "faster-whisper"  # "faster-whisper" | "mlx"
    # Real mlx-community repo naming: use "-4bit" or "-8bit" suffix for
    # quantized models. "-q4" is NOT a valid suffix (the previous default
    # 404'd on every inference call, corrupting the whole loop).
    # Known good: whisper-{tiny,base,small,medium,large}{.en}-mlx,
    #             whisper-*.en-mlx-4bit, whisper-*.en-mlx-8bit.
    mlx_model: str = "mlx-community/whisper-medium.en-mlx-4bit"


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
    model: str = "opus"
    append_system_prompt_file: str = "prompts/voice_mode.txt"
    # "always" | "first_turn" | "never" — see DEFAULT_CONFIG_TOML comment
    append_system_prompt_mode: str = "first_turn"
    timeout_seconds: int = 120
    fork_on_start: bool = False


@dataclass
class SessionCfg:
    pointer_file: str = "~/.config/voice-chat/current_session"


@dataclass
class UiCfg:
    # Which UI backend to use. "textual" is the new full-TUI default with
    # proper scrollback, keyboard shortcuts, etc. "rich-live" is the v1
    # original rich.Live-based UI kept as a fallback.
    backend: str = "textual"
    show_live_transcript: bool = True
    show_state: bool = True
    code_block_style: str = "terminal"


@dataclass
class LoggingCfg:
    level: str = "INFO"
    file: str = "~/.local/share/voice-chat/voice-chat.log"


@dataclass
class WebCfg:
    port: int = 8765
    host: str = "127.0.0.1"
    open_browser: bool = True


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
    web: WebCfg = field(default_factory=WebCfg)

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


def save_config(cfg: Config, path: Path | None = None) -> None:
    """Write the given Config back to a TOML file.

    Preserves the structure of DEFAULT_CONFIG_TOML but with the current
    values. Creates the parent directory if needed. Used by the web UI's
    settings endpoint to persist changes the user makes from the browser.
    """
    if path is None:
        path = Path("~/.config/voice-chat/config.toml").expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)

    # Serialize cfg back to TOML. We don't use tomli_w (avoid adding a dep);
    # emit manually to match the format of DEFAULT_CONFIG_TOML. Only include
    # the sections and keys we actually have dataclasses for; anything else
    # (e.g. future keys the user added) is preserved by doing a merge read.
    lines: list[str] = []

    def _fmt(v):
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, (int, float)):
            return str(v)
        # string — quote and escape
        s = str(v).replace("\\", "\\\\").replace('"', '\\"')
        return f'"{s}"'

    for f in fields(cfg):
        section = getattr(cfg, f.name)
        if not is_dataclass(section):
            continue
        lines.append(f"[{f.name}]")
        for sf in fields(section):
            val = getattr(section, sf.name)
            lines.append(f"{sf.name} = {_fmt(val)}")
        lines.append("")  # blank line between sections

    path.write_text("\n".join(lines))
    log.info("saved config to %s", path)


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
