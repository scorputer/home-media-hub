"""Tests for copying clips from the USB stick into the flat repo, and searching them."""

import os
from datetime import datetime

import pytest

from home_media_hub.clips import (
    PARTIAL_SUFFIX,
    UNKNOWN_CAMERA,
    UNKNOWN_KEY,
    ClipError,
    camera_choices,
    find_clips,
    clean_folder_text,
    import_clips,
    index_clips,
    parse_clip_name,
    scan_folder,
    search_clips,
)

DEVICES = {
    "A5FF367JD23DE": "es1",
    "AB63367JD3A59": "es2",
    "AB63367RD00D9": "es2",  # Same name as the camera above.
    "5JX1867CB0DE7": "p2",
}

# Real-looking hub file names: <camera ID>_<counter>_<YYYYMMDD>_<HHMMSS>.mp4
ES2_A = "AB63367JD3A59_00000a1a_20261031_203141.mp4"
ES2_B = "AB63367RD00D9_00000a1b_20261101_080000.mp4"
P2 = "5JX1867CB0DE7_00000a1c_20261101_120500.mp4"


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
    """A fake ``Arlo`` folder from the USB stick, with numbered folders."""
    root = tmp_path / "Arlo"
    make_clip(root, f"000000/{ES2_A}")
    make_clip(root, f"000000/{ES2_B}")
    make_clip(root, f"000001/{P2}")
    return root


@pytest.fixture
def repo(tmp_path):
    return tmp_path / "repo"


# --- file names ----------------------------------------------------------------


def test_parse_real_hub_file_name():
    parsed = parse_clip_name(ES2_A)
    assert parsed.serial == "AB63367JD3A59"
    assert parsed.recorded_at == datetime(2026, 10, 31, 20, 31, 41)


def test_parse_lower_case_camera_id_is_upper_cased():
    assert parse_clip_name(ES2_A.lower()).serial == "AB63367JD3A59"


@pytest.mark.parametrize("name", [
    "clip.mp4",                                       # not the hub's naming
    "AB63367JD3A59_00000a1a_20261399_203141.mp4",     # month 13
    "AB63367JD3A59_00000a1a_20261031_256141.mp4",     # hour 25
    "AB63367JD3A59_00000a1a_20261031.mp4",            # no time
    "AB63367JD3A59_00000a1a_20261031_203141_x.mp4",   # extra part
])
def test_names_that_are_not_hub_clips_give_none(name):
    assert parse_clip_name(name) is None


# --- importing -----------------------------------------------------------------


def test_find_clips_searches_all_numbered_folders_and_only_videos(stick):
    make_clip(stick, "000001/notes.txt")
    make_clip(stick, "000002/UPPER.MP4")
    assert sorted(p.name for p in find_clips(stick)) == sorted([ES2_A, ES2_B, P2, "UPPER.MP4"])


def test_import_copies_everything_into_one_flat_folder(stick, repo):
    result = import_clips(stick, repo)
    assert sorted(p.name for p in result.copied) == sorted([ES2_A, ES2_B, P2])
    assert sorted(p.name for p in repo.iterdir()) == sorted([ES2_A, ES2_B, P2])
    assert all(p.is_file() for p in repo.iterdir())  # no sub-folders
    assert (result.skipped, result.failed) == (0, [])


def test_import_keeps_the_original_modified_time(tmp_path, repo):
    clip = make_clip(tmp_path / "Arlo", f"000000/{ES2_A}", mtime=1_700_000_000)
    import_clips(tmp_path / "Arlo", repo)
    assert (repo / ES2_A).stat().st_mtime == clip.stat().st_mtime


def test_stick_is_never_modified(stick, repo):
    before = snapshot(stick)
    import_clips(stick, repo)
    import_clips(stick, repo)
    assert snapshot(stick) == before


def test_running_again_skips_clips_already_in_the_repo(stick, repo):
    import_clips(stick, repo)
    make_clip(stick, "000002/AB63367JD3A59_00000a1d_20261102_090000.mp4")
    result = import_clips(stick, repo)
    assert len(result.copied) == 1 and result.skipped == 3


