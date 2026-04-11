import tomllib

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
    custom.write_text('[triggers]\ncommit = "hey claude"\n')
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
