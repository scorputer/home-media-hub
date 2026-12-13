"""Copy Arlo video clips from the hub's USB stick to a collection folder.

Where the files come from
-------------------------
The SmartHub records MP4 clips onto its USB stick. With a USB switch, that
stick can be moved to the router, which shares it on the network. The
``source`` in ``[clips]`` points at that share; ``destination`` is where
clips are collected (another share, a NAS, or a local folder).

Safety rules this module follows
--------------------------------
* **The source is read-only.** Nothing on the stick is ever changed,
  renamed or deleted: the hub manages its own files.
* **No half-copied clips.** Each file is copied to ``<name>.partial`` and
  renamed only once complete, so an interrupted copy (network drop, PC
  sleep) never leaves a broken clip that looks finished.
* **Run it as often as you like.** A clip already in the destination
  (same name and size) is skipped, so repeated imports only copy new clips.

How clips are sorted
--------------------
The SmartHub writes clips into numbered folders, ``Arlo/000000``,
``Arlo/000001`` and so on. Each file name holds the camera's ID (its
serial number), a counter and the recording date and time, e.g.
``AB63367JD3A59_00000a1a_20261031_203141.mp4``. They are collected as:

``<destination>/<camera>/<YYYY-MM-DD>/<file>.mp4``

* Camera: if any folder or file name on the stick contains a camera's
  serial number, the clip goes under that camera's name. Cameras that
  share a name get the end of their serial added, e.g. ``es2 (D3A59)``.
  Anything unrecognised goes to ``unknown-camera``: never silently dropped.
* Date, first match wins:

  1. a ``YYYYMMDD_HHMMSS`` recording time in the file name (the hub's
     own naming, so this is what a real stick uses);
  2. a ``YYYYMMDD`` folder name;
  3. the file's last-modified time.

  The hub's six-digit numbered folders are never taken for dates.
"""

import re
import shutil
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from home_media_hub.models import distinct_names

VIDEO_SUFFIXES = {".mp4"}
UNKNOWN_CAMERA = "unknown-camera"
PARTIAL_SUFFIX = ".partial"

# Characters Windows does not allow in file or folder names.
_INVALID_NAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
# A folder named like 20261212.
_DATE_FOLDER = re.compile(r"^(\d{4})(\d{2})(\d{2})$")
# A recording time inside a file name, like "..._20261031_203141.mp4".
# Only the date part is captured; the (?<!\d) and (?!\d) make sure the
# digits are not part of a longer number such as the clip counter.
_DATE_IN_NAME = re.compile(r"(?<!\d)(\d{4})(\d{2})(\d{2})_\d{6}(?!\d)")


class ClipError(Exception):
    """Raised when an import cannot start (e.g. a share is unreachable)."""


@dataclass(frozen=True)
class PlannedCopy:
    """One clip and where it should go."""

    source: Path
    target: Path
    camera: str
    day: date


@dataclass
class ImportResult:
    """What an import did."""

    copied: list = field(default_factory=list)   # PlannedCopy for each new clip.
    skipped: int = 0                              # Already in the destination.
    failed: list = field(default_factory=list)   # (source path, error text) pairs.


def safe_folder_name(text):
    """Make ``text`` safe to use as a Windows folder name."""
    cleaned = _INVALID_NAME_CHARS.sub("_", str(text)).strip().rstrip(".")
    return cleaned or "unnamed"


def camera_folder_names(devices):
    """Map each serial number (upper case) to the folder name for its clips.

    :param devices: ``{serial: camera name}``, e.g. from the history database.
    """
    # Two cameras called "es2" get the end of their serials added.
    return {serial.upper(): safe_folder_name(label)
            for serial, label in distinct_names(devices).items()}


def find_clips(source):
    """Return every video file under ``source``, in a stable order."""
    return sorted(
        path for path in Path(source).rglob("*")
        if path.is_file() and path.suffix.lower() in VIDEO_SUFFIXES
    )


def _camera_for(parts, folders):
    """Return the camera folder for a clip whose path is split into ``parts``."""
    for part in parts:
        upper = part.upper()
        for serial, folder in folders.items():
            if serial in upper:
                return folder
    return UNKNOWN_CAMERA


def _date_from(match):
    """Turn a (year, month, day) regex match into a date, or None if invalid."""
    if match is None:
        return None
    try:
        return date(*(int(group) for group in match.groups()))
    except ValueError:
        return None  # e.g. "20261399" is not a real date.


