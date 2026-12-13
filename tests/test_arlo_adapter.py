"""Tests for the Arlo adapter, using a fake pyaarlo module (no network)."""

import logging

import pytest

from conftest import FakeDevice, make_fake_pyaarlo
from home_media_hub.arlo_adapter import (
    WRONG_CREDENTIALS_MESSAGE,
    ArloCompatibilityError,
    ArloConnectionError,
    ArloStatusSource,
    _NullMediaLibrary,
    device_to_status,
    explain_sign_in_failure,
)
from home_media_hub.config import ArloSettings, ConfigError
from home_media_hub.models import DeviceKind

CAMERA_ATTRS = {
    "batteryTech": "Rechargeable",
    "batteryLevel": "64",          # Arlo sometimes sends numbers as text.
    "chargingState": "Off",
    "signalStrength": 3,
    "connectionState": "available",
}


# --- converting a single device ---------------------------------------------


def test_device_to_status_maps_all_fields():
    device = FakeDevice("CAM1", "Driveway", model_id="VMC4041P", attributes=CAMERA_ATTRS)
    status = device_to_status(device, DeviceKind.CAMERA)
    assert status.device_id == "CAM1"
    assert status.name == "Driveway"
    assert status.kind is DeviceKind.CAMERA
    assert status.model == "VMC4041P"
    assert status.has_battery is True
    assert status.battery_percent == 64
    assert status.is_charging is False
    assert status.signal_bars == 3
    assert status.online is True


def test_missing_values_stay_unknown_instead_of_defaults():
    # pyaarlo's own ``battery_level`` property would report 100% here.
    device = FakeDevice("CAM1", "Driveway", attributes={"batteryTech": "Rechargeable"})
    status = device_to_status(device, DeviceKind.CAMERA)
    assert status.has_battery is True
    assert status.battery_percent is None
    assert status.is_charging is None
    assert status.signal_bars is None
    assert status.online is None


def test_mains_powered_hub_has_no_battery():
    hub = FakeDevice("HUB1", "SmartHub", attributes={
        "batteryTech": "None", "connectionState": "available",
    })
    status = device_to_status(hub, DeviceKind.BASE_STATION)
    assert status.has_battery is False
    assert status.online is True


@pytest.mark.parametrize("attrs, field, expected", [
    ({"connectionState": "unavailable"}, "online", False),
    ({"connectionState": "UNKNOWN"}, "online", None),
    ({"chargingState": "On"}, "is_charging", True),
    ({"batteryLevel": "not-a-number"}, "battery_percent", None),
    ({"batteryLevel": True}, "battery_percent", None),
    ({"batteryLevel": 50}, "has_battery", True),  # Level without batteryTech.
])
def test_value_conversions(attrs, field, expected):
    status = device_to_status(FakeDevice("D", "D", attributes=attrs), DeviceKind.CAMERA)
    assert getattr(status, field) == expected


# --- connecting --------------------------------------------------------------


def test_connect_passes_status_only_settings(config):
    module = make_fake_pyaarlo()
    with ArloStatusSource(config, pyaarlo_module=module):
        client = module.PyArlo.instances[-1]
    kwargs = client.kwargs
    assert kwargs["username"] == "user@example.com"
    assert kwargs["password"] == "secret"
    assert kwargs["tfa_type"] == "EMAIL"
    assert kwargs["library_days"] == 0
    assert kwargs["save_media_to"] == ""
    assert kwargs["synchronous_mode"] is True
    assert kwargs["save_state"] is False  # Never reuse last run's readings.
    assert kwargs["save_session"] is True  # But do keep the sign-in.
    assert kwargs["storage_dir"] == str(config.arlo_state_dir)
    assert config.arlo_state_dir.is_dir()  # Created for pyaarlo's session cache.
    assert "tfa_host" not in kwargs  # Only sent for IMAP.


def test_imap_settings_are_passed_through(config):
    imap_config = type(config)(
        arlo=ArloSettings(
            username="u", password="p", tfa_source="imap", tfa_type="email",
            tfa_host="imap.example.com", tfa_username="codes@example.com",
            tfa_password="mail-pw",
        ),
        thresholds=config.thresholds,
        data_dir=config.data_dir,
    )
    module = make_fake_pyaarlo()
    with ArloStatusSource(imap_config, pyaarlo_module=module):
        kwargs = module.PyArlo.instances[-1].kwargs
    assert kwargs["tfa_source"] == "imap"
    assert kwargs["tfa_host"] == "imap.example.com"
    assert kwargs["tfa_username"] == "codes@example.com"
    assert kwargs["tfa_password"] == "mail-pw"


