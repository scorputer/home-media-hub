"""Format readings and issues as plain text for the terminal.

Only plain ASCII characters are used so the output displays correctly in
any Windows console, log file or email, whatever its text encoding.
"""

from home_media_hub.drain import DrainState
from home_media_hub.health import worst_severity


def _fmt_battery(status):
    """Battery column text: "mains", "?" (unknown) or e.g. "85% (charging)"."""
    if not status.has_battery:
        return "mains"
    if status.battery_percent is None:
        return "?"
    if status.is_charging:
        suffix = " (charging)"
    elif status.charger_connected:
        suffix = " (plugged in)"  # Connected but not charging, e.g. already full.
    else:
        suffix = ""
    return f"{status.battery_percent}%{suffix}"


def _fmt_signal(status):
    """Signal column text: "-" when not reported (normal for wired devices)."""
    return "-" if status.signal_bars is None else f"{status.signal_bars}/5"


def _fmt_online(status):
    """Status column text. OFFLINE is upper-case so it stands out."""
    return {True: "online", False: "OFFLINE", None: "?"}[status.online]


def _fmt_power(status):
    """Power column: Arlo's Power Management setting number, or "-"."""
    return "-" if status.power_save_mode is None else str(status.power_save_mode)


def _fmt_drain(status, estimate):
    """Drain column, e.g. "4.0%/day", "learning", "stable" or "-"."""
    if not status.has_battery or estimate is None:
        return "-"
    if estimate.state is DrainState.DRAINING:
        return f"{estimate.percent_per_day:.1f}%/day"
    if estimate.state is DrainState.ON_CHARGER:
        return "-"
    return estimate.state.value  # "learning", "charging" or "stable".


def _fmt_days_left(estimate):
    """Days-left column, e.g. "~3", "<1" or "-"."""
    if estimate is None or estimate.state is not DrainState.DRAINING:
        return "-"
    if estimate.days_left < 1:
        return "<1"
    return f"~{round(estimate.days_left)}"


def _format_table(headers, rows):
    """Return ``rows`` as a fixed-width text table under ``headers``."""
    # Each column is as wide as its longest cell (header included).
    # ``zip(headers, *rows)`` turns a list of rows into a list of columns.
    widths = [max(len(str(cell)) for cell in column) for column in zip(headers, *rows)]

    def line(cells):
        # ljust pads each cell with spaces; rstrip removes trailing spaces.
        return "  ".join(str(cell).ljust(width) for cell, width in zip(cells, widths)).rstrip()

    divider = "  ".join("-" * width for width in widths)
    return "\n".join([line(headers), divider] + [line(row) for row in rows])


STATUS_HEADERS = ("Device", "Type", "Battery", "Signal", "Power", "Drain", "Days left",
                  "Status")


def status_cells(status, estimate=None):
    """Return one device's table cells, matching :data:`STATUS_HEADERS`.

    Shared by the text report and the browser GUI so both always agree.
    """
    return (
        status.name, status.kind.value, _fmt_battery(status), _fmt_signal(status),
        _fmt_power(status), _fmt_drain(status, estimate), _fmt_days_left(estimate),
        _fmt_online(status),
    )


def format_status_table(statuses, estimates=None):
    """Return a table with one row per device.

    :param estimates: Optional mapping of device_id to DrainEstimate.
    """
    estimates = estimates or {}
    rows = [status_cells(s, estimates.get(s.device_id)) for s in statuses]
    return _format_table(STATUS_HEADERS, rows)


def format_issues(issues):
    """Return one line per issue, or a reassuring message if there are none."""
    if not issues:
        return "All devices healthy."
    return "\n".join(
        f"[{issue.severity.value.upper()}] {issue.device_name}: {issue.message}"
        for issue in issues
    )


def format_report(statuses, issues, estimates=None):
    """Return the full report shown by ``hmh check``."""
    if not statuses:
        return "No Arlo devices found on this account."
    worst = worst_severity(issues)
    summary = "OK" if worst is None else worst.value.upper()
    return "\n\n".join([
        f"Arlo health check: {summary}",
        format_status_table(statuses, estimates),
        format_issues(issues),
    ])


def format_history(readings):
    """Return a table of stored readings for ``hmh history``."""
    if not readings:
        return "No readings found for that period."
    headers = ("Time (UTC)", "Device", "Battery", "Signal", "Status")
    rows = [
        (
            r.taken_at.strftime("%Y-%m-%d %H:%M"),
            r.status.name,
            _fmt_battery(r.status),
            _fmt_signal(r.status),
            _fmt_online(r.status),
        )
        for r in readings
    ]
    return _format_table(headers, rows)