def _day_for(folder_parts, path):
    """Return the recording date of the clip at ``path``.

    Tries the file name's recording time, then a YYYYMMDD folder, then the
    file's modified time (see "How clips are sorted" above).
    """
    from_name = _date_from(_DATE_IN_NAME.search(path.stem))
    if from_name:
        return from_name
    for part in folder_parts:
        from_folder = _date_from(_DATE_FOLDER.match(part))
        if from_folder:
            return from_folder
    return datetime.fromtimestamp(path.stat().st_mtime).date()


def plan_import(source, destination, devices):
    """Return a :class:`PlannedCopy` for every clip found under ``source``."""
    source, destination = Path(source), Path(destination)
    folders = camera_folder_names(devices)
    plans = []
    for clip in find_clips(source):
        parts = clip.relative_to(source).parts
        camera = _camera_for(parts, folders)
        day = _day_for(parts[:-1], clip)
        target = destination / camera / day.isoformat() / clip.name
        plans.append(PlannedCopy(source=clip, target=target, camera=camera, day=day))
    return plans


def _numbered(target, number):
    """``clip.mp4`` -> ``clip-2.mp4`` (number 0 returns the original name)."""
    if number == 0:
        return target
    return target.with_name(f"{target.stem}-{number}{target.suffix}")


def _existing_copy_or_free_name(target, size):
    """Return (already_imported, path_to_use) for a clip of ``size`` bytes.

    If ``clip.mp4`` exists with a different size (a different recording
    that happens to share the name), the new one becomes ``clip-1.mp4``,
    and so on. Checking every numbered variant means a later import still
    recognises those clips as already copied.
    """
    number = 0
    while True:
        candidate = _numbered(target, number)
        if not candidate.exists():
            return False, candidate
        if candidate.stat().st_size == size:
            return True, candidate
        number += 1


def import_clips(source, destination, devices, copy=shutil.copy2):
    """Copy new clips from ``source`` into ``destination``.

    :param devices: ``{serial: camera name}`` used to name camera folders.
    :param copy: The copy function (tests pass a failing one to check
        error handling).
    :raises ClipError: if the source or destination cannot be used at all.
    :return: An :class:`ImportResult`. Individual clips that fail are
        listed in ``failed`` without stopping the rest of the import.
    """
    source, destination = Path(source), Path(destination)
    if not source.is_dir():
        raise ClipError(
            f"Clip source not reachable: {source}. Is the USB stick switched to the router?"
        )
    try:
        destination.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ClipError(f"Clip destination not usable: {destination} ({exc})") from exc

    result = ImportResult()
    for plan in plan_import(source, destination, devices):
        partial = None
        try:
            size = plan.source.stat().st_size
            already, target = _existing_copy_or_free_name(plan.target, size)
            if already:
                result.skipped += 1
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            partial = target.with_name(target.name + PARTIAL_SUFFIX)
            copy(plan.source, partial)
            partial.replace(target)  # Only now does the clip appear under its real name.
            result.copied.append(PlannedCopy(plan.source, target, plan.camera, plan.day))
        except OSError as exc:
            result.failed.append((plan.source, str(exc)))
            if partial is not None:
                partial.unlink(missing_ok=True)  # Never leave half-copied files behind.
    return result


@dataclass(frozen=True)
class CollectedClip:
    """A clip already in the destination, for the GUI's list."""

    camera: str
    day: str
    name: str
    size_bytes: int
    path: Path


def collected_clips(destination, limit=50):
    """Return the most recent clips in ``destination``, newest first.

    Expects the ``<camera>/<YYYY-MM-DD>/<file>`` layout this module creates.
    """
    destination = Path(destination)
    if not destination.is_dir():
        return []
    clips = []
    for path in find_clips(destination):
        relative = path.relative_to(destination).parts
        if len(relative) != 3:
            continue  # Not something this module put there.
        camera, day, name = relative
        clips.append(CollectedClip(camera, day, name, path.stat().st_size, path))
    # Newest day first, then newest file; the name breaks exact ties so the
    # list doesn't shuffle between page loads.
    clips.sort(key=lambda clip: (clip.day, clip.path.stat().st_mtime, clip.name),
               reverse=True)
    return clips[:limit]