def test_media_library_is_swapped_only_during_construction(config):
    module = make_fake_pyaarlo()
    with ArloStatusSource(config, pyaarlo_module=module):
        client = module.PyArlo.instances[-1]
    # pyaarlo saw our do-nothing library while it was starting up...
    assert client.media_library_class is _NullMediaLibrary
    # ...and the real one was put back afterwards.
    assert module.ArloMediaLibrary is module.RealMediaLibrary


def test_media_library_is_restored_even_when_connect_fails(config):
    module = make_fake_pyaarlo(error=RuntimeError("network down"))
    with pytest.raises(ArloConnectionError, match="network down"):
        ArloStatusSource(config, pyaarlo_module=module).connect()
    assert module.ArloMediaLibrary is module.RealMediaLibrary


def test_media_and_thumbnail_refreshes_are_disabled(config):
    module = make_fake_pyaarlo()
    with ArloStatusSource(config, pyaarlo_module=module):
        client = module.PyArlo.instances[-1]
        # The fake's originals raise; the overrides must not.
        assert client._refresh_camera_media(wait=True) is None
        assert client._refresh_camera_thumbnails(wait=True) is None


def test_failed_sign_in_raises_and_cleans_up(config):
    module = make_fake_pyaarlo(connected=False)
    with pytest.raises(ArloConnectionError, match="sign-in failed"):
        ArloStatusSource(config, pyaarlo_module=module).connect()
    assert module.PyArlo.instances[-1].stop_calls == [False]


def test_missing_password_is_a_config_error(config):
    no_pw = type(config)(
        arlo=ArloSettings(username="u", password=None),
        thresholds=config.thresholds,
        data_dir=config.data_dir,
    )
    with pytest.raises(ConfigError, match="HMH_ARLO_PASSWORD"):
        ArloStatusSource(no_pw, pyaarlo_module=make_fake_pyaarlo()).connect()


@pytest.mark.parametrize("missing", ["PyArlo", "ArloMediaLibrary"])
def test_incompatible_pyaarlo_is_detected(config, missing):
    module = make_fake_pyaarlo()
    delattr(module, missing)
    with pytest.raises(ArloCompatibilityError, match=missing):
        ArloStatusSource(config, pyaarlo_module=module).connect()


def test_close_keeps_session_and_is_idempotent(config):
    module = make_fake_pyaarlo()
    source = ArloStatusSource(config, pyaarlo_module=module)
    source.connect()
    source.close()
    source.close()  # Second call must be harmless.
    assert module.PyArlo.instances[-1].stop_calls == [False]  # logout=False, once.


def test_fetch_requires_connection(config):
    with pytest.raises(ArloConnectionError, match="Not connected"):
        ArloStatusSource(config, pyaarlo_module=make_fake_pyaarlo()).fetch()


# --- reading devices ---------------------------------------------------------


def test_fetch_returns_hub_cameras_and_doorbells_without_touching_media(config):
    module = make_fake_pyaarlo(
        base_stations=[FakeDevice("HUB1", "SmartHub", attributes={"batteryTech": "None"})],
        cameras=[FakeDevice("CAM1", "Driveway", attributes=CAMERA_ATTRS)],
        doorbells=[FakeDevice("DB1", "Doorbell", attributes=CAMERA_ATTRS)],
    )
    with ArloStatusSource(config, pyaarlo_module=module) as source:
        statuses = source.fetch()
    # FakeDevice raises if last_video/last_image etc. are touched, so reaching
    # this line also proves no media members were used.
    assert [(s.name, s.kind) for s in statuses] == [
        ("SmartHub", DeviceKind.BASE_STATION),
        ("Driveway", DeviceKind.CAMERA),
        ("Doorbell", DeviceKind.DOORBELL),
    ]


def test_raw_attributes_strip_media_links_and_secrets(config):
    raw = {
        "deviceName": "Driveway",
        "presignedLastImageUrl": "https://example.invalid/img.jpg",
        "properties": {
            "batteryLevel": 64,
            "lastVideoThumbnail": "https://example.invalid/t.jpg",
            "nested": [{"authToken": "abc", "keep": 1}],
        },
    }
    camera = FakeDevice("CAM1", "Driveway", attributes=CAMERA_ATTRS, raw=raw)
    module = make_fake_pyaarlo(cameras=[camera])
    with ArloStatusSource(config, pyaarlo_module=module) as source:
        dump = source.raw_attributes()
    assert dump["camera:Driveway (CAM1)"]["device_list"] == {
        "deviceName": "Driveway",
        "properties": {"batteryLevel": 64, "nested": [{"keep": 1}]},
    }


