"""Tests for changing one setting in config.toml while keeping the rest."""

import tomllib

import pytest

from home_media_hub.config import ConfigError
from home_media_hub.config_file import save_setting, set_value, toml_string

BASE = """# My home media hub settings
[arlo]
username = "u@example.com"  # sign-in email

[clips]
# where clips go
repo = 'C:\\old'
stick = 'C:\\test1'

[web]
port = 8080
"""


@pytest.mark.parametrize("value, written", [
    (r"C:\clips", r"'C:\clips'"),                      # backslashes kept readable
    (r"\\router\usb\Arlo", r"'\\router\usb\Arlo'"),
    ("D:\\Bob's clips", '"D:\\\\Bob\'s clips"'),     # a quote needs a normal string
])
def test_toml_string_round_trips(value, written):
    assert toml_string(value) == written
    assert tomllib.loads(f"x = {toml_string(value)}")["x"] == value


def test_toml_string_escapes_newlines_and_double_quotes():
    value = 'odd "name"\nwith \'quote\''
    assert tomllib.loads(f"x = {toml_string(value)}")["x"] == value


def test_existing_key_is_replaced_and_everything_else_kept():
    text = set_value(BASE, "clips", "repo", r"D:\new")
    assert "repo = 'D:\\new'" in text
    assert "C:\\old" not in text
    # Comments, other keys and other sections are untouched.
    assert text.replace("repo = 'D:\\new'", "repo = 'C:\\old'") == BASE


def test_missing_key_is_added_under_its_section():
    text = set_value(BASE, "web", "host", "0.0.0.0")
    assert tomllib.loads(text)["web"] == {"host": "0.0.0.0", "port": 8080}
    assert text.index("host =") > text.index("[web]")


def test_key_in_a_later_section_is_not_mistaken_for_ours():
    text = "[clips]\nstick = 'a'\n\n[other]\nrepo = 'keep me'\n"
    result = tomllib.loads(set_value(text, "clips", "repo", "new"))
    assert result == {"clips": {"stick": "a", "repo": "new"}, "other": {"repo": "keep me"}}


def test_missing_section_is_added_at_the_end():
    text = set_value('[arlo]\nusername = "u"\n', "clips", "repo", r"C:\clips")
    assert text.endswith("\n\n[clips]\nrepo = 'C:\\clips'\n")
    assert tomllib.loads(text)["clips"] == {"repo": r"C:\clips"}


def test_section_header_with_a_comment_is_recognised():
    text = set_value("[clips]  # clip folders\nrepo = 'a'\n", "clips", "repo", "b")
    assert tomllib.loads(text)["clips"]["repo"] == "b"


def test_save_setting_writes_file_and_returns_new_config(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(BASE, encoding="utf-8")
    config = save_setting(path, "clips", "repo", str(tmp_path / "new repo"))
    assert config.clips.repo == tmp_path / "new repo"
    assert "# where clips go" in path.read_text(encoding="utf-8")
    assert not (tmp_path / "config.toml.tmp").exists()


def test_save_setting_leaves_the_file_alone_if_the_result_is_invalid(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(BASE, encoding="utf-8")
    with pytest.raises(ConfigError):
        save_setting(path, "web", "port", "not a number")  # becomes a string: invalid
    assert path.read_text(encoding="utf-8") == BASE
    assert not (tmp_path / "config.toml.tmp").exists()
