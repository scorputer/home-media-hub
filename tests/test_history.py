"""Tests for the SQLite history store."""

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