def test_raw_attributes_include_live_status_without_media_or_secrets(config):
    live = dict(CAMERA_ATTRS, chargerTech="QuickCharger",
                lastImageUrl="https://example.invalid/x.jpg", xToken="abc")
    camera = FakeDevice("CAM1", "Driveway", attributes=live)
    module = make_fake_pyaarlo(cameras=[camera])
    with ArloStatusSource(config, pyaarlo_module=module) as source:
        status = source.raw_attributes()["camera:Driveway (CAM1)"]["live_status"]
    assert status == dict(CAMERA_ATTRS, chargerTech="QuickCharger")


def test_raw_attributes_keep_devices_with_the_same_name_apart(config):
    module = make_fake_pyaarlo(cameras=[
        FakeDevice("CAM1", "es2", attributes=CAMERA_ATTRS),
        FakeDevice("CAM2", "es2", attributes=CAMERA_ATTRS),
    ])
    with ArloStatusSource(config, pyaarlo_module=module) as source:
        labels = sorted(source.raw_attributes())
    assert labels == ["camera:es2 (CAM1)", "camera:es2 (CAM2)"]


def test_live_status_is_empty_if_pyaarlo_changes_its_store_keys(config):
    camera = FakeDevice("CAM1", "Driveway", attributes=CAMERA_ATTRS)
    camera._to_storage_key = None  # Simulate a pyaarlo without this helper.
    module = make_fake_pyaarlo(cameras=[camera])
    with ArloStatusSource(config, pyaarlo_module=module) as source:
        assert source.raw_attributes()["camera:Driveway (CAM1)"]["live_status"] == {}


# --- the null media library --------------------------------------------------


def test_null_media_library_always_returns_nothing():
    library = _NullMediaLibrary(arlo=object())
    for method in (library.load, library.update, library.stop):
        assert method() is None
    assert library.queue_update(cb=print) is None
    assert library.snapshot_for(camera=None) is None
    assert library.videos_for(camera=None) == (0, [])
    assert library.videos == []
    assert library.count == 0
    assert library.debug("x") is None
    assert library.vdebug("x") is None


# --- credential pre-check ------------------------------------------------------


def _with_arlo(config, **arlo_fields):
    """Return a copy of ``config`` with different Arlo settings."""
    fields = dict(username="user@example.com", password="secret")
    fields.update(arlo_fields)
    return type(config)(
        arlo=ArloSettings(**fields), thresholds=config.thresholds, data_dir=config.data_dir,
    )


def test_hidden_password_characters_stop_sign_in_before_contacting_arlo(config):
    module = make_fake_pyaarlo()
    bad = _with_arlo(config, password="secret ")
    with pytest.raises(ConfigError) as info:
        ArloStatusSource(bad, pyaarlo_module=module).connect()
    message = str(info.value)
    assert "NOT attempted" in message
    assert "U+00A0 NO-BREAK SPACE" in message
    assert "skip_password_check" in message
    assert "secret" not in message  # Never echo the password.
    assert module.PyArlo.instances == []  # Arlo was never contacted.


def test_skip_password_check_allows_sign_in(config):
    module = make_fake_pyaarlo()
    allowed = _with_arlo(config, password="secret ", skip_password_check=True)
    with ArloStatusSource(allowed, pyaarlo_module=module):
        pass
    assert module.PyArlo.instances[-1].kwargs["password"] == "secret "


# --- explaining sign-in failures -----------------------------------------------

ARLO_9015 = ("error in new response={'meta': {'code': 400, 'error': 9015, "
             "'message': 'Password not correct'}}")


def test_rejected_password_gets_a_clear_explanation(config):
    module = make_fake_pyaarlo(connected=False, log_warnings=[ARLO_9015, ARLO_9015])
    with pytest.raises(ArloConnectionError) as info:
        ArloStatusSource(config, pyaarlo_module=module).connect()
    assert str(info.value) == WRONG_CREDENTIALS_MESSAGE


def test_pyaarlo_log_lines_are_captured_not_printed(config, capsys):
    module = make_fake_pyaarlo(connected=False, log_warnings=[ARLO_9015])
    with pytest.raises(ArloConnectionError):
        ArloStatusSource(config, pyaarlo_module=module).connect()
    captured = capsys.readouterr()
    assert "error in new response" not in captured.err
    assert "error in new response" not in captured.out


def test_pyaarlo_logger_is_restored_after_sign_in(config):
    logger = logging.getLogger("pyaarlo")
    handlers_before, propagate_before = list(logger.handlers), logger.propagate
    module = make_fake_pyaarlo(connected=False, log_warnings=[ARLO_9015])
    with pytest.raises(ArloConnectionError):
        ArloStatusSource(config, pyaarlo_module=module).connect()
    assert logger.handlers == handlers_before
    assert logger.propagate == propagate_before


