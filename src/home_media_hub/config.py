"""Load and validate the TOML configuration file.

Secrets are never read from the file: the Arlo and IMAP passwords come from
environment variables so the config file is safe to back up or share.

Beginner notes:
    * TOML is a simple "key = value" settings format. Python 3.11+ can read
      it with the built-in ``tomllib`` module, so no extra install is needed.
    * Every value is checked here, once, at start-up. That way a typo in the
      config produces a clear message straight away instead of a confusing
      crash later on.
    * ``env`` is passed in (rather than reading ``os.environ`` directly) so
      tests can supply fake environment variables.
"""

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ARLO_PASSWORD_ENV = "HMH_ARLO_PASSWORD"
TFA_PASSWORD_ENV = "HMH_TFA_PASSWORD"
DEFAULT_DATA_DIR = "~/.home-media-hub"
DEFAULT_CONFIG_PATH = Path(DEFAULT_DATA_DIR).expanduser() / "config.toml"

_TFA_SOURCES = ("console", "imap")
_TFA_TYPES = ("email", "sms")


class ConfigError(Exception):
    """Raised when the configuration is missing or invalid."""


@dataclass(frozen=True)
class ArloSettings:
    """Account and two-factor settings for Arlo."""

    username: str
    # ``repr=False`` keeps secrets out of printed objects, logs and tracebacks.
    password: str | None = field(default=None, repr=False)
    tfa_source: str = "console"
    tfa_type: str = "email"
    tfa_host: str | None = None
    tfa_username: str | None = None
    tfa_password: str | None = field(default=None, repr=False)
    # True turns off the hidden-character check on the password (see
    # credentials.py) for the rare password that really contains one.
    skip_password_check: bool = False


@dataclass(frozen=True)
class Thresholds:
    """Levels at which health issues are raised."""

    battery_warning: int = 30
    battery_critical: int = 15
    signal_warning: int = 2
    # Warn when a battery is expected to run out within this many days.
    # 0 turns the warning off.
    days_left_warning: int = 3


@dataclass(frozen=True)
class ClipSettings:
    """Where Arlo video clips are copied from and to.

    ``repo`` is the clip repository: one flat folder that all clips are
    copied into, and that the GUI indexes and searches. It can also be set
    from the GUI's "Change" button.

    ``stick`` (optional) is the hub's ``Arlo`` folder on its USB stick,
    wherever it can be reached (e.g. the router's USB share). It is the
    folder ``hmh import-clips`` reads by default and the one the GUI's
    import dialog suggests. It is only ever read, never changed.
    """

    stick: Path | None = None
    repo: Path | None = None

    @property
    def configured(self):
        """True when the repo folder is set (the stick folder is optional)."""
        return self.repo is not None


@dataclass(frozen=True)
class WebSettings:
    """Where the browser GUI (``hmh web``) listens."""

    # 127.0.0.1 means "this PC only". See docs before changing it.
    host: str = "127.0.0.1"
    port: int = 8080


@dataclass(frozen=True)
class Config:
    """The complete, validated application configuration."""

    arlo: ArloSettings
    thresholds: Thresholds
    data_dir: Path
    # ``default_factory`` gives each Config its own default settings object.
    clips: ClipSettings = field(default_factory=ClipSettings)
    web: WebSettings = field(default_factory=WebSettings)

    @property
    def history_path(self):
        """Path of the SQLite history database."""
        return self.data_dir / "history.sqlite3"

    @property
    def arlo_state_dir(self):
        """Directory pyaarlo uses for its session cache."""
        return self.data_dir / "arlo-session"


def load_config(path=None, env=None):
    """Read, validate and return the configuration.

    :param path: Config file path. Defaults to ``~/.home-media-hub/config.toml``.
    :param env: Mapping used for environment variables (defaults to ``os.environ``).
    :raises ConfigError: if the file is missing, unreadable or invalid.
    """
    path = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    env = os.environ if env is None else env
    try:
        with open(path, "rb") as handle:
            raw = tomllib.load(handle)
    except FileNotFoundError:
        raise ConfigError(
            f"Config file not found: {path}. Copy config.example.toml there to start."
        ) from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Config file {path} is not valid TOML: {exc}") from None
    return parse_config(raw, env)


def parse_config(raw, env):
    """Validate an already-parsed TOML mapping and build a :class:`Config`."""
    arlo = _parse_arlo(_section(raw, "arlo", required=True), env)
    thresholds = _parse_thresholds(_section(raw, "thresholds"))
    storage = _section(raw, "storage")
    data_dir = Path(_optional_str(storage, "data_dir") or DEFAULT_DATA_DIR).expanduser()
    return Config(
        arlo=arlo,
        thresholds=thresholds,
        data_dir=data_dir,
        clips=_parse_clips(_section(raw, "clips")),
        web=_parse_web(_section(raw, "web")),
    )