def test_different_clip_with_same_name_is_kept_alongside(tmp_path, repo):
    stick = tmp_path / "Arlo"
    make_clip(stick, "000000/clip.mp4", content=b"first")
    make_clip(stick, "000001/clip.mp4", content=b"second, longer")
    result = import_clips(stick, repo)
    assert sorted(p.name for p in result.copied) == ["clip-1.mp4", "clip.mp4"]
    # A second run recognises both, including the numbered one.
    assert import_clips(stick, repo).skipped == 2


def test_failed_copy_is_reported_and_leaves_no_partial_file(stick, repo):
    def broken_copy(src, dst):
        open(dst, "wb").write(b"half")  # a copy that dies part-way
        raise OSError("network dropped")

    result = import_clips(stick, repo, copy=broken_copy)
    assert len(result.failed) == 3
    assert "network dropped" in result.failed[0][1]
    assert list(repo.iterdir()) == []  # no clips and no .partial files


def test_one_failure_does_not_stop_the_others(stick, repo):
    import shutil

    def copy_except_p2(src, dst):
        if src.name == P2:
            raise OSError("bad sector")
        shutil.copy2(src, dst)

    result = import_clips(stick, repo, copy=copy_except_p2)
    assert len(result.copied) == 2 and len(result.failed) == 1
    assert not list(repo.glob("*" + PARTIAL_SUFFIX))


def test_unreachable_stick_is_a_clear_error(tmp_path, repo):
    with pytest.raises(ClipError, match="not found or not reachable"):
        import_clips(tmp_path / "offline", repo)


def test_unusable_repo_is_a_clear_error(stick, tmp_path):
    blocker = tmp_path / "a-file"
    blocker.write_text("not a folder")
    with pytest.raises(ClipError, match="not usable"):
        import_clips(stick, blocker / "repo")


# --- indexing and searching ---------------------------------------------------


@pytest.fixture
def index(stick, repo):
    import_clips(stick, repo)
    return index_clips(repo, DEVICES)


def test_index_reads_camera_and_time_from_names_newest_first(index):
    assert [(c.camera, c.recorded_at) for c in index] == [
        ("p2", datetime(2026, 11, 1, 12, 5)),
        ("es2 (D00D9)", datetime(2026, 11, 1, 8, 0)),
        ("es2 (D3A59)", datetime(2026, 10, 31, 20, 31, 41)),
    ]
    assert all(c.time_from_name for c in index)
    assert index[0].size_bytes == len(b"video-bytes")


def test_index_of_missing_repo_is_empty(tmp_path):
    assert index_clips(tmp_path / "nothing-yet", DEVICES) == []


def test_index_ignores_sub_folders_partial_files_and_other_files(repo):
    make_clip(repo, f"old-layout/2026-10-31/{ES2_A}")
    make_clip(repo, ES2_A + PARTIAL_SUFFIX)
    make_clip(repo, "readme.txt")
    assert index_clips(repo, DEVICES) == []


def test_unknown_serial_is_shown_as_the_serial(repo):
    make_clip(repo, "ZZ99999NEWCAM_00000001_20261101_100000.mp4")
    (clip,) = index_clips(repo, DEVICES)
    assert (clip.camera_key, clip.camera) == ("ZZ99999NEWCAM", "ZZ99999NEWCAM")


def test_clip_without_hub_name_uses_file_time_and_unknown_camera(repo):
    make_clip(repo, "renamed.mp4", mtime=datetime(2026, 12, 1, 9, 30).timestamp())
    (clip,) = index_clips(repo, DEVICES)
    assert (clip.camera_key, clip.camera) == (UNKNOWN_KEY, UNKNOWN_CAMERA)
    assert clip.recorded_at == datetime(2026, 12, 1, 9, 30)
    assert clip.time_from_name is False


