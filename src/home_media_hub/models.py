"""Plain data types shared across the package.

Why a separate module?
    These classes contain no Arlo- or pyaarlo-specific code. Keeping them
    "plain" means the health rules, the history database and the report
    printer can all be tested without a network connection or an Arlo
    account: tests simply build these objects by hand.

Beginner notes:
    * ``@dataclass`` writes the boring ``__init__``/``__repr__``/``__eq__``
      methods for us based on the annotated fields.
    * ``frozen=True`` makes instances read-only after creation, so a reading
      cannot be changed by accident once it has been taken.
    * ``int | None`` means "an int, or None". We use ``None`` to mean
      "Arlo did not tell us", which is very different from a real value
      such as 0% battery.
"""

from dataclasses import dataclass
from enum import Enum


class DeviceKind(str, Enum):
    """The kinds of Arlo device the checker reports on.

    Inheriting from ``str`` as well as ``Enum`` lets the value be stored in
    the database or printed as plain text (e.g. ``"camera"``).
    """

    CAMERA = "camera"
    DOORBELL = "doorbell"
    BASE_STATION = "base_station"  # The SmartHub / base station itself.


@dataclass(frozen=True)
class DeviceStatus:
    """A point-in-time health reading for one device.

    ``None`` always means "Arlo did not report this value", never a guess.
    """

    device_id: str                    # Arlo's unique id (the serial number).
    name: str                         # The friendly name shown in the Arlo app.
    kind: DeviceKind
    model: str | None = None          # Arlo model id, e.g. "VMC4041P".
    has_battery: bool = False         # False for mains-powered devices like the hub.
    battery_percent: int | None = None
    is_charging: bool | None = None
    signal_bars: int | None = None    # Arlo's 0-5 signal scale.
    online: bool | None = None        # True = connected, False = unavailable.
    # True when a charger is connected (it may or may not be charging yet).
    charger_connected: bool | None = None
    # The camera's Power Management setting from the Arlo app, as Arlo's
    # number (e.g. 2). Kept as a number until the meaning of each value is
    # confirmed on real hardware.
    power_save_mode: int | None = None


class Severity(str, Enum):
    """How urgent a health issue is."""

    WARNING = "warning"
    CRITICAL = "critical"

    @property
    def rank(self):
        """Return a sortable number: higher means more severe.

        Enums do not sort by importance on their own, so this gives the
        report and the CLI exit code a simple way to find the worst issue.
        """
        return {"warning": 1, "critical": 2}[self.value]


@dataclass(frozen=True)
class HealthIssue:
    """A problem found on a device, ready to be shown to a person."""

    device_id: str
    device_name: str
    severity: Severity
    message: str                      # Human-readable, e.g. "Battery low (12%)".
