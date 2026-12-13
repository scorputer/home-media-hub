"""Format readings and issues as plain text for the terminal.

Only plain ASCII characters are used so the output displays correctly in
any Windows console, log file or email, whatever its text encoding.
"""

from home_media_hub.health import worst_severity


def _fmt_battery(status):
    """Battery column text: "mains", "?" (unknown) or e.g. "85% (charging)"."""
    if not status.has_battery:
        return "mains"
    if status.battery_percent is None:
        return "?"
    suffix = " (charging)" if status.is_charging else ""
    return f"{status.battery_percent}%{suffix}"


def _fmt_signal(status):
    """Signal column text: "-" when not reported (normal for wired devices)."""
    return "-" if status.signal_bars is None else f"{status.signal_bars}/5"


def _fmt_online(status):
    """Status column text. OFFLINE is upper-case so it stands out."""
    return {True: "online", False: "OFFLINE", None: "?"}[status.online]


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


def format_status_table(statuses):
    """Return a table with one row per device."""
    headers = ("Device", "Type", "Battery", "Signal", "Status")
    rows = [
        (s.name, s.kind.value, _fmt_battery(s), _fmt_signal(s), _fmt_online(s))
        for s in statuses
    ]
    return _format_table(headers, rows)


def format_issues(issues):
    """Return one line per issue, or a reassuring message if there are none."""
    if not issues:
        return "All devices healthy."
    return "\n".join(
        f"[{issue.severity.value.upper()}] {issue.device_name}: {issue.message}"
        for issue in issues
    )


def format_report(statuses, issues):
    """Return the full report shown by ``hmh check``."""
    if not statuses:
        return "No Arlo devices found on this account."
    worst = worst_severity(issues)
    summary = "OK" if worst is None else worst.value.upper()
    return "\n\n".join([
        f"Arlo health check: {summary}",
        format_status_table(statuses),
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
