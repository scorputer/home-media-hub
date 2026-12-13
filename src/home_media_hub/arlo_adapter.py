"""The ONLY module in this project that talks to Arlo.

What this module does
---------------------
It signs in to Arlo (the same way the Arlo phone app does) and reads small
*status* values for each device: battery level, charging state, signal
strength and whether the device is online. It then converts them into our
own :class:`~home_media_hub.models.DeviceStatus` objects.

What this module deliberately does NOT do
-----------------------------------------
It never lists, downloads or streams recordings or snapshots. Out of the
box, pyaarlo fetches the recording list and each camera's latest thumbnail
when it connects. We switch both of those off (see ``_StatusOnlyArlo`` and
``_NullMediaLibrary`` below), and a unit test
(``tests/test_no_media_access.py``) fails the build if media features are
ever used anywhere in ``src/``.

Why one "adapter" module?
-------------------------
pyaarlo uses an unofficial Arlo API that can change without notice. By
keeping every pyaarlo call in this one file, a future Arlo change means
fixing one file, and the rest of the project can be tested with fakes.
"""

import importlib
import logging
import time
from contextlib import contextmanager
from pathlib import Path

from home_media_hub.config import ARLO_PASSWORD_ENV, ConfigError
from home_media_hub.credentials import credential_problems
from home_media_hub.models import DeviceKind, DeviceStatus

# pyaarlo reports problems through Python's standard ``logging`` module
# under this logger name. We capture those messages during sign-in (see
# ``_capture_pyaarlo_log``) so we can explain failures in plain English.
_PYAARLO_LOGGER = "pyaarlo"

# Arlo's error code for a rejected email/password combination.
_ARLO_BAD_CREDENTIALS_CODE = "9015"

WRONG_CREDENTIALS_MESSAGE = (
    "Arlo rejected the sign-in (Arlo error 9015, \"Password not correct\").\n"
    "Arlo gives this error for a wrong email address as well as a wrong password.\n"
    "  - Check that 'username' in your config is the exact email you use on arlo.com.\n"
    "  - Run 'hmh check-credentials' to look for hidden characters in the password.\n"
    "  - In PowerShell, set the password inside SINGLE quotes:\n"
    "      $env:HMH_ARLO_PASSWORD = 'your-password'\n"
    "pyaarlo retries a rejected sign-in up to 3 times per run, and repeated failures\n"
    "can lock your Arlo account for a while, so fix the cause before trying again."
)

# Longest pyaarlo message we will quote back to the user.
_MAX_QUOTED_LOG = 300

# After signing in, how long to wait for cameras to report their status,
# and how often to check. See ArloStatusSource._wait_for_child_status.
STATUS_TIMEOUT_SECONDS = 30.0
_STATUS_POLL_SECONDS = 0.5

# pyaarlo's old device-status cache file (see "save_state" below).
_OLD_STATE_CACHE = "aarlo.pickle"

# A device "has reported" once any of these values has arrived.
_STATUS_KEYS = ("batteryLevel", "connectionState", "signalStrength")

# Raw-attribute names that might point at recordings, images or secrets.
# ``raw_attributes()`` drops any key containing one of these words so the
# diagnostic dump never shows media links or tokens.
_SENSITIVE_KEY_WORDS = (
    "url", "image", "video", "snapshot", "thumbnail", "media",
    "token", "presigned", "password", "secret", "auth",
)


class ArloError(Exception):
    """Base class for errors raised while talking to Arlo."""


class ArloConnectionError(ArloError):
    """Raised when we cannot sign in to, or reach, Arlo."""


class ArloCompatibilityError(ArloError):
    """Raised when the installed pyaarlo is not the shape we expect."""


class _NullMediaLibrary:
    """A do-nothing stand-in for pyaarlo's media library.

    pyaarlo normally creates an ``ArloMediaLibrary`` that asks Arlo for the
    list of recordings. We swap this class in instead, so every request for
    media quietly returns "nothing" without any network traffic.
    """

    def __init__(self, arlo=None):
        # pyaarlo passes itself in; we have no use for it.
        self._arlo = arlo

    def load(self):
        """Pretend to load the recording list (does nothing)."""

    def update(self):
        """Pretend to refresh the recording list (does nothing)."""

    def queue_update(self, cb=None):
        """Ignore requests to refresh the library later."""

    def stop(self):
        """Nothing to shut down."""

    def snapshot_for(self, camera):
        """There are never any snapshots."""
        return None

    def videos_for(self, camera):
        """There are never any videos: (count, list)."""
        return 0, []

    @property
    def videos(self):
        """Empty recording list."""
        return []

    @property
    def count(self):
        """Zero recordings."""
        return 0

    def debug(self, msg):
        """Swallow debug messages."""

    def vdebug(self, msg):
        """Swallow verbose debug messages."""


