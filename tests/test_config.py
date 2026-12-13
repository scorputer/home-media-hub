"""Tests for loading and validating the configuration file."""

from pathlib import Path

import pytest

from home_media_hub.config import (
    ARLO_PASSWORD_ENV,
    TFA_PASSWORD_ENV,
    ConfigError,
    load_config,
    parse_config,
)

MINIMAL = {"arlo": {"username": "user@example.com"}}


def write_config(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_minimal_config_uses_defaults():
    config = parse_config(MINIMAL, env={})
    assert config.arlo.username == "user@example.com"
    assert config.arlo.password is None
    assert config.arlo.tfa_source == "console"
    assert config.arlo.tfa_type == "email"
    assert config.thresholds.battery_warning == 30
    assert config.thresholds.battery_critical == 15
    assert config.thresholds.signal_warning == 2
    assert config.data_dir == Path("~/.home-media-hub").expanduser()


def test_passwords_come_from_environment():
    env = {ARLO_PASSWORD_ENV: "arlo-pw", TFA_PASSWORD_ENV: "mail-pw"}
    config = parse_config(MINIMAL, env=env)
    assert config.arlo.password == "arlo-pw"
    assert config.arlo.tfa_password == "mail-pw"


def test_empty_password_variable_counts_as_unset():
    config = parse_config(MINIMAL, env={ARLO_PASSWORD_ENV: ""})
    assert config.arlo.password is None


def test_derived_paths_live_in_data_dir(tmp_path):
    raw = {**MINIMAL, "storage": {"data_dir": str(tmp_path)}}
    config = parse_config(raw, env={})
    assert config.history_path == tmp_path / "history.sqlite3"
    assert config.arlo_state_dir == tmp_path / "arlo-session"


def test_load_config_reads_toml_file(tmp_path):
    path = write_config(tmp_path, """
[arlo]
username = "me@example.com"
tfa_source = "IMAP"
tfa_host = "imap.example.com"
tfa_username = "codes@example.com"

[thresholds]
battery_warning = 40
battery_critical = 10
signal_warning = 1
""")
    config = load_config(path, env={})
    assert config.arlo.tfa_source == "imap"  # Case-insensitive.
    assert config.arlo.tfa_host == "imap.example.com"
    assert config.thresholds.battery_warning == 40
    assert config.thresholds.battery_critical == 10
    assert config.thresholds.signal_warning == 1


def test_missing_file_gives_helpful_error(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "nope.toml", env={})


def test_invalid_toml_is_reported(tmp_path):
    path = write_config(tmp_path, "[arlo\nusername = ")
    with pytest.raises(ConfigError, match="not valid TOML"):
        load_config(path, env={})


@pytest.mark.parametrize("raw, message", [
    ({}, r"Missing required \[arlo\]"),
    ({"arlo": "oops"}, r"\[arlo\] must be a table"),
    ({"arlo": {}}, "'username' is required"),
    ({"arlo": {"username": "   "}}, "non-empty string"),
    ({"arlo": {"username": 42}}, "non-empty string"),
    ({"arlo": {"username": "u", "tfa_source": "carrier-pigeon"}}, "tfa_source"),
    ({"arlo": {"username": "u", "tfa_type": "fax"}}, "tfa_type"),
    ({"arlo": {"username": "u", "tfa_source": "imap"}}, "requires 'tfa_host'"),
    ({"arlo": {"username": "u", "tfa_source": "imap", "tfa_type": "sms",
               "tfa_host": "h", "tfa_username": "x"}}, "requires tfa_type 'email'"),
])
def test_invalid_arlo_settings_are_rejected(raw, message):
    with pytest.raises(ConfigError, match=message):
        parse_config(raw, env={})


@pytest.mark.parametrize("thresholds, message", [
    ({"battery_warning": "30"}, "whole number"),
    ({"battery_warning": True}, "whole number"),
    ({"battery_warning": 101}, "between 0 and 100"),
    ({"battery_critical": -1}, "between 0 and 100"),
    ({"signal_warning": 6}, "between 0 and 5"),
    ({"battery_warning": 10, "battery_critical": 20}, "must not be higher"),
])
def test_invalid_thresholds_are_rejected(thresholds, message):
    raw = {**MINIMAL, "thresholds": thresholds}
    with pytest.raises(ConfigError, match=message):
        parse_config(raw, env={})


def test_storage_section_must_be_a_table():
    with pytest.raises(ConfigError, match=r"\[storage\] must be a table"):
        parse_config({**MINIMAL, "storage": "C:/data"}, env={})


def test_shipped_example_config_is_valid():
    # Guards against the example drifting out of date as settings change.
    example = Path(__file__).resolve().parents[1] / "config.example.toml"
    config = load_config(example, env={})
    assert config.arlo.username == "you@example.com"
    assert config.arlo.tfa_source == "console"


def test_skip_password_check_defaults_to_false_and_can_be_enabled():
    assert parse_config(MINIMAL, env={}).arlo.skip_password_check is False
    raw = {"arlo": {"username": "u@example.com", "skip_password_check": True}}
    assert parse_config(raw, env={}).arlo.skip_password_check is True


def test_skip_password_check_must_be_true_or_false():
    raw = {"arlo": {"username": "u@example.com", "skip_password_check": "yes"}}
    with pytest.raises(ConfigError, match="must be true or false"):
        parse_config(raw, env={})


def test_passwords_are_hidden_when_settings_are_printed():
    env = {ARLO_PASSWORD_ENV: "arlo-pw-123", TFA_PASSWORD_ENV: "mail-pw-456"}
    text = repr(parse_config(MINIMAL, env=env))
    assert "arlo-pw-123" not in text
    assert "mail-pw-456" not in text
    assert "user@example.com" in text  # Non-secret settings still show.


def test_days_left_warning_default_and_range():
    assert parse_config(MINIMAL, env={}).thresholds.days_left_warning == 3
    raw = {**MINIMAL, "thresholds": {"days_left_warning": 0}}
    assert parse_config(raw, env={}).thresholds.days_left_warning == 0
    with pytest.raises(ConfigError, match="between 0 and 365"):
        parse_config({**MINIMAL, "thresholds": {"days_left_warning": 400}}, env={})
