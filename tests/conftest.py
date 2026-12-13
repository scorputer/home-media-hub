"""Shared test helpers ("fixtures").

pytest automatically loads this file. Anything decorated with
``@pytest.fixture`` can be requested by a test simply by naming it as a
function argument, e.g. ``def test_x(config): ...``.

Nothing in the test suite talks to the real Arlo servers: the fakes below
stand in for pyaarlo and its device objects.
"""

import fnmatch
import logging
import types
from pathlib import Path

import pytest

from home_media_hub.config import ArloSettings, Config, Thresholds
from home_media_hub.models import DeviceKind, DeviceStatus


class FakeDevice:
    """Mimics the parts of a pyaarlo device object that the adapter uses."""

    def __init__(self, device_id, name, model_id="VMC0000", attributes=None, raw=None):
        self.device_id = device_id
        self.name = name
        self.model_id = model_id
        self._values = attributes or {}
        # pyaarlo keeps Arlo's raw JSON in a private ``_attrs`` dict.
        self._attrs = raw if raw is not None else {}

    def attribute(self, key, default=None):
        return self._values.get(key, default)

    def _to_storage_key(self, attr):
        # Same shape as pyaarlo: [class name, device id, attribute].
        return ["FakeDevice", self.device_id, attr]

    # Media-related members that a real camera has. Accessing any of them in
    # a test means the code under test touched media, so they fail loudly.
    def _media_used(self, *args, **kwargs):
        raise AssertionError("Media feature was used; the checker must be status-only.")

    last_video = property(_media_used)
    last_image = property(_media_used)
    get_snapshot = _media_used
    get_stream = _media_used


class FakeStore:
    """Mimics pyaarlo's key/value store of live device values."""

    def __init__(self, devices):
        self.db = {
            f"FakeDevice/{device.device_id}/{key}": value
            for device in devices
            for key, value in device._values.items()
        }

    def get_matching(self, pattern):
        joined = "/".join(pattern)
        return [(key, value) for key, value in self.db.items() if fnmatch.fnmatch(key, joined)]


def make_fake_pyaarlo(base_stations=(), cameras=(), doorbells=(), connected=True, error=None,
                      log_warnings=()):
    """Build a fake ``pyaarlo`` module.

    :param connected: Value of ``is_connected`` after construction.
    :param error: If given, constructing PyArlo raises this exception.
    :param log_warnings: Messages to log on the "pyaarlo" logger during
        construction, the way the real library reports sign-in errors.
    """
    module = types.SimpleNamespace()

    class RealMediaLibrary:
        """Stands in for pyaarlo's real media library."""

    class FakePyArlo:
        instances = []  # Lets tests inspect the clients that were created.

        def __init__(self, **kwargs):
            for message in log_warnings:
                logging.getLogger("pyaarlo").warning(message)
            if error is not None:
                raise error
            self.kwargs = kwargs
            # Record which media library class was in place during construction;
            # the real pyaarlo looks up this module-level name in its __init__.
            self.media_library_class = module.ArloMediaLibrary
            self.is_connected = connected
            self.base_stations = list(base_stations)
            self.cameras = list(cameras)
            self.doorbells = list(doorbells)
            self.st = FakeStore(self.base_stations + self.cameras + self.doorbells)
            self.stop_calls = []
            FakePyArlo.instances.append(self)

        def stop(self, logout=False):
            self.stop_calls.append(logout)

        # The real methods would fetch recordings and thumbnails.
        def _refresh_camera_media(self, wait=False):
            raise AssertionError("media refresh should be overridden")

        def _refresh_camera_thumbnails(self, wait=False):
            raise AssertionError("thumbnail refresh should be overridden")

    module.PyArlo = FakePyArlo
    module.ArloMediaLibrary = RealMediaLibrary
    module.RealMediaLibrary = RealMediaLibrary  # Handy reference for assertions.
    return module


@pytest.fixture
def thresholds():
    """Default thresholds: warn at 30%, critical at 15%, weak signal at 2 bars."""
    return Thresholds()


@pytest.fixture
def config(tmp_path):
    """A valid Config whose data directory is a fresh temporary folder.

    ``tmp_path`` is a built-in pytest fixture: a unique empty directory that
    is cleaned up automatically, so tests never touch your real files.
    """
    return Config(
        arlo=ArloSettings(username="user@example.com", password="secret"),
        thresholds=Thresholds(),
        data_dir=Path(tmp_path) / "data",
    )


def make_status(**overrides):
    """Build a healthy battery camera reading, overriding any fields given."""
    values = dict(
        device_id="CAM1",
        name="Front Door",
        kind=DeviceKind.CAMERA,
        model="VMC4041P",
        has_battery=True,
        battery_percent=80,
        is_charging=False,
        signal_bars=4,
        online=True,
    )
    values.update(overrides)
    return DeviceStatus(**values)
