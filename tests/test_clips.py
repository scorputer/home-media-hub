"""Tests for copying clips from the USB-stick share to the collection folder."""

import os
from datetime import date, datetime

import pytest

from home_media_hub.clips import (
    UNKNOWN_CAMERA,
    ClipError,
    camera_folder_names,
    collected_clips,
    find_clips,
    import_clips,
    plan_import,
    safe_folder_name,
)

DEVICES = {
    "A5FF367JD23DE": "es1",
    "AB63367JD3A59": "es2",
    "AB63367RD00D9": "es2",  # Same name as the camera above.
    "5JX1867CB0DE7": "p2",
}


def make_clip(root, relative, content=b"video-bytes", mtime=None):
    """Create a fake clip file at ``root/relative``."""
    path = root.joinpath(*relative.split("/"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def snapshot(folder):
    """Every file under ``folder`` with its size and modified time."""
    return {
        str(p.relative_to(folder)): (p.stat().st_size, p.stat().st_mtime_ns)
        for p in folder.rglob("*")
    }


@pytest.fixture
def stick(tmp_path):
    """A fake USB-stick share."""
    root = tmp_path / "stick"
    root.mkdir()
    return root


@pytest.fixture
def dest(tmp_path):
    return tmp_path / "collected"


# --- naming -------------------------------------------------------------------


def test_same_named_cameras_get_distinct_folders():
    folders = camera_folder_names(DEVICES)
    assert folders["A5FF367JD23DE"] == "es1"
    assert folders["AB63367JD3A59"] == "es2 (D3A59)"
    assert folders["AB63367RD00D9"] == "es2 (D00D9)"


@pytest.mark.parametrize("raw, expected", [
    ("Front Door", "Front Door"),
    ('Back: "Yard"?', "Back_ _Yard__"),
    ("trailing dots...", "trailing dots"),
    ("   ", "unnamed"),
])
def test_safe_folder_name(raw, expected):
    assert safe_folder_name(raw) == expected


# --- finding and planning -----------------------------------------------------------


def test_find_clips_only_returns_videos(stick):
    make_clip(stick, "a/one.mp4")
    make_clip(stick, "a/two.MP4")
    make_clip(stick, "a/notes.txt")
    assert [p.name for p in find_clips(stick)] == ["one.mp4", "two.MP4"]


def test_camera_from_serial_and_date_from_folder(stick, dest):
    make_clip(stick, "arlo/AB63367JD3A59/20261212/clip1.mp4")
    (plan,) = plan_import(stick, dest, DEVICES)
    assert plan.camera == "es2 (D3A59)"
    assert plan.day == date(2026, 12, 12)
    assert plan.target == dest / "es2 (D3A59)" / "2026-12-12" / "clip1.mp4"


def test_serial_inside_a_file_name_is_recognised(stick, dest):
    make_clip(stick, "arlo/20261212/5JX1867CB0DE7_0001.mp4")
    (plan,) = plan_import(stick, dest, DEVICES)
    assert plan.camera == "p2"


def test_unrecognised_clips_go_to_unknown_camera_with_file_date(stick, dest):
    when = datetime(2026, 11, 30, 15, 0).timestamp()
    make_clip(stick, "misc/clip.mp4", mtime=when)
    (plan,) = plan_import(stick, dest, DEVICES)
    assert plan.camera == UNKNOWN_CAMERA
    assert plan.day == date(2026, 11, 30)


def test_invalid_date_folder_falls_back_to_file_time(stick, dest):
    when = datetime(2026, 1, 2, 12, 0).timestamp()
    make_clip(stick, "20261399/clip.mp4", mtime=when)
    (plan,) = plan_import(stick, dest, DEVICES)
    assert plan.day == date(2026, 1, 2)


# --- importing ----------------------------------------------------------------


def test_import_copies_clips_into_camera_and_date_folders(stick, dest):
    make_clip(stick, "arlo/A5FF367JD23DE/20261212/a.mp4", b"aaa")
    make_clip(stick, "arlo/5JX1867CB0DE7/20261211/b.mp4", b"bbbb")
    result = import_clips(stick, dest, DEVICES)
    assert len(result.copied) == 2 and result.skipped == 0 and result.failed == []
    assert (dest / "es1" / "2026-12-12" / "a.mp4").read_bytes() == b"aaa"
    assert (dest / "p2" / "2026-12-11" / "b.mp4").read_bytes() == b"bbbb"


def test_source_is_never_modified(stick, dest):
    make_clip(stick, "arlo/A5FF367JD23DE/20261212/a.mp4")
    make_clip(stick, "misc/b.mp4")
    before = snapshot(stick)
    import_clips(stick, dest, DEVICES)
    import_clips(stick, dest, DEVICES)
    assert snapshot(stick) == before


def test_running_again_skips_clips_already_collected(stick, dest):
    make_clip(stick, "arlo/A5FF367JD23DE/20261212/a.mp4")
    import_clips(stick, dest, DEVICES)
    second = import_clips(stick, dest, DEVICES)
    assert second.copied == [] and second.skipped == 1


def test_different_clip_with_same_name_is_kept_alongside(stick, dest):
    make_clip(stick, "arlo/A5FF367JD23DE/20261212/a.mp4", b"first")
    import_clips(stick, dest, DEVICES)
    make_clip(stick, "arlo/A5FF367JD23DE/20261212/a.mp4", b"second, longer")
    import_clips(stick, dest, DEVICES)
    third = import_clips(stick, dest, DEVICES)  # Must recognise both copies.
    day = dest / "es1" / "2026-12-12"
    assert (day / "a.mp4").read_bytes() == b"first"
    assert (day / "a-1.mp4").read_bytes() == b"second, longer"
    assert third.copied == [] and third.skipped == 1


def test_failed_copy_is_reported_and_leaves_no_partial_file(stick, dest):
    make_clip(stick, "arlo/A5FF367JD23DE/20261212/good.mp4")
    make_clip(stick, "arlo/A5FF367JD23DE/20261212/bad.mp4")

    def flaky_copy(src, dst):
        if src.name == "bad.mp4":
            dst.write_bytes(b"half")  # Simulate a copy that dies part-way.
            raise OSError("network share went away")
        dst.write_bytes(src.read_bytes())

    result = import_clips(stick, dest, DEVICES, copy=flaky_copy)
    assert [p.target.name for p in result.copied] == ["good.mp4"]
    assert [(src.name, err) for src, err in result.failed] == [
        ("bad.mp4", "network share went away"),
    ]
    day = dest / "es1" / "2026-12-12"
    assert sorted(p.name for p in day.iterdir()) == ["good.mp4"]  # No .partial left.


def test_unreachable_source_is_a_clear_error(tmp_path, dest):
    with pytest.raises(ClipError, match="not reachable"):
        import_clips(tmp_path / "missing", dest, DEVICES)


def test_unusable_destination_is_a_clear_error(stick, tmp_path):
    blocker = tmp_path / "a-file"
    blocker.write_text("not a folder")
    with pytest.raises(ClipError, match="destination not usable"):
        import_clips(stick, blocker / "sub", DEVICES)


# --- listing collected clips ------------------------------------------------------


def test_collected_clips_newest_day_first_and_limited(stick, dest):
    make_clip(stick, "arlo/A5FF367JD23DE/20261210/old.mp4")
    make_clip(stick, "arlo/A5FF367JD23DE/20261212/new.mp4")
    make_clip(stick, "arlo/5JX1867CB0DE7/20261211/mid.mp4")
    import_clips(stick, dest, DEVICES)
    (dest / "stray.mp4").write_bytes(b"x")  # Not in camera/day layout: ignored.
    clips = collected_clips(dest)
    assert [(c.camera, c.day, c.name) for c in clips] == [
        ("es1", "2026-12-12", "new.mp4"),
        ("p2", "2026-12-11", "mid.mp4"),
        ("es1", "2026-12-10", "old.mp4"),
    ]
    assert len(collected_clips(dest, limit=1)) == 1


def test_collected_clips_when_destination_missing(tmp_path):
    assert collected_clips(tmp_path / "nothing-here") == []


def test_collected_clips_with_identical_times_are_ordered_by_name(tmp_path):
    day = tmp_path / "p2" / "2026-12-12"
    day.mkdir(parents=True)
    for name in ("clip0.mp4", "clip2.mp4", "clip1.mp4"):
        (day / name).write_bytes(b"x")
        os.utime(day / name, (1_000_000, 1_000_000))
    assert [c.name for c in collected_clips(tmp_path)] == ["clip2.mp4", "clip1.mp4", "clip0.mp4"]


def test_real_stick_layout_numbered_folders_with_camera_id_in_file_name(stick, dest):
    """The SmartHub's own layout: Arlo/000000/, Arlo/000001/, ... with the
    camera's ID in each clip's file name. The six-digit folders must not be
    taken for dates, so the day comes from the file's time."""
    recorded = datetime(2026, 12, 10, 14, 30).timestamp()
    make_clip(stick, "Arlo/000000/AB63367JD3A59_0001.mp4", mtime=recorded)
    make_clip(stick, "Arlo/000000/5JX1867CB0DE7_0002.mp4", mtime=recorded)
    make_clip(stick, "Arlo/000001/AB63367RD00D9_0003.mp4", mtime=recorded)
    result = import_clips(stick, dest, DEVICES)
    assert sorted(c.target.relative_to(dest).as_posix() for c in result.copied) == [
        "es2 (D00D9)/2026-12-10/AB63367RD00D9_0003.mp4",
        "es2 (D3A59)/2026-12-10/AB63367JD3A59_0001.mp4",
        "p2/2026-12-10/5JX1867CB0DE7_0002.mp4",
    ]


def test_camera_id_in_lower_case_is_still_recognised(stick, dest):
    make_clip(stick, "Arlo/000002/ab63367jd3a59_0004.mp4")
    (plan,) = plan_import(stick, dest, DEVICES)
    assert plan.camera == "es2 (D3A59)"


# --- dates from the hub's own file names ---------------------------------------

REAL_NAME = "AB63367JD3A59_00000a1a_20261031_203141.mp4"


def test_real_file_name_gives_camera_and_recording_date(stick, dest):
    # The file's modified time is a different day: the name must win.
    make_clip(stick, f"Arlo/000000/{REAL_NAME}",
              mtime=datetime(2026, 12, 12, 9, 0).timestamp())
    (plan,) = plan_import(stick, dest, DEVICES)
    assert plan.camera == "es2 (D3A59)"
    assert plan.day == date(2026, 10, 31)
    assert plan.target == dest / "es2 (D3A59)" / "2026-10-31" / REAL_NAME


def test_file_name_date_beats_a_date_folder(stick, dest):
    make_clip(stick, f"20261212/{REAL_NAME}")
    (plan,) = plan_import(stick, dest, DEVICES)
    assert plan.day == date(2026, 10, 31)


@pytest.mark.parametrize("name", [
    "AB63367JD3A59_00000a1a_20261399_203141.mp4",   # not a real date
    "AB63367JD3A59_00000a1a_20261031.mp4",          # date without a time
    "AB63367JD3A59_120261031_203141.mp4",           # digits run into the counter
])
def test_file_names_without_a_usable_date_fall_back_to_file_time(stick, dest, name):
    make_clip(stick, f"Arlo/000000/{name}", mtime=datetime(2026, 12, 1, 12, 0).timestamp())
    (plan,) = plan_import(stick, dest, DEVICES)
    assert plan.day == date(2026, 12, 1)