def test_equal_times_are_ordered_by_name(repo):
    make_clip(repo, "AAAA1_00000001_20261101_100000.mp4")
    make_clip(repo, "BBBB1_00000001_20261101_100000.mp4")
    assert [c.name[:4] for c in index_clips(repo, {})] == ["BBBB", "AAAA"]


def test_camera_choices_lists_cameras_with_clips_by_name(index):
    assert camera_choices(index) == [
        ("AB63367RD00D9", "es2 (D00D9)"),
        ("AB63367JD3A59", "es2 (D3A59)"),
        ("5JX1867CB0DE7", "p2"),
    ]


def test_search_all_returns_everything(index):
    assert search_clips(index) == index


def test_search_by_camera(index):
    found = search_clips(index, camera_key="AB63367JD3A59")
    assert [c.name for c in found] == [ES2_A]


def test_search_by_time_range_start_inclusive_end_exclusive(index):
    found = search_clips(index, start=datetime(2026, 11, 1, 8, 0),
                         end=datetime(2026, 11, 1, 12, 5))
    assert [c.name for c in found] == [ES2_B]


def test_search_by_camera_and_time_together(index):
    assert search_clips(index, camera_key="5JX1867CB0DE7",
                        end=datetime(2026, 11, 1)) == []
    assert len(search_clips(index, camera_key="5JX1867CB0DE7",
                            start=datetime(2026, 11, 1))) == 1


# --- scanning and progress -----------------------------------------------------


@pytest.mark.parametrize("typed, expected", [
    (r"C:\test1", r"C:\test1"),
    (r'  "C:\test 1"  ', r"C:\test 1"),   # Windows "Copy as path" adds quotes
    ("   ", ""),
])
def test_clean_folder_text(typed, expected):
    assert clean_folder_text(typed) == expected


def test_scan_counts_new_and_already_imported_without_copying(stick, repo):
    first = scan_folder(stick, repo)
    assert (first.found, len(first.new), first.already) == (3, 3, 0)
    assert not repo.exists()
    import_clips(stick, repo)
    make_clip(stick, "000009/5JX1867CB0DE7_00000099_20261201_101010.mp4")
    second = scan_folder(stick, repo)
    assert (second.found, len(second.new), second.already) == (4, 1, 3)


def test_scan_accepts_quoted_paths_and_any_folder_layout(tmp_path, repo):
    moved = tmp_path / "Moved clips" / "deep" / "er"
    make_clip(moved, P2)
    assert scan_folder(f'"{tmp_path / "Moved clips"}"', repo).found == 1


@pytest.mark.parametrize("make_folder, message", [
    (lambda tmp: "", "Enter the folder"),
    (lambda tmp: tmp / "missing", "not found or not reachable"),
    (lambda tmp: tmp / "repo", "outside the clip repo"),
    (lambda tmp: tmp, "outside the clip repo"),            # contains the repo
])
def test_scan_refuses_unusable_folders(tmp_path, repo, make_folder, message):
    repo.mkdir()
    with pytest.raises(ClipError, match=message):
        scan_folder(make_folder(tmp_path), repo)


def test_progress_is_reported_after_every_new_clip(stick, repo):
    calls = []
    import_clips(stick, repo, progress=lambda done, total, clip: calls.append((done, total)))
    assert calls == [(1, 3), (2, 3), (3, 3)]
    calls.clear()
    import_clips(stick, repo, progress=lambda done, total, clip: calls.append((done, total)))
    assert calls == []  # Nothing new: no progress to report.


def test_progress_still_reported_when_a_clip_appears_meanwhile(stick, repo):
    """A clip copied by someone else between scan and copy counts as skipped."""
    import shutil
    scan = scan_folder(stick, repo)
    repo.mkdir()
    shutil.copy2(scan.new[0], repo / scan.new[0].name)
    calls = []
    result = import_clips(stick, repo, scan=scan,
                          progress=lambda done, total, clip: calls.append(done))
    assert calls == [1, 2, 3]
    assert (len(result.copied), result.skipped) == (2, 1)
