"""Tests for the plain-text report formatting."""

from datetime import datetime, timezone

from conftest import make_status
from home_media_hub.drain import DrainEstimate, DrainState
from home_media_hub.health import evaluate
from home_media_hub.history import Reading
from home_media_hub.models import DeviceKind
from home_media_hub.report import format_history, format_issues, format_report


def test_report_for_healthy_devices(thresholds):
    hub = make_status(
        device_id="HUB1", name="SmartHub", kind=DeviceKind.BASE_STATION,
        has_battery=False, battery_percent=None, signal_bars=None,
    )
    statuses = [hub, make_status()]
    report = format_report(statuses, evaluate(statuses, thresholds))
    assert report == (
        "Arlo health check: OK\n"
        "\n"
        "Device      Type          Battery  Signal  Power  Drain  Days left  Status\n"
        "----------  ------------  -------  ------  -----  -----  ---------  ------\n"
        "SmartHub    base_station  mains    -       -      -      -          online\n"
        "Front Door  camera        80%      4/5     -      -      -          online\n"
        "\n"
        "All devices healthy."
    )


def test_report_shows_worst_severity_and_issue_lines(thresholds):
    statuses = [
        make_status(name="Garage", battery_percent=10, is_charging=False),
        make_status(name="Porch", online=False),
    ]
    report = format_report(statuses, evaluate(statuses, thresholds))
    assert report.startswith("Arlo health check: CRITICAL")
    assert "OFFLINE" in report
    assert report.endswith(
        "[CRITICAL] Garage: Battery critically low (10%)\n"
        "[CRITICAL] Porch: Device is offline (unavailable)"
    )


def test_unknown_and_charging_values_are_labelled():
    statuses = [
        make_status(name="A", battery_percent=None, online=None),
        make_status(name="B", battery_percent=40, is_charging=True),
    ]
    lines = format_report(statuses, []).splitlines()
    # Split each table row into its cells (cells are separated by 2+ spaces).
    rows = {line.split()[0]: line.split("  ") for line in lines if line[:2] in ("A ", "B ")}
    cells_a = [cell.strip() for cell in rows["A"] if cell.strip()]
    cells_b = [cell.strip() for cell in rows["B"] if cell.strip()]
    assert cells_a == ["A", "camera", "?", "4/5", "-", "-", "-", "?"]
    assert cells_b == ["B", "camera", "40% (charging)", "4/5", "-", "-", "-", "online"]


def test_no_devices_message():
    assert format_report([], []) == "No Arlo devices found on this account."


def test_format_issues_when_empty():
    assert format_issues([]) == "All devices healthy."


def test_history_table():
    taken = datetime(2026, 12, 12, 18, 5, tzinfo=timezone.utc)
    text = format_history([Reading(taken_at=taken, status=make_status(battery_percent=55))])
    assert text.splitlines()[0].startswith("Time (UTC)")
    assert "2026-12-12 18:05  Front Door  55%" in text


def test_history_table_when_empty():
    assert format_history([]) == "No readings found for that period."


def test_report_is_plain_ascii(thresholds):
    statuses = [make_status(online=False), make_status(battery_percent=None)]
    assert format_report(statuses, evaluate(statuses, thresholds)).isascii()


def test_cameras_that_sent_nothing_do_not_produce_an_ok_report(thresholds):
    # Replays a real first run: the hub reported, the cameras had not yet.
    hub = make_status(
        device_id="HUB1", name="Wamcams2", kind=DeviceKind.BASE_STATION,
        has_battery=False, battery_percent=None, signal_bars=None, is_charging=None,
    )
    silent = [
        make_status(device_id=f"C{i}", name=f"es{i}", battery_percent=None,
                    signal_bars=None, online=None, is_charging=None)
        for i in (1, 2)
    ]
    report = format_report([hub] + silent, evaluate([hub] + silent, thresholds))
    assert report.startswith("Arlo health check: WARNING")
    assert "mains" in report.splitlines()[4]          # The hub row.
    assert "es1       camera        ?" in report      # Not "mains".
    assert "[WARNING] es1: No status received from Arlo" in report


def _cells(report, name):
    """Return the table cells of the row whose device is ``name``."""
    for line in report.splitlines():
        if line.startswith(name + " "):
            return [cell.strip() for cell in line.split("  ") if cell.strip()]
    raise AssertionError(f"No row for {name}")


def test_drain_columns_for_each_state():
    statuses = [
        make_status(device_id="D", name="drain", power_save_mode=2),
        make_status(device_id="S", name="steady"),
        make_status(device_id="L", name="learn"),
        make_status(device_id="C", name="charge", is_charging=True),
        make_status(device_id="P", name="plug", charger_connected=True, battery_percent=100),
        make_status(device_id="Q", name="quick"),
    ]
    estimates = {
        "D": DrainEstimate(DrainState.DRAINING, percent_per_day=4.04, days_left=19.6),
        "S": DrainEstimate(DrainState.STABLE, percent_per_day=0.0),
        "L": DrainEstimate(DrainState.LEARNING, hours_of_data=5),
        "C": DrainEstimate(DrainState.CHARGING),
        "P": DrainEstimate(DrainState.ON_CHARGER),
        "Q": DrainEstimate(DrainState.DRAINING, percent_per_day=90.0, days_left=0.4),
    }
    report = format_report(statuses, [], estimates)
    assert _cells(report, "drain")[2:7] == ["80%", "4/5", "2", "4.0%/day", "~20"]
    assert _cells(report, "steady")[5:7] == ["stable", "-"]
    assert _cells(report, "learn")[5:7] == ["learning", "-"]
    assert _cells(report, "charge")[5:7] == ["charging", "-"]
    assert _cells(report, "plug")[2] == "100% (plugged in)"
    assert _cells(report, "plug")[5:7] == ["-", "-"]
    assert _cells(report, "quick")[6] == "<1"
