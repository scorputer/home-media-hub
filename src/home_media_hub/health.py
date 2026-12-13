"""Turn device readings into a list of health issues.

This module is pure logic: it takes :class:`DeviceStatus` objects and
:class:`Thresholds` in, and returns :class:`HealthIssue` objects out. It
never talks to Arlo or the disk, which makes every rule easy to unit test.

The rules, in plain English:
    0. A camera or doorbell that sent no status at all gets a WARNING.
       "No news" must never look like "good news".
    1. A device that Arlo reports as unavailable is CRITICAL.
    2. A battery device whose level is unknown gets a WARNING.
    3. A battery at or below ``battery_critical`` is CRITICAL, at or below
       ``battery_warning`` is a WARNING, unless it is currently charging.
    4. Signal at or below ``signal_warning`` bars is a WARNING.
    5. A battery expected to run out within ``days_left_warning`` days is a
       WARNING (skipped if the battery is already critically low, since
       that issue is more urgent and says the same thing).
"""

from home_media_hub.drain import DrainState
from home_media_hub.models import DeviceKind, HealthIssue, Severity


def _describe_days(days):
    """Turn a days-left number into friendly text."""
    if days < 1:
        return "less than a day"
    rounded = round(days)
    return f"about {rounded} day" + ("" if rounded == 1 else "s")


def evaluate_device(status, thresholds, estimate=None):
    """Return the list of issues for a single device (possibly empty).

    :param estimate: Optional :class:`~home_media_hub.drain.DrainEstimate`
        for this device, used by the "runs out soon" rule.
    """
    issues = []

    # A small helper so each rule below reads as one short line.
    def add(severity, message):
        issues.append(HealthIssue(status.device_id, status.name, severity, message))

    # Rule 0: nothing reported. Hubs are excluded because a mains-powered,
    # wired hub legitimately has no battery or signal values.
    no_status = (
        status.online is None
        and status.battery_percent is None
        and status.signal_bars is None
    )
    if no_status and status.kind is not DeviceKind.BASE_STATION:
        add(Severity.WARNING, "No status received from Arlo")
        return issues

    # Rule 1: offline. If the device is offline, other values are stale, so
    # we stop here rather than piling on misleading battery/signal issues.
    if status.online is False:
        add(Severity.CRITICAL, "Device is offline (unavailable)")
        return issues

    # Rules 2 and 3: battery.
    if status.has_battery:
        level = status.battery_percent
        if level is None:
            add(Severity.WARNING, "Battery level not reported")
        elif status.is_charging:
            pass  # Low but charging: it is already being dealt with.
        elif level <= thresholds.battery_critical:
            add(Severity.CRITICAL, f"Battery critically low ({level}%)")
        elif level <= thresholds.battery_warning:
            add(Severity.WARNING, f"Battery low ({level}%)")

    # Rule 5: expected to run out soon (based on drain history).
    already_critical = any(issue.severity is Severity.CRITICAL for issue in issues)
    if (
        estimate is not None
        and estimate.state is DrainState.DRAINING
        and thresholds.days_left_warning > 0
        and estimate.days_left <= thresholds.days_left_warning
        and not already_critical
    ):
        add(Severity.WARNING,
            f"Battery expected to run out in {_describe_days(estimate.days_left)}")

    # Rule 4: weak signal. Unknown signal (None) is normal for wired devices
    # such as the SmartHub, so it is not treated as a problem.
    if status.signal_bars is not None and status.signal_bars <= thresholds.signal_warning:
        add(Severity.WARNING, f"Weak signal ({status.signal_bars}/5 bars)")

    return issues


def evaluate(statuses, thresholds, estimates=None):
    """Return all issues for all devices, most severe first.

    :param estimates: Optional mapping of device_id to DrainEstimate.

    ``sorted`` is stable, so devices keep their original order within the
    same severity.
    """
    estimates = estimates or {}
    issues = [
        issue
        for status in statuses
        for issue in evaluate_device(status, thresholds, estimates.get(status.device_id))
    ]
    return sorted(issues, key=lambda issue: issue.severity.rank, reverse=True)


def worst_severity(issues):
    """Return the most severe :class:`Severity` in ``issues``, or None if empty."""
    if not issues:
        return None
    return max((issue.severity for issue in issues), key=lambda severity: severity.rank)
