"""Estimate how fast each battery drains and how many days it has left.

How it works, in plain English
------------------------------
1. Take one camera's stored readings, oldest first.
2. Find the *current discharge period*: walk backwards from the newest
   reading and stop at the last time the camera was on a charger, or where
   the battery level jumped up (it was recharged in between).
3. If that period is long enough to be meaningful (by default at least
   24 hours and 3 readings), fit a straight line through the battery
   levels over time. The line's slope is the drain rate in % per day.
4. Days left = current battery % / drain rate.

Why a fitted line instead of "first minus last"?
    Arlo reports whole percentages and they wobble by a point or so. A
    least-squares line uses every reading, so one odd value barely moves it.

This module is pure logic (no Arlo, no database), so it is easy to test.
"""

from dataclasses import dataclass
from enum import Enum

# A rise of at least this many percentage points between two readings means
# the battery was recharged in between. Smaller rises are treated as normal
# wobble in Arlo's reported level.
RECHARGE_JUMP = 3

# Drain slower than this (% per day) is reported as "stable" rather than as
# a tiny rate with an enormous, meaningless "days left" figure.
STABLE_RATE = 0.1

DEFAULT_MIN_HOURS = 24.0
DEFAULT_MIN_READINGS = 3


class DrainState(str, Enum):
    """What we can say about a battery right now."""

    LEARNING = "learning"      # Not enough data yet for an estimate.
    CHARGING = "charging"      # Charging now.
    ON_CHARGER = "on_charger"  # Charger connected but not charging (e.g. full).
    STABLE = "stable"          # Not measurably draining.
    DRAINING = "draining"      # Draining; rate and days left are known.


@dataclass(frozen=True)
class DrainEstimate:
    """The result of :func:`estimate_drain` for one device."""

    state: DrainState
    percent_per_day: float | None = None  # Positive number, e.g. 4.0.
    days_left: float | None = None
    hours_of_data: float = 0.0            # Length of the period analysed.


def _is_on_charger(status):
    return bool(status.is_charging) or bool(status.charger_connected)


def _current_discharge_period(readings):
    """Return the newest unbroken run of off-charger readings, oldest first."""
    period = [readings[-1]]
    for older in reversed(readings[:-1]):
        newer = period[0]
        recharged_between = newer.status.battery_percent - older.status.battery_percent
        if _is_on_charger(older.status) or recharged_between >= RECHARGE_JUMP:
            break
        period.insert(0, older)
    return period


def _slope_per_day(period):
    """Least-squares slope of battery % against time, in % per day."""
    start = period[0].taken_at
    xs = [(r.taken_at - start).total_seconds() / 86400 for r in period]
    ys = [r.status.battery_percent for r in period]
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    numerator = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    denominator = sum((x - mean_x) ** 2 for x in xs)
    return numerator / denominator


def estimate_drain(readings, min_hours=DEFAULT_MIN_HOURS, min_readings=DEFAULT_MIN_READINGS):
    """Estimate drain for ONE device.

    :param readings: That device's :class:`~home_media_hub.history.Reading`
        objects, oldest first. Readings without a battery level are ignored.
    :param min_hours: Shortest discharge period worth estimating from.
    :param min_readings: Fewest readings worth estimating from.
    """
    usable = [r for r in readings if r.status.battery_percent is not None]
    if not usable:
        return DrainEstimate(DrainState.LEARNING)

    latest = usable[-1].status
    if latest.is_charging:
        return DrainEstimate(DrainState.CHARGING)
    if latest.charger_connected:
        return DrainEstimate(DrainState.ON_CHARGER)

    period = _current_discharge_period(usable)
    hours = (period[-1].taken_at - period[0].taken_at).total_seconds() / 3600
    if len(period) < min_readings or hours < min_hours:
        return DrainEstimate(DrainState.LEARNING, hours_of_data=hours)

    rate = -_slope_per_day(period)  # Draining means a falling line.
    if rate < STABLE_RATE:
        return DrainEstimate(DrainState.STABLE, percent_per_day=max(rate, 0.0),
                             hours_of_data=hours)
    return DrainEstimate(
        DrainState.DRAINING,
        percent_per_day=rate,
        days_left=latest.battery_percent / rate,
        hours_of_data=hours,
    )


# How far back to look in history when estimating drain.
HISTORY_DAYS = 30


def estimates_from_history(store, statuses, now, include_current=False):
    """Return ``{device_id: DrainEstimate}`` for every battery device.

    :param store: An open :class:`~home_media_hub.history.HistoryStore`
        (or ``None`` when there is no history yet).
    :param statuses: The current readings.
    :param now: The current time (timezone-aware).
    :param include_current: True when ``statuses`` were NOT saved to the
        store, so they are added in memory and still count.
    """
    # Imported here to keep this module free of database code at import time.
    from home_media_hub.history import Reading

    estimates = {}
    for status in statuses:
        if not status.has_battery:
            continue
        readings = []
        if store is not None:
            # By serial number, so two cameras with the same name stay apart.
            readings = store.readings(device_id=status.device_id, days=HISTORY_DAYS, now=now)
        if include_current:
            readings.append(Reading(now, status))
        estimates[status.device_id] = estimate_drain(readings)
    return estimates
