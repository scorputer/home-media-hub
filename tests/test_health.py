"""Tests for the health rules that turn readings into issues."""

import pytest

from conftest import make_status
from home_media_hub.config import Thresholds
from home_media_hub.drain import DrainEstimate, DrainState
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


def _draining(days_left):
    return DrainEstimate(DrainState.DRAINING, percent_per_day=5.0, days_left=days_left)


@pytest.mark.parametrize("days_left, expected", [
    (2.4, "Battery expected to run out in about 2 days"),
    (1.2, "Battery expected to run out in about 1 day"),
    (0.3, "Battery expected to run out in less than a day"),
])
def test_runs_out_soon_warning(thresholds, days_left, expected):
    issues = evaluate_device(make_status(battery_percent=60), thresholds, _draining(days_left))
    assert messages(issues) == [(Severity.WARNING, expected)]


def test_no_runs_out_warning_beyond_threshold_or_when_disabled(thresholds):
    assert evaluate_device(make_status(), thresholds, _draining(10)) == []
    off = Thresholds(days_left_warning=0)
    assert evaluate_device(make_status(), off, _draining(0.5)) == []


def test_runs_out_warning_skipped_when_already_critical(thresholds):
    issues = evaluate_device(make_status(battery_percent=5), thresholds, _draining(1))
    assert messages(issues) == [(Severity.CRITICAL, "Battery critically low (5%)")]


def test_non_draining_estimates_add_nothing(thresholds):
    for state in (DrainState.LEARNING, DrainState.STABLE, DrainState.CHARGING):
        assert evaluate_device(make_status(), thresholds, DrainEstimate(state)) == []


def test_evaluate_matches_estimates_by_device_id(thresholds):
    statuses = [make_status(device_id="A", name="es2"), make_status(device_id="B", name="es2")]
    issues = evaluate(statuses, thresholds, {"B": _draining(1)})
    assert [(i.device_id, i.message) for i in issues] == [
        ("B", "Battery expected to run out in about 1 day"),
    ]