@pytest.mark.parametrize("messages, expected", [
    ([], "Arlo sign-in failed. Check your username, password and two-factor settings."),
    (["login failed: 503"],
     "Arlo sign-in failed. Check your username, password and two-factor settings.\n"
     "Last message from pyaarlo: login failed: 503"),
    (["something else", "PASSWORD NOT CORRECT"], WRONG_CREDENTIALS_MESSAGE),
])
def test_explain_sign_in_failure(messages, expected):
    assert explain_sign_in_failure(messages) == expected


def test_explain_sign_in_failure_truncates_long_messages():
    text = explain_sign_in_failure(["x" * 1000])
    assert text.endswith("x" * 300 + "...")


# --- battery assumptions -------------------------------------------------------


def test_camera_with_no_battery_info_is_not_assumed_mains_powered():
    # Before this fix, an empty camera showed as "mains" and looked healthy.
    status = device_to_status(FakeDevice("CAM1", "es1"), DeviceKind.CAMERA)
    assert status.has_battery is True
    assert status.battery_percent is None


def test_camera_is_mains_only_when_arlo_says_so():
    camera = FakeDevice("CAM1", "Porch", attributes={"batteryTech": "None"})
    assert device_to_status(camera, DeviceKind.CAMERA).has_battery is False


def test_hub_with_no_battery_info_is_mains_powered():
    hub = device_to_status(FakeDevice("HUB1", "Hub"), DeviceKind.BASE_STATION)
    assert hub.has_battery is False


# --- waiting for camera status after sign-in -------------------------------------


class FakeClock:
    """A pretend clock: ``sleep`` moves time forward instantly.

    ``on_sleep`` lets a test make something happen "while we wait",
    such as a camera's status message arriving.
    """

    def __init__(self, on_sleep=None):
        self.now = 0.0
        self.sleeps = 0
        self.on_sleep = on_sleep

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        self.sleeps += 1
        if self.on_sleep:
            self.on_sleep(self.sleeps)


def test_waits_until_late_camera_status_arrives(config):
    camera = FakeDevice("CAM1", "es1")  # No status yet, as right after sign-in.

    def status_arrives(sleeps):
        if sleeps == 3:
            camera._values.update(CAMERA_ATTRS)

    fake = FakeClock(on_sleep=status_arrives)
    module = make_fake_pyaarlo(cameras=[camera])
    with ArloStatusSource(config, pyaarlo_module=module, sleep=fake.sleep,
                          clock=fake.clock) as source:
        (status,) = source.fetch()
    assert fake.sleeps == 3  # Stopped waiting as soon as the status arrived.
    assert status.battery_percent == 64
    assert status.online is True


def test_gives_up_waiting_after_timeout(config):
    fake = FakeClock()
    module = make_fake_pyaarlo(cameras=[FakeDevice("CAM1", "es1")])
    with ArloStatusSource(config, pyaarlo_module=module, status_timeout=5,
                          sleep=fake.sleep, clock=fake.clock) as source:
        (status,) = source.fetch()
    assert fake.now == pytest.approx(5.0)
    assert status.online is None and status.battery_percent is None


def test_no_wait_when_cameras_already_reported_or_only_a_hub(config):
    fake = FakeClock()
    module = make_fake_pyaarlo(
        base_stations=[FakeDevice("HUB1", "Hub")],  # Hubs are not waited for.
        cameras=[FakeDevice("CAM1", "Driveway", attributes=CAMERA_ATTRS)],
    )
    with ArloStatusSource(config, pyaarlo_module=module, sleep=fake.sleep, clock=fake.clock):
        pass
    assert fake.sleeps == 0


def test_stale_status_cache_from_older_versions_is_deleted(config):
    config.arlo_state_dir.mkdir(parents=True)
    stale = config.arlo_state_dir / "aarlo.pickle"
    session = config.arlo_state_dir / "session.pickle"
    stale.write_bytes(b"old readings")
    session.write_bytes(b"sign-in session")
    with ArloStatusSource(config, pyaarlo_module=make_fake_pyaarlo()):
        pass
    assert not stale.exists()
    assert session.exists()  # The sign-in session is kept.


@pytest.mark.parametrize("attrs, connected, mode", [
    ({"chargerTech": "Regular", "powerSaveMode": 2}, True, 2),
    ({"chargerTech": "QuickCharger", "powerSaveMode": "3"}, True, 3),
    ({"chargerTech": "None"}, False, None),
    ({}, None, None),
])
def test_charger_and_power_mode_are_read(attrs, connected, mode):
    status = device_to_status(FakeDevice("C", "C", attributes=attrs), DeviceKind.CAMERA)
    assert status.charger_connected is connected
    assert status.power_save_mode == mode
