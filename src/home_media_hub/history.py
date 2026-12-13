"""Store readings over time in a local SQLite database.

SQLite is a full SQL database stored in a single file and built into
Python, so there is nothing extra to install or run. The history lets you
see battery trends (e.g. "camera 2 drops 5% a day") rather than just
today's number.

Times are stored in UTC as ISO-8601 text (e.g. ``2026-12-12T18:00:00+00:00``)
so they sort correctly and are unaffected by daylight-saving changes.

Upgrading older databases
-------------------------
New columns are added over time. When an existing database is opened,
``_migrate`` adds any missing columns with ``ALTER TABLE ... ADD COLUMN``.
Existing readings are kept; their new columns are simply empty (NULL).
"""

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from home_media_hub.models import DeviceKind, DeviceStatus

# ``IF NOT EXISTS`` makes this safe to run every time the program starts.
_SCHEMA = """
CREATE TABLE IF NOT EXISTS readings (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    taken_at        TEXT    NOT NULL,
    device_id       TEXT    NOT NULL,
    name            TEXT    NOT NULL,
    kind            TEXT    NOT NULL,
    model           TEXT,
    has_battery     INTEGER NOT NULL,
    battery_percent INTEGER,
    is_charging     INTEGER,
    signal_bars     INTEGER,
    online          INTEGER,
    charger_connected INTEGER,
    power_save_mode INTEGER
);
CREATE INDEX IF NOT EXISTS idx_readings_device_time
    ON readings (device_id, taken_at);
"""

# Columns added after the first release, with their SQL type. Databases
# created before a column existed get it added by ``_migrate``.
_ADDED_COLUMNS = {
    "charger_connected": "INTEGER",
    "power_save_mode": "INTEGER",
}


@dataclass(frozen=True)
class Reading:
    """A stored :class:`DeviceStatus` plus the time it was taken."""

    taken_at: datetime
    status: DeviceStatus


def _bool_to_db(value):
    """SQLite has no boolean type: store True/False/None as 1/0/NULL."""
    return None if value is None else int(value)


def _db_to_bool(value):
    return None if value is None else bool(value)


def _utc_now():
    return datetime.now(timezone.utc)


class HistoryStore:
    """Read and write device readings.

    Use it as a context manager so the database file is always closed::

        with HistoryStore(path) as store:
            store.record(statuses)

    Pass ``":memory:"`` as the path for a throw-away database (used in tests).
    """

    def __init__(self, path):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path))
        self._conn.row_factory = sqlite3.Row  # Rows behave like dicts.
        self._conn.executescript(_SCHEMA)
        self._migrate()

    def _migrate(self):
        """Add any columns that an older database is missing."""
        # PRAGMA table_info lists the table's columns; index 1 is the name.
        existing = {row[1] for row in self._conn.execute("PRAGMA table_info(readings)")}
        with self._conn:
            for column, sql_type in _ADDED_COLUMNS.items():
                if column not in existing:
                    # Column names come from our own constant above, never from
                    # user input, so building this statement with an f-string is safe.
                    self._conn.execute(f"ALTER TABLE readings ADD COLUMN {column} {sql_type}")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()
        return False

    def close(self):
        """Close the database connection."""
        self._conn.close()

    def record(self, statuses, taken_at=None):
        """Save one reading per status, all stamped with the same time.

        :param statuses: Iterable of :class:`DeviceStatus`.
        :param taken_at: Timezone-aware datetime; defaults to now (UTC).
        :return: The number of rows written.
        """
        taken_at = (taken_at or _utc_now()).astimezone(timezone.utc).isoformat()
        rows = [
            (
                taken_at, s.device_id, s.name, s.kind.value, s.model,
                int(s.has_battery), s.battery_percent, _bool_to_db(s.is_charging),
                s.signal_bars, _bool_to_db(s.online), _bool_to_db(s.charger_connected),
                s.power_save_mode,
            )
            for s in statuses
        ]
        # ``with self._conn`` wraps the inserts in a transaction: either all
        # rows are saved or, if something fails, none are.
        with self._conn:
            self._conn.executemany(
                "INSERT INTO readings (taken_at, device_id, name, kind, model, has_battery,"
                " battery_percent, is_charging, signal_bars, online, charger_connected,"
                " power_save_mode)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
        return len(rows)

    def readings(self, device_name=None, days=7, now=None, device_id=None):
        """Return readings from the last ``days`` days, oldest first.

        :param device_name: Only this device (case-insensitive), or all if None.
        :param days: How far back to look.
        :param now: Override "now" (tests use this for repeatable results).
        :param device_id: Only this device by serial number. Unlike names,
            serial numbers are unique, so two cameras called "es2" stay apart.
        """
        since = ((now or _utc_now()) - timedelta(days=days)).astimezone(timezone.utc)
        # The "?" placeholders let sqlite3 insert values safely, which
        # prevents SQL-injection problems with names containing quotes.
        sql = "SELECT * FROM readings WHERE taken_at >= ?"
        params = [since.isoformat()]
        if device_name is not None:
            sql += " AND lower(name) = lower(?)"
            params.append(device_name)
        if device_id is not None:
            sql += " AND device_id = ?"
            params.append(device_id)
        sql += " ORDER BY taken_at, id"
        return [self._row_to_reading(row) for row in self._conn.execute(sql, params)]

    def latest_readings(self):
        """Return the most recent reading for every device ever seen.

        Ordered hub(s) first, then by name. Used by the GUI dashboard and to
        name camera folders when importing clips.
        """
        sql = (
            "SELECT * FROM readings WHERE id IN"
            " (SELECT MAX(id) FROM readings GROUP BY device_id)"
            " ORDER BY kind != 'base_station', lower(name), device_id"
        )
        return [self._row_to_reading(row) for row in self._conn.execute(sql)]

    def device_names(self):
        """Return ``{serial number: latest name}`` for every known device."""
        return {r.status.device_id: r.status.name for r in self.latest_readings()}

    @staticmethod
    def _row_to_reading(row):
        status = DeviceStatus(
            device_id=row["device_id"],
            name=row["name"],
            kind=DeviceKind(row["kind"]),
            model=row["model"],
            has_battery=bool(row["has_battery"]),
            battery_percent=row["battery_percent"],
            is_charging=_db_to_bool(row["is_charging"]),
            signal_bars=row["signal_bars"],
            online=_db_to_bool(row["online"]),
            charger_connected=_db_to_bool(row["charger_connected"]),
            power_save_mode=row["power_save_mode"],
        )
        return Reading(taken_at=datetime.fromisoformat(row["taken_at"]), status=status)
