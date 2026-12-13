"""Copy Arlo clips from the hub's USB stick into a clip repository, and search them.

Where the files come from
-------------------------
The SmartHub records MP4 clips onto its USB stick, inside an ``Arlo``
folder split into numbered folders: ``Arlo/000000``, ``Arlo/000001`` and so
on. Each file name says which camera recorded it and when::

    AB63367JD3A59_00000a1a_20261031_203141.mp4
    ^ camera ID   ^ counter ^ date   ^ time (20:31:41)
      (serial)

The ``stick`` setting in ``[clips]`` points at that ``Arlo`` folder,
wherever it can be reached (for example the router's USB share). The
``repo`` setting is the clip repository: **one flat folder** that every
clip is copied into, with its original name.

Safety rules this module follows
--------------------------------
* **The stick is read-only.** Nothing on it is ever changed, renamed or
  deleted: the hub manages its own files.
* **No half-copied clips.** Each file is copied to ``<name>.partial`` and
  renamed only once complete, so an interrupted copy (network drop, PC
  sleep) never leaves a broken clip that looks finished.
* **Run it as often as you like.** A clip already in the repo (same name
  and size) is skipped, so repeated imports only copy new clips. A
  *different* clip with the same name is kept too, as ``<name>-1.mp4``.

Searching
---------
:func:`index_clips` reads the repo folder and works out each clip's camera
and recording time from its file name; :func:`search_clips` filters that
by camera and by a date/time range. The index is rebuilt from the folder
every time, so it can never be out of date: there is no database to keep
in step with the files.
"""

import os
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from home_media_hub.config import is_inside
from home_media_hub.models import distinct_names

VIDEO_SUFFIXES = {".mp4"}
PARTIAL_SUFFIX = ".partial"
# Label and search key for clips whose file name doesn't say which camera.
UNKNOWN_CAMERA = "Unknown camera"
UNKNOWN_KEY = "unknown"

# The hub's own naming: <camera ID>_<hex counter>_<YYYYMMDD>_<HHMMSS>.
_ARLO_NAME = re.compile(
    r"^(?P<serial>[A-Za-z0-9]+)_(?P<counter>[0-9A-Fa-f]+)_(?P<date>\d{8})_(?P<time>\d{6})$"
)


class ClipError(Exception):
    """Raised when an import cannot start (e.g. a share is unreachable)."""


# --- reading the hub's file names ------------------------------------------------


@dataclass(frozen=True)
class ClipName:
    """What a hub file name tells us about a clip."""

    serial: str             # Camera ID, upper case.
    recorded_at: datetime   # As written by the hub (its own clock and time zone).


def parse_clip_name(file_name):
    """Read camera and time from a hub file name, or return None.

    >>> parse_clip_name("AB63367JD3A59_00000a1a_20261031_203141.mp4").recorded_at
    datetime.datetime(2026, 10, 31, 20, 31, 41)
    """
    match = _ARLO_NAME.match(Path(file_name).stem)
    if match is None:
        return None
    try:
        recorded_at = datetime.strptime(match["date"] + match["time"], "%Y%m%d%H%M%S")
    except ValueError:
        return None  # e.g. month 13: not something the hub wrote.
    return ClipName(serial=match["serial"].upper(), recorded_at=recorded_at)


# --- copying from the stick to the repo ---------------------------------------


@dataclass
class ImportResult:
    """What an import did."""

    copied: list = field(default_factory=list)   # Repo path of each new clip.
    skipped: int = 0                              # Already in the repo.
    failed: list = field(default_factory=list)   # (stick path, error text) pairs.


def find_clips(stick):
    """Return every video file under ``stick`` (all numbered folders), sorted."""
    return sorted(
        path for path in Path(stick).rglob("*")
        if path.is_file() and path.suffix.lower() in VIDEO_SUFFIXES
    )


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


@dataclass(frozen=True)
class ScanResult:
    """What a folder holds, compared with the repo."""

    folder: Path
    found: int          # Video files anywhere under the folder.
    new: list           # Paths of those not yet in the repo, in import order.

    @property
    def already(self):
        """How many of the videos are already in the repo."""
        return self.found - len(self.new)


def clean_folder_text(text):
    """Tidy a typed or pasted folder path.

    Windows' "Copy as path" wraps the path in double quotes, and pasting
    often brings stray spaces, so both are removed.
    """
    return str(text).strip().strip('"').strip()


def scan_folder(folder, repo):
    """Find the videos under ``folder`` that are not yet in ``repo``.

    Nothing is copied or changed. Used to show "N new clips to import"
    before an import starts, and by the import itself.

    :raises ClipError: if the folder can't be used as an import source.
    """
    text = clean_folder_text(folder)
    if not text:
        raise ClipError("Enter the folder to import clips from.")
    folder, repo = Path(text), Path(repo)
    if not folder.is_dir():
        raise ClipError(
            f"Folder not found or not reachable: {folder}. "
            "If it's the USB stick, is it switched to the router?"
        )
    if is_inside(folder, repo) or is_inside(repo, folder):
        raise ClipError("Choose a folder outside the clip repo (and not one containing it).")
    clips = find_clips(folder)
    new = [clip for clip in clips
           if not _existing_copy_or_free_name(repo / clip.name, clip.stat().st_size)[0]]
    return ScanResult(folder=folder, found=len(clips), new=new)


