"""Tests for the battery drain estimator."""

from datetime import datetime, timedelta, timezone

import pytest

from conftest import make_status
from home_media_hub.drain import DrainState, estimate_drain
from home_media_hub.history import Reading

START = datetime(2026, 12, 1, tzinfo=timezone.utc)


def series(levels, hours_apart=12, **status_fields):
    """Build readings for one camera: battery ``levels`` at regular intervals.

    A level may also be a ``(level, {field: value})`` pair to set extra
    fields (e.g. charging) on just that reading.
    """
    readings = []
    for index, level in enumerate(levels):
        extra = dict(status_fields)
        if isinstance(level, tuple):
            level, more = level
            extra.update(more)
        status = make_status(battery_percent=level, **extra)
        readings.append(Reading(START + timedelta(hours=index * hours_apart), status))
    return readings


def test_steady_drain_gives_rate_and_days_left():
    # 80 -> 76 over two days (12-hourly readings): 2% per day.
    estimate = estimate_drain(series([80, 79, 78, 77, 76]))
    assert estimate.state is DrainState.DRAINING
    assert estimate.percent_per_day == pytest.approx(2.0)
    assert estimate.days_left == pytest.approx(38.0)  # 76% / 2% per day.
    assert estimate.hours_of_data == pytest.approx(48.0)


def test_fitted_line_smooths_out_a_wobble():
    # One reading wobbles up by 1; the estimate barely moves.
    smooth = estimate_drain(series([80, 79, 78, 77, 76]))
    wobbly = estimate_drain(series([80, 79, 79, 77, 76]))
    assert wobbly.state is DrainState.DRAINING
    assert wobbly.percent_per_day == pytest.approx(smooth.percent_per_day, abs=0.5)


def test_no_readings_or_no_battery_values_means_learning():
    assert estimate_drain([]).state is DrainState.LEARNING
    assert estimate_drain(series([None, None, None])).state is DrainState.LEARNING


@pytest.mark.parametrize("levels, hours_apart", [
    ([80, 79], 24),          # Long enough, but only 2 readings.
    ([80, 79, 78, 77], 6),   # Enough readings, but only 18 hours.
])
def test_too_little_data_means_learning(levels, hours_apart):
    estimate = estimate_drain(series(levels, hours_apart=hours_apart))
    assert estimate.state is DrainState.LEARNING
    assert estimate.percent_per_day is None


def test_minimums_can_be_adjusted():
    estimate = estimate_drain(series([80, 79], hours_apart=1), min_hours=1, min_readings=2)
    assert estimate.state is DrainState.DRAINING


def test_flat_battery_is_stable_not_a_huge_days_left():
    estimate = estimate_drain(series([100, 100, 100, 100]))
    assert estimate.state is DrainState.STABLE
    assert estimate.days_left is None
    assert estimate.percent_per_day == 0.0


def test_charging_now():
    estimate = estimate_drain(series([50, 51, (55, {"is_charging": True})]))
    assert estimate.state is DrainState.CHARGING


def test_on_charger_but_not_charging():
    estimate = estimate_drain(series([99, (100, {"charger_connected": True})]))
    assert estimate.state is DrainState.ON_CHARGER


def test_recharge_starts_a_new_discharge_period():
    # Drained to 20, was recharged to 90, now draining again. Only the new
    # period (90 -> 88) counts, so the old fast drain doesn't skew things.
    levels = [40, 30, 20, 90, 89, 88]
    estimate = estimate_drain(series(levels, hours_apart=24))
    assert estimate.state is DrainState.DRAINING
    assert estimate.percent_per_day == pytest.approx(1.0)
    assert estimate.hours_of_data == pytest.approx(48.0)


def test_time_on_charger_is_excluded_from_the_period():
    levels = [60, (70, {"charger_connected": True}), 70, 69, 68]
    estimate = estimate_drain(series(levels, hours_apart=24))
    assert estimate.percent_per_day == pytest.approx(1.0)
    assert estimate.hours_of_data == pytest.approx(48.0)  # Only after unplugging.


def test_small_rise_is_wobble_not_a_recharge():
    # +2 is below the recharge jump, so the period is not split.
    estimate = estimate_drain(series([80, 78, 80, 76, 74], hours_apart=12))
    assert estimate.hours_of_data == pytest.approx(48.0)


def test_readings_without_battery_are_skipped_not_fatal():
    estimate = estimate_drain(series([80, None, 79, 78, 77]))
    assert estimate.state is DrainState.DRAINING
