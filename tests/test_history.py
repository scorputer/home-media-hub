"""Tests for the SQLite history store."""

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from conftest import make_status
from home_media_hub.history import HistoryStore
from home_media_hub.models import DeviceKind

NOW = datetime(2026, 12, 12, 18, 0, tzinfo=timezone.utc)


@pytest.fixture
def store():
    """A throw-away in-memory database, closed after each test."""
    with HistoryStore(":memory:") as history:
        yield history


def test_record_and_read_back_round_trip(store):
    hub = make_status(
        device_id="HUB1", name="SmartHub", kind=DeviceKind.BASE_STATION,
        has_battery=False, battery_percent=None, is_charging=None, signal_bars=None,
    )
    camera = make_status(online=None, is_charging=True)
    assert store.record([hub, camera], taken_at=NOW) == 2

    readings = store.readings(days=1, now=NOW)
    assert [r.status for r in readings] == [hub, camera]  # Every field survives.
    assert all(r.taken_at == NOW for r in readings)


def test_readings_filter_by_time_window(store):
    store.record([make_status(battery_percent=90)], taken_at=NOW - timedelta(days=10))
    store.record([make_status(battery_percent=70)], taken_at=NOW - timedelta(days=2))
    recent = store.readings(days=7, now=NOW)
    assert [r.status.battery_percent for r in recent] == [70]


def test_readings_filter_by_device_name_case_insensitively(store):
    store.record([
        make_status(device_id="A", name="Front Door"),
        make_status(device_id="B", name="Garage"),
    ], taken_at=NOW)
    assert [r.status.name for r in store.readings(device_name="front door", now=NOW)] == [
        "Front Door",
    ]


def test_readings_are_oldest_first(store):
    for hours, level in [(3, 50), (1, 48), (2, 49)]:
        store.record([make_status(battery_percent=level)], taken_at=NOW - timedelta(hours=hours))
    assert [r.status.battery_percent for r in store.readings(now=NOW)] == [50, 49, 48]


def test_non_utc_times_are_stored_as_utc(store):
    eastern = timezone(timedelta(hours=-5))
    store.record([make_status()], taken_at=datetime(2026, 12, 12, 13, 0, tzinfo=eastern))
    (reading,) = store.readings(now=NOW)
    assert reading.taken_at == NOW  # 13:00 UTC-5 == 18:00 UTC.


def test_database_file_and_folder_are_created_and_persist(tmp_path):
    path = tmp_path / "nested" / "history.sqlite3"
    with HistoryStore(path) as first:
        first.record([make_status()], taken_at=NOW)
    # Re-opening runs the schema again; it must not wipe existing data.
    with HistoryStore(path) as second:
        assert len(second.readings(now=NOW)) == 1


def test_new_fields_round_trip(store):
    status = make_status(charger_connected=True, power_save_mode=2)
    store.record([status], taken_at=NOW)
    (reading,) = store.readings(now=NOW)
    assert reading.status.charger_connected is True
    assert reading.status.power_save_mode == 2


def test_readings_filter_by_device_id_keeps_same_named_devices_apart(store):
    store.record([
        make_status(device_id="AAA", name="es2", battery_percent=3),
        make_status(device_id="BBB", name="es2", battery_percent=25),
    ], taken_at=NOW)
    (reading,) = store.readings(device_id="BBB", now=NOW)
    assert reading.status.battery_percent == 25


def test_old_database_is_upgraded_and_keeps_its_readings(tmp_path):
    # Build a database exactly as version 0.1.0 created it, with one reading.
    path = tmp_path / "history.sqlite3"
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT, taken_at TEXT NOT NULL,
            device_id TEXT NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL,
            model TEXT, has_battery INTEGER NOT NULL, battery_percent INTEGER,
            is_charging INTEGER, signal_bars INTEGER, online INTEGER);
    """)
    conn.execute(
        "INSERT INTO readings (taken_at, device_id, name, kind, has_battery, battery_percent)"
        " VALUES (?, 'CAM1', 'Front Door', 'camera', 1, 55)",
        (NOW.isoformat(),),
    )
    conn.commit()
    conn.close()

    with HistoryStore(path) as store:
        (old,) = store.readings(now=NOW)
        assert old.status.battery_percent == 55          # Kept.
        assert old.status.power_save_mode is None        # New column, empty.
        store.record([make_status(power_save_mode=3)], taken_at=NOW)
        assert store.readings(now=NOW)[-1].status.power_save_mode == 3

    with HistoryStore(path):  # Opening again must not try to re-add columns.
        pass


def test_latest_readings_gives_newest_reading_per_device_hub_first(store):
    store.record([make_status(device_id="CAM2", name="porch", battery_percent=80)],
                 taken_at=NOW - timedelta(hours=2))
    store.record([make_status(device_id="CAM2", name="porch", battery_percent=70),
                  make_status(device_id="CAM1", name="Garden", battery_percent=50),
                  make_status(device_id="HUB", name="Wamcams2",
                              kind=DeviceKind.BASE_STATION, has_battery=False)],
                 taken_at=NOW)
    latest = store.latest_readings()
    # Hub first, then cameras alphabetically ignoring case.
    assert [r.status.name for r in latest] == ["Wamcams2", "Garden", "porch"]
    assert latest[2].status.battery_percent == 70


def test_latest_readings_is_empty_for_a_new_database(store):
    assert store.latest_readings() == []
    assert store.device_names() == {}


def test_device_names_maps_serials_to_their_newest_name(store):
    store.record([make_status(device_id="CAM1", name="old name")],
                 taken_at=NOW - timedelta(days=1))
    store.record([make_status(device_id="CAM1", name="es2")], taken_at=NOW)
    assert store.device_names() == {"CAM1": "es2"}
