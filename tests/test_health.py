"""Tests for the health rules that turn readings into issues."""

import pytest

from conftest import make_status
from home_media_hub.health import evaluate, evaluate_device, worst_severity
from home_media_hub.models import DeviceKind, Severity


def messages(issues):
    return [(issue.severity, issue.message) for issue in issues]


def test_healthy_camera_has_no_issues(thresholds):
    assert evaluate_device(make_status(), thresholds) == []


def test_offline_device_is_critical_and_skips_other_rules(thresholds):
    status = make_status(online=False, battery_percent=5, signal_bars=0)
    assert messages(evaluate_device(status, thresholds)) == [
        (Severity.CRITICAL, "Device is offline (unavailable)"),
    ]


def test_unknown_online_state_is_not_treated_as_offline(thresholds):
    assert evaluate_device(make_status(online=None), thresholds) == []


@pytest.mark.parametrize("level, expected", [
    (31, []),
    (30, [(Severity.WARNING, "Battery low (30%)")]),           # Boundary: warning.
    (16, [(Severity.WARNING, "Battery low (16%)")]),
    (15, [(Severity.CRITICAL, "Battery critically low (15%)")]),  # Boundary: critical.
    (0, [(Severity.CRITICAL, "Battery critically low (0%)")]),
])
def test_battery_thresholds(thresholds, level, expected):
    assert messages(evaluate_device(make_status(battery_percent=level), thresholds)) == expected


def test_low_battery_while_charging_is_not_reported(thresholds):
    status = make_status(battery_percent=5, is_charging=True)
    assert evaluate_device(status, thresholds) == []


def test_unknown_battery_level_is_a_warning(thresholds):
    status = make_status(battery_percent=None)
    assert messages(evaluate_device(status, thresholds)) == [
        (Severity.WARNING, "Battery level not reported"),
    ]


def test_mains_powered_hub_ignores_battery_and_missing_signal(thresholds):
    hub = make_status(
        kind=DeviceKind.BASE_STATION, has_battery=False, battery_percent=None,
        is_charging=None, signal_bars=None,
    )
    assert evaluate_device(hub, thresholds) == []


@pytest.mark.parametrize("bars, expected", [
    (3, []),
    (2, [(Severity.WARNING, "Weak signal (2/5 bars)")]),
    (0, [(Severity.WARNING, "Weak signal (0/5 bars)")]),
])
def test_signal_threshold(thresholds, bars, expected):
    assert messages(evaluate_device(make_status(signal_bars=bars), thresholds)) == expected


def test_evaluate_sorts_critical_first_and_keeps_device_order(thresholds):
    statuses = [
        make_status(device_id="A", name="A", signal_bars=1),
        make_status(device_id="B", name="B", online=False),
        make_status(device_id="C", name="C", battery_percent=20),
    ]
    issues = evaluate(statuses, thresholds)
    assert [(i.device_name, i.severity) for i in issues] == [
        ("B", Severity.CRITICAL),
        ("A", Severity.WARNING),
        ("C", Severity.WARNING),
    ]


def test_worst_severity(thresholds):
    assert worst_severity([]) is None
    warn = evaluate([make_status(battery_percent=25)], thresholds)
    assert worst_severity(warn) is Severity.WARNING
    both = evaluate([make_status(battery_percent=25), make_status(online=False)], thresholds)
    assert worst_severity(both) is Severity.CRITICAL


def test_camera_with_no_status_at_all_is_a_warning_not_healthy(thresholds):
    silent = make_status(battery_percent=None, signal_bars=None, online=None)
    assert messages(evaluate_device(silent, thresholds)) == [
        (Severity.WARNING, "No status received from Arlo"),
    ]


def test_silent_doorbell_is_also_a_warning(thresholds):
    silent = make_status(kind=DeviceKind.DOORBELL, battery_percent=None, signal_bars=None,
                         online=None)
    assert worst_severity(evaluate_device(silent, thresholds)) is Severity.WARNING


def test_partial_status_uses_the_normal_rules(thresholds):
    # Only the online flag is missing: that alone is not a problem.
    assert evaluate_device(make_status(online=None), thresholds) == []