class _ListHandler(logging.Handler):
    """A logging handler that simply keeps each message in a list."""

    def __init__(self):
        super().__init__(level=logging.WARNING)
        self.messages = []

    def emit(self, record):
        self.messages.append(record.getMessage())


@contextmanager
def _capture_pyaarlo_log():
    """Collect pyaarlo's warnings/errors instead of printing them raw.

    Without this, lines such as ``error in new response={...}`` appear in
    the middle of our output. Inside the ``with`` block they are collected
    in a list; afterwards the logger is put back exactly as it was.
    """
    logger = logging.getLogger(_PYAARLO_LOGGER)
    handler = _ListHandler()
    old_propagate = logger.propagate
    logger.addHandler(handler)
    logger.propagate = False  # Don't also pass messages up to the root logger.
    try:
        yield handler.messages
    finally:
        logger.removeHandler(handler)
        logger.propagate = old_propagate


def explain_sign_in_failure(log_messages):
    """Turn pyaarlo's captured log messages into a helpful error message."""
    for message in log_messages:
        if _ARLO_BAD_CREDENTIALS_CODE in message or "password not correct" in message.lower():
            return WRONG_CREDENTIALS_MESSAGE
    text = "Arlo sign-in failed. Check your username, password and two-factor settings."
    if log_messages:
        last = log_messages[-1]
        if len(last) > _MAX_QUOTED_LOG:
            last = last[:_MAX_QUOTED_LOG] + "..."
        text += f"\nLast message from pyaarlo: {last}"
    return text


def _make_status_only_class(base_class):
    """Return a subclass of pyaarlo's ``PyArlo`` with media refreshes disabled.

    pyaarlo calls these two methods while it starts up (and again each day)
    to fetch recordings and camera thumbnails. Overriding them with methods
    that do nothing is how we keep the connection status-only.
    """

    class _StatusOnlyArlo(base_class):
        def _refresh_camera_media(self, wait=False):
            return None

        def _refresh_camera_thumbnails(self, wait=False):
            return None

    return _StatusOnlyArlo


def _to_int(value):
    """Convert ``value`` to an int, or return None if that is not possible.

    Arlo sometimes sends numbers as strings ("85") and sometimes leaves a
    field out entirely. Both cases are handled here in one place.
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _to_online(connection_state):
    """Map Arlo's ``connectionState`` text to True/False/None."""
    if connection_state is None:
        return None
    state = str(connection_state).lower()
    if state == "available":
        return True
    if state == "unavailable":
        return False
    return None  # Anything else (e.g. "unknown") is not a clear answer.


def _to_charging(charging_state):
    """Map Arlo's ``chargingState`` text ("on"/"off") to True/False/None."""
    if charging_state is None:
        return None
    return str(charging_state).lower() == "on"


def _to_charger_connected(charger_tech):
    """Map Arlo's ``chargerTech`` to True/False/None.

    Arlo sends the charger type, e.g. "Regular" or "QuickCharger", and the
    *string* "None" when no charger is connected.
    """
    if charger_tech is None:
        return None
    return str(charger_tech) != "None"


def _has_status(device):
    """True once Arlo has sent at least one status value for ``device``."""
    return any(device.attribute(key) is not None for key in _STATUS_KEYS)


def device_to_status(device, kind):
    """Convert one pyaarlo device object into a :class:`DeviceStatus`.

    We read values with ``device.attribute(key)`` rather than pyaarlo's
    convenience properties on purpose: properties such as
    ``battery_level`` return a made-up default (100%) when Arlo has not
    reported a value, which would hide a real problem. ``attribute()``
    returns ``None`` instead, which we keep as "unknown".
    """
    battery_tech = device.attribute("batteryTech")
    battery = _to_int(device.attribute("batteryLevel"))
    if kind is DeviceKind.BASE_STATION:
        # Hubs are mains-powered unless Arlo reports a battery for them.
        has_battery = battery_tech not in (None, "None") or battery is not None
    else:
        # Cameras and doorbells are assumed to have a battery unless Arlo
        # explicitly says they don't (pyaarlo uses the *string* "None" for
        # that). Assuming "mains" when nothing was reported would hide a
        # flat battery behind a healthy-looking report.
        has_battery = battery_tech != "None" or battery is not None
    return DeviceStatus(
        device_id=str(device.device_id),
        name=str(device.name),
        kind=kind,
        model=device.model_id,
        has_battery=has_battery,
        battery_percent=battery,
        is_charging=_to_charging(device.attribute("chargingState")),
        signal_bars=_to_int(device.attribute("signalStrength")),
        online=_to_online(device.attribute("connectionState")),
        charger_connected=_to_charger_connected(device.attribute("chargerTech")),
        power_save_mode=_to_int(device.attribute("powerSaveMode")),
    )


