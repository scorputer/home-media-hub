"""Tests for the Arlo adapter, using a fake pyaarlo module (no network)."""

import pytest

from conftest import FakeDevice, make_fake_pyaarlo
from home_media_hub.arlo_adapter import (
    ArloCompatibilityError,
    ArloConnectionError,
    ArloStatusSource,
    _NullMediaLibrary,
    device_to_status,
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
    module = make_fake_pyaarlo(cameras=[FakeDevice("CAM1", "Driveway", raw=raw)])
    with ArloStatusSource(config, pyaarlo_module=module) as source:
        dump = source.raw_attributes()
    assert dump == {
        "camera:Driveway": {
            "deviceName": "Driveway",
            "properties": {"batteryLevel": 64, "nested": [{"keep": 1}]},
        }
    }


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