def import_clips(folder, repo, copy=shutil.copy2, progress=None, scan=None):
    """Copy every new clip from ``folder`` (and its sub-folders) into the flat repo.

    :param folder: Usually the stick's ``Arlo`` folder, but any folder of
        clips works, e.g. one they were moved to.
    :param copy: The copy function. ``shutil.copy2`` keeps each file's
        modified time; tests pass a failing one to check error handling.
    :param progress: Optional ``progress(done, total, clip_path)``, called
        after each new clip is handled, so a GUI can show "120 of 2812".
    :param scan: Optional :class:`ScanResult` of ``folder`` made just before,
        to save scanning the folder twice.
    :raises ClipError: if the folder or repo cannot be used at all.
    :return: An :class:`ImportResult`. Individual clips that fail are
        listed in ``failed`` without stopping the rest of the import.
    """
    repo = Path(repo)
    scan = scan or scan_folder(folder, repo)
    try:
        repo.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ClipError(f"Clip repo not usable: {repo} ({exc})") from exc

    result = ImportResult(skipped=scan.already)
    total = len(scan.new)
    for done, clip in enumerate(scan.new, start=1):
        _copy_one(clip, repo, copy, result)
        if progress is not None:
            progress(done, total, clip)
    return result


def _copy_one(clip, repo, copy, result):
    """Copy one clip into the repo, recording the outcome in ``result``."""
    partial = None
    try:
        # Checked again here: another import may have copied it since the scan.
        already, target = _existing_copy_or_free_name(repo / clip.name, clip.stat().st_size)
        if already:
            result.skipped += 1
            return
        partial = target.with_name(target.name + PARTIAL_SUFFIX)
        copy(clip, partial)
        partial.replace(target)  # Only now does the clip appear under its real name.
        result.copied.append(target)
    except OSError as exc:
        result.failed.append((clip, str(exc)))
        if partial is not None:
            partial.unlink(missing_ok=True)  # Never leave half-copied files behind.


# --- indexing and searching the repo -------------------------------------------


@dataclass(frozen=True)
class IndexedClip:
    """One clip in the repo, ready to search and show."""

    name: str
    path: Path
    camera_key: str         # Serial number, or UNKNOWN_KEY; used by the search.
    camera: str             # What to show, e.g. "es2 (D3A59)".
    recorded_at: datetime
    time_from_name: bool    # False: name had no time, so the file's time is used.
    size_bytes: int


def _camera_labels(devices):
    """``{SERIAL: label}``, with same-named cameras told apart."""
    return {serial.upper(): label for serial, label in distinct_names(devices).items()}


def index_clips(repo, devices):
    """Return every clip in the repo folder, newest first.

    :param devices: ``{serial: camera name}`` from the history database, to
        show camera names. A serial not in it is shown as the serial itself.
    """
    repo = Path(repo)
    if not repo.is_dir():
        return []
    labels = _camera_labels(devices)
    clips = []
    # os.scandir lists the folder in one pass and is fast even for many files.
    with os.scandir(repo) as entries:
        for entry in entries:
            path = Path(entry.path)
            if not entry.is_file() or path.suffix.lower() not in VIDEO_SUFFIXES:
                continue  # Sub-folders and .partial files are not clips.
            info = entry.stat()
            parsed = parse_clip_name(entry.name)
            if parsed:
                key, camera = parsed.serial, labels.get(parsed.serial, parsed.serial)
                recorded_at, from_name = parsed.recorded_at, True
            else:
                key, camera = UNKNOWN_KEY, UNKNOWN_CAMERA
                recorded_at, from_name = datetime.fromtimestamp(info.st_mtime), False
            clips.append(IndexedClip(entry.name, path, key, camera, recorded_at,
                                     from_name, info.st_size))
    # The name breaks ties so the order is the same on every page load.
    clips.sort(key=lambda clip: (clip.recorded_at, clip.name), reverse=True)
    return clips


def camera_choices(clips):
    """Return ``[(camera_key, label), ...]`` for the cameras that have clips."""
    return sorted({(c.camera_key, c.camera) for c in clips}, key=lambda kv: kv[1].lower())


def search_clips(clips, camera_key=None, start=None, end=None):
    """Filter indexed clips, keeping their order.

    :param camera_key: A key from :func:`camera_choices`; None means all cameras.
    :param start: Keep clips recorded at or after this time (None: no limit).
    :param end: Keep clips recorded *before* this time (None: no limit).
    """
    return [
        clip for clip in clips
        if (camera_key is None or clip.camera_key == camera_key)
        and (start is None or clip.recorded_at >= start)
        and (end is None or clip.recorded_at < end)
    ]