def _live_values(arlo, device):
    """Return the status values pyaarlo has received for ``device``.

    pyaarlo keeps them in its store under keys such as
    ``ArloCamera/<serial>/chargingState``; we return ``{"chargingState": ...}``.
    """
    make_key = getattr(device, "_to_storage_key", None)
    if make_key is None:
        return {}
    pattern = make_key("*")
    return {key.rsplit("/", 1)[-1]: value for key, value in arlo.st.get_matching(pattern)}


def _is_safe_key(key):
    """True if a raw attribute key is safe to show in a diagnostic dump."""
    lowered = str(key).lower()
    return not any(word in lowered for word in _SENSITIVE_KEY_WORDS)


def _filter_attributes(value):
    """Recursively drop sensitive keys from nested dicts/lists."""
    if isinstance(value, dict):
        return {k: _filter_attributes(v) for k, v in value.items() if _is_safe_key(k)}
    if isinstance(value, list):
        return [_filter_attributes(item) for item in value]
    return value


class ArloStatusSource:
    """Reads device status from Arlo. Use it as a context manager::

        with ArloStatusSource(config) as source:
            statuses = source.fetch()

    The ``with`` block guarantees the connection is closed afterwards, even
    if an error happens part-way through.

    :param config: A :class:`~home_media_hub.config.Config`.
    :param pyaarlo_module: For tests only. A stand-in for the ``pyaarlo``
        package so the tests never touch the real Arlo servers.
    """

    def __init__(self, config, pyaarlo_module=None, status_timeout=STATUS_TIMEOUT_SECONDS,
                 sleep=time.sleep, clock=time.monotonic):
        self._config = config
        self._module = pyaarlo_module
        self._arlo = None  # Set by connect(); None means "not connected".
        # How long to wait for camera status after signing in, and the
        # functions used to wait. Tests pass fakes so they run instantly.
        self._status_timeout = status_timeout
        self._sleep = sleep
        self._clock = clock

    # -- context manager support -------------------------------------------------

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()
        return False  # Never swallow exceptions.

    # -- connection ---------------------------------------------------------------

    def _pyaarlo_kwargs(self):
        """Build the keyword arguments pyaarlo's constructor expects."""
        arlo = self._config.arlo
        if not arlo.password:
            raise ConfigError(f"Set the {ARLO_PASSWORD_ENV} environment variable.")
        # Check for hidden characters BEFORE contacting Arlo, because every
        # rejected sign-in counts towards Arlo's account lock-out.
        problems = credential_problems(
            arlo.username, arlo.password, check_password=not arlo.skip_password_check,
        )
        if problems:
            details = "\n".join(f"  - {problem}" for problem in problems)
            raise ConfigError(
                "Sign-in was NOT attempted because the credentials look wrong:\n"
                f"{details}\n"
                "Retype the password by hand inside single quotes, e.g.\n"
                f"  $env:{ARLO_PASSWORD_ENV} = 'your-password'\n"
                "If a password character really is one of these, set "
                "skip_password_check = true in the [arlo] section of your config."
            )
        state_dir = Path(self._config.arlo_state_dir)
        state_dir.mkdir(parents=True, exist_ok=True)
        # Versions before save_state=False left a status cache here. It is no
        # longer read, but delete it so stale readings can't linger on disk.
        (state_dir / _OLD_STATE_CACHE).unlink(missing_ok=True)
        kwargs = {
            "username": arlo.username,
            "password": arlo.password,
            "tfa_source": arlo.tfa_source,
            "tfa_type": arlo.tfa_type.upper(),  # pyaarlo expects "EMAIL"/"SMS".
            "storage_dir": str(state_dir),       # Session cache, not media.
            "save_session": True,                # Reuse sign-in between runs.
            # Do NOT reuse device status from the previous run. pyaarlo would
            # otherwise reload the last battery/signal values from disk at
            # start-up, and we would report stale numbers as if they were new.
            "save_state": False,
            "synchronous_mode": True,            # Finish start-up before returning.
            "wait_for_initial_setup": True,
            # Belt-and-braces media settings, in addition to the overrides:
            "library_days": 0,                   # Ask for no recording history.
            "save_media_to": "",                 # Never save media to disk.
        }
        if arlo.tfa_source == "imap":
            kwargs["tfa_host"] = arlo.tfa_host
            kwargs["tfa_username"] = arlo.tfa_username
            kwargs["tfa_password"] = arlo.tfa_password
        return kwargs

    def connect(self):
        """Sign in to Arlo and load the current device list.

        :raises ArloCompatibilityError: if pyaarlo has changed shape.
        :raises ArloConnectionError: if Arlo could not be reached or sign-in failed.
        """
        module = self._module or importlib.import_module("pyaarlo")
        for name in ("PyArlo", "ArloMediaLibrary"):
            if not hasattr(module, name):
                raise ArloCompatibilityError(
                    f"Installed pyaarlo has no '{name}'. Check the version pin in pyproject.toml."
                )
        client_class = _make_status_only_class(module.PyArlo)
        kwargs = self._pyaarlo_kwargs()

        # pyaarlo builds its media library from the module-level name
        # ``ArloMediaLibrary`` during __init__. We swap in our null version
        # just for the duration of construction, then always put the real
        # one back (``finally``) so nothing else in the process is affected.
        original_library = module.ArloMediaLibrary
        module.ArloMediaLibrary = _NullMediaLibrary
        try:
            with _capture_pyaarlo_log() as log_messages:
                client = client_class(**kwargs)
        except Exception as exc:  # pyaarlo raises a variety of exception types.
            raise ArloConnectionError(f"Could not connect to Arlo: {exc}") from exc
        finally:
            module.ArloMediaLibrary = original_library

        if not getattr(client, "is_connected", False):
            client.stop(logout=False)
            raise ArloConnectionError(explain_sign_in_failure(log_messages))
        self._arlo = client
        self._wait_for_child_status()

    def _wait_for_child_status(self):
        """Wait until every camera/doorbell has reported its status.

        Base stations such as the SmartHub send their cameras' status as a
        separate message shortly *after* sign-in. Reading straight away
        gives empty values, so we check every half second until each
        device has reported or ``status_timeout`` seconds have passed.
        Devices still silent after that are reported as "no status received".
        """
        arlo = self._require_connection()
        children = list(arlo.cameras) + list(arlo.doorbells)
        deadline = self._clock() + self._status_timeout
        while not all(_has_status(device) for device in children):
            if self._clock() >= deadline:
                return
            self._sleep(_STATUS_POLL_SECONDS)

    def close(self):
        """Disconnect. Safe to call more than once."""
        if self._arlo is not None:
            # logout=False keeps the saved session so the next run can skip 2FA.
            self._arlo.stop(logout=False)
            self._arlo = None

    def _require_connection(self):
        if self._arlo is None:
            raise ArloConnectionError("Not connected. Call connect() or use 'with'.")
        return self._arlo

    # -- reading status -----------------------------------------------------------

    def _devices(self):
        """Yield (device, kind) pairs for every device we report on."""
        arlo = self._require_connection()
        for device in arlo.base_stations:
            yield device, DeviceKind.BASE_STATION
        for device in arlo.cameras:
            yield device, DeviceKind.CAMERA
        for device in arlo.doorbells:
            yield device, DeviceKind.DOORBELL

    def fetch(self):
        """Return a list of :class:`DeviceStatus`, one per device."""
        return [device_to_status(device, kind) for device, kind in self._devices()]

    def raw_attributes(self):
        """Return each device's raw (non-media, non-secret) attributes.

        Used by ``hmh dump-status`` to discover fields Arlo reports that we
        do not read yet, such as charging details or the SmartHub's USB
        storage status. Each device has two parts:

        ``device_list``
            What Arlo's device list said about it at sign-in.
        ``live_status``
            Values the hub sent afterwards (battery, charging, signal ...).
        """
        arlo = self._require_connection()
        result = {}
        for device, kind in self._devices():
            # ``_attrs`` and the storage keys are pyaarlo internals. Reading
            # them is acceptable here because this is the one module allowed
            # to depend on pyaarlo internals.
            raw = getattr(device, "_attrs", {}) or {}
            # The serial number keeps devices with the same name apart.
            label = f"{kind.value}:{device.name} ({device.device_id})"
            result[label] = {
                "device_list": _filter_attributes(raw),
                "live_status": _filter_attributes(_live_values(arlo, device)),
            }
        return result