def is_inside(inner, outer):
    """True if folder ``inner`` is ``outer`` or somewhere beneath it.

    Works on the text of the paths only (no disk or network access), so a
    share that is temporarily offline doesn't stop the config loading.
    """
    inner = os.path.normcase(os.path.abspath(inner))
    outer = os.path.normcase(os.path.abspath(outer))
    return inner == outer or inner.startswith(outer.rstrip("\\/") + os.sep)


def _parse_clips(section):
    """Build :class:`ClipSettings`, checking the two folders make sense together."""
    for old_key in ("source", "destination"):
        if old_key in section:
            # Renamed during 0.3.0 development; say so instead of ignoring it.
            raise ConfigError(
                f"[clips] '{old_key}' has been renamed: use 'stick' and 'repo'."
            )
    stick = _optional_str(section, "stick")
    repo = _optional_str(section, "repo")
    if repo is None:
        if stick is not None:
            raise ConfigError("[clips] 'stick' needs a 'repo' to copy clips into.")
        return ClipSettings()
    if stick is None:
        return ClipSettings(repo=Path(repo))
    # Copying a folder into itself (or the other way round) would import the
    # same clips over and over, so refuse it up front.
    if is_inside(repo, stick) or is_inside(stick, repo):
        raise ConfigError("[clips] 'stick' and 'repo' must be separate folders.")
    return ClipSettings(stick=Path(stick), repo=Path(repo))


def _parse_web(section):
    """Build :class:`WebSettings`."""
    defaults = WebSettings()
    host = _optional_str(section, "host") or defaults.host
    port = _int_in_range(section, "port", defaults.port, 1, 65535)
    return WebSettings(host=host, port=port)


def _section(raw, name, required=False):
    """Return the ``[name]`` table from the config, or ``{}`` if optional and absent."""
    value = raw.get(name)
    if value is None:
        if required:
            raise ConfigError(f"Missing required [{name}] section.")
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"[{name}] must be a table.")
    return value


def _optional_str(section, key):
    """Return a trimmed string setting, ``None`` if missing, or raise if blank/not text."""
    value = section.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"'{key}' must be a non-empty string.")
    return value.strip()


def _choice(section, key, choices, default):
    """Return a setting that must be one of ``choices`` (case-insensitive)."""
    value = (_optional_str(section, key) or default).lower()
    if value not in choices:
        raise ConfigError(f"'{key}' must be one of {', '.join(choices)} (got '{value}').")
    return value


def _parse_arlo(section, env):
    username = _optional_str(section, "username")
    if username is None:
        raise ConfigError("[arlo] 'username' is required.")
    tfa_source = _choice(section, "tfa_source", _TFA_SOURCES, "console")
    tfa_type = _choice(section, "tfa_type", _TFA_TYPES, "email")
    tfa_host = _optional_str(section, "tfa_host")
    tfa_username = _optional_str(section, "tfa_username")
    if tfa_source == "imap":
        if tfa_type != "email":
            raise ConfigError("tfa_source 'imap' requires tfa_type 'email'.")
        if tfa_host is None or tfa_username is None:
            raise ConfigError("tfa_source 'imap' requires 'tfa_host' and 'tfa_username'.")
    return ArloSettings(
        username=username,
        # ``or None`` turns an empty variable ("") into None, i.e. "not set".
        # A missing password is allowed here because ``hmh history`` does not
        # need one; the Arlo adapter checks for it before signing in.
        password=env.get(ARLO_PASSWORD_ENV) or None,
        tfa_source=tfa_source,
        tfa_type=tfa_type,
        tfa_host=tfa_host,
        tfa_username=tfa_username,
        tfa_password=env.get(TFA_PASSWORD_ENV) or None,
        skip_password_check=_bool(section, "skip_password_check", False),
    )


def _bool(section, key, default):
    """Return a true/false setting (TOML ``true``/``false``, not text)."""
    value = section.get(key, default)
    if not isinstance(value, bool):
        raise ConfigError(f"'{key}' must be true or false.")
    return value


def _int_in_range(section, key, default, low, high):
    """Return a whole-number setting between ``low`` and ``high`` inclusive."""
    value = section.get(key, default)
    # bool is a subclass of int; reject it explicitly.
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"'{key}' must be a whole number.")
    if not low <= value <= high:
        raise ConfigError(f"'{key}' must be between {low} and {high} (got {value}).")
    return value


def _parse_thresholds(section):
    """Build :class:`Thresholds`, using the defaults for anything not set."""
    defaults = Thresholds()
    warning = _int_in_range(section, "battery_warning", defaults.battery_warning, 0, 100)
    critical = _int_in_range(section, "battery_critical", defaults.battery_critical, 0, 100)
    signal = _int_in_range(section, "signal_warning", defaults.signal_warning, 0, 5)
    days_left = _int_in_range(section, "days_left_warning", defaults.days_left_warning, 0, 365)
    if critical > warning:
        raise ConfigError("'battery_critical' must not be higher than 'battery_warning'.")
    return Thresholds(
        battery_warning=warning,
        battery_critical=critical,
        signal_warning=signal,
        days_left_warning=days_left,
    )
