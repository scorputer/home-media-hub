"""Change one setting in config.toml without disturbing the rest of the file.

Used by the GUI's "Change" button next to the clip repo folder.

Why not rewrite the whole file?
-------------------------------
Python can read TOML (``tomllib``) but has no built-in way to write it, and
rewriting the file from the parsed settings would throw away every comment
and blank line you put there. So this module edits the file as text: it
finds the one ``key = value`` line in the right ``[section]`` and replaces
just that line (or adds it if missing). Everything else stays exactly as
it was.

Safety
------
* The new file is checked with :func:`~home_media_hub.config.load_config`
  before it replaces the old one, so a bad edit can never leave you with
  a config file that won't load.
* It is written to ``config.toml.tmp`` first and then renamed over the
  original, so a crash half-way through can't leave a half-written file.
"""

import os
import re
from pathlib import Path

from home_media_hub.config import load_config

# A section header such as "[clips]" (an optional comment may follow).
_SECTION = re.compile(r"^\s*\[\s*([A-Za-z0-9_.-]+)\s*\]\s*(#.*)?$")


def toml_string(value):
    """Write ``value`` as a TOML string, keeping Windows paths readable.

    A literal string (single quotes) keeps backslashes as they are, so
    ``C:\\clips`` is written as ``'C:\\clips'`` rather than with every
    backslash doubled. Literal strings can't hold a single quote, so values
    with one fall back to a normal (escaped) string.

    >>> toml_string(r"C:\\clips")
    "'C:\\\\clips'"
    """
    value = str(value)
    if "'" not in value and "\n" not in value and "\r" not in value:
        return f"'{value}'"
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    escaped = escaped.replace("\n", "\\n").replace("\r", "\\r")
    return f'"{escaped}"'


def set_value(text, section, key, value):
    """Return the TOML ``text`` with ``[section] key = value`` set.

    Replaces the key's line if the section has one, otherwise adds the line
    right after the section header, otherwise adds the section at the end.
    """
    lines = text.splitlines()
    new_line = f"{key} = {toml_string(value)}"
    key_pattern = re.compile(rf"^\s*{re.escape(key)}\s*=")

    header = None
    for number, line in enumerate(lines):
        match = _SECTION.match(line)
        if header is None:
            if match and match.group(1) == section:
                header = number
            continue
        if match:  # Reached the next section without finding the key.
            break
        if key_pattern.match(line):
            lines[number] = new_line
            return "\n".join(lines) + "\n"

    if header is not None:
        lines.insert(header + 1, new_line)
    else:
        if lines and lines[-1].strip():
            lines.append("")
        lines += [f"[{section}]", new_line]
    return "\n".join(lines) + "\n"


def save_setting(config_path, section, key, value):
    """Set ``[section] key = value`` in the config file and return the new config.

    :raises ConfigError: if the edited file would not be a valid config
        (the original file is then left untouched).
    """
    config_path = Path(config_path)
    original = config_path.read_text(encoding="utf-8")
    temporary = config_path.with_name(config_path.name + ".tmp")
    temporary.write_text(set_value(original, section, key, value), encoding="utf-8")
    try:
        config = load_config(temporary)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    os.replace(temporary, config_path)  # Swap in the new file in one step.
    return config
