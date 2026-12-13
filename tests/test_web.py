"""Tests for the browser GUI, using Flask's built-in test client.

The test client sends requests straight to the app in memory: no server,
no browser and no network are involved.
"""

from datetime import datetime, timedelta, timezone

import pytest

from conftest import make_status
from home_media_hub.clips import PARTIAL_SUFFIX
from home_media_hub.config import ClipSettings
from home_media_hub.history import HistoryStore
from home_media_hub.models import DeviceKind
from home_media_hub.web import _human_size, create_app

NOW = datetime(2026, 12, 12, 18, 0, tzinfo=timezone.utc)


def client_for(config):
    app = create_app(config, now=lambda: NOW)
    app.testing = True
    return app.test_client()


def with_clips(config, stick, repo):
    """Return ``config`` with a [clips] section."""
    return type(config)(
        arlo=config.arlo, thresholds=config.thresholds, data_dir=config.data_dir,
        clips=ClipSettings(stick=stick, repo=repo),
    )


def seed(config, statuses_by_hours_ago):
    with HistoryStore(config.history_path) as store:
        for hours_ago, statuses in statuses_by_hours_ago:
            store.record(statuses, taken_at=NOW - timedelta(hours=hours_ago))


# --- dashboard -----------------------------------------------------------------


def test_dashboard_without_history_explains_what_to_do(config):
    page = client_for(config).get("/").get_data(as_text=True)
    assert "No readings yet" in page
    assert not config.history_path.exists()  # Opening the page creates nothing.


def test_dashboard_shows_latest_reading_per_device_and_issues(config):
    hub = make_status(device_id="HUB", name="Wamcams2", kind=DeviceKind.BASE_STATION,
                      has_battery=False, battery_percent=None, signal_bars=None)
    seed(config, [
        (48, [hub, make_status(device_id="P2", name="p2", battery_percent=40)]),
        (24, [hub, make_status(device_id="P2", name="p2", battery_percent=30)]),
        (1, [hub, make_status(device_id="P2", name="p2", battery_percent=12)]),
    ])
    response = client_for(config).get("/")
    page = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "Wamcams2" in page and "p2" in page
    assert "12%" in page and "40%" not in page  # Only the latest reading.
    assert "%/day" in page                     # Drain estimate from history.
    assert "Battery critically low (12%)" in page
    assert 'class="badge critical"' in page


def test_dashboard_escapes_device_names(config):
    seed(config, [(1, [make_status(name="<script>alert(1)</script>")])])
    page = client_for(config).get("/").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page


def test_security_headers_are_set(config):
    response = client_for(config).get("/")
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Content-Security-Policy"] == "default-src 'self'"


# --- clips page --------------------------------------------------------------------

ES2_A = "AB63367JD3A59_00000a1a_20261031_203141.mp4"
ES2_B = "AB63367RD00D9_00000a1b_20261101_080000.mp4"
P2 = "5JX1867CB0DE7_00000a1c_20261101_120500.mp4"


def test_clips_page_when_not_configured(config):
    page = client_for(config).get("/clips").get_data(as_text=True)
    assert "isn't set up yet" in page


def test_clips_page_reports_unreachable_stick(config, tmp_path):
    cfg = with_clips(config, tmp_path / "offline", tmp_path / "repo")
    page = client_for(cfg).get("/clips").get_data(as_text=True)
    assert "Not reachable" in page
    assert "disabled" in page  # Import button is disabled.
    assert "The repo is empty" in page


@pytest.fixture
def stick_and_repo(tmp_path):
    """A fake Arlo folder with numbered folders and real-looking names."""
    stick = tmp_path / "Arlo"
    for relative in (f"000000/{ES2_A}", f"000000/{ES2_B}", f"000001/{P2}"):
        clip = stick / relative
        clip.parent.mkdir(parents=True, exist_ok=True)
        clip.write_bytes(b"x" * 2048)
    return stick, tmp_path / "repo"


@pytest.fixture
def imported(config, stick_and_repo):
    """A client whose repo already holds the three clips, with camera names."""
    stick, repo = stick_and_repo
    cfg = with_clips(config, stick, repo)
    seed(cfg, [(1, [make_status(device_id="AB63367JD3A59", name="es2"),
                    make_status(device_id="AB63367RD00D9", name="es2"),
                    make_status(device_id="5JX1867CB0DE7", name="p2")])])
    client = client_for(cfg)
    client.post("/clips/import")
    return client


def test_import_button_copies_clips_flat_and_lists_them(config, stick_and_repo):
    stick, repo = stick_and_repo
    client = client_for(with_clips(config, stick, repo))

    before = client.get("/clips").get_data(as_text=True)
    assert "3 clip(s) on the stick" in before
    assert "The repo is empty" in before

    page = client.post("/clips/import", follow_redirects=True).get_data(as_text=True)
    assert "Copied 3 new clip(s) to the repo; 0 already there." in page
    assert sorted(p.name for p in repo.iterdir()) == sorted([ES2_A, ES2_B, P2])
    assert "3 clip(s) in the repo" in page
    assert "2026-10-31 20:31:41" in page and "2.0 KB" in page

    again = client.post("/clips/import", follow_redirects=True).get_data(as_text=True)
    assert "Copied 0 new clip(s) to the repo; 3 already there." in again


def test_camera_dropdown_lists_all_and_each_camera(imported):
    page = imported.get("/clips").get_data(as_text=True)
    assert '<option value="">All cameras</option>' in page
    for key, label in [("AB63367JD3A59", "es2 (D3A59)"), ("AB63367RD00D9", "es2 (D00D9)"),
                       ("5JX1867CB0DE7", "p2")]:
        assert f'<option value="{key}" >{label}</option>' in page


def test_search_by_camera_shows_only_that_camera_and_keeps_selection(imported):
    page = imported.get("/clips?camera=AB63367JD3A59").get_data(as_text=True)
    assert ES2_A in page and ES2_B not in page and P2 not in page
    assert '<option value="AB63367JD3A59" selected>' in page
    assert "1 clip(s) found" in page
    assert "Clear" in page


def test_search_by_time_range_and_to_is_inclusive_to_the_minute(imported):
    # "To 20:31" must include the clip recorded at 20:31:41.
    page = imported.get("/clips?start=2026-10-31T20:00&end=2026-10-31T20:31").get_data(
        as_text=True)
    assert ES2_A in page and ES2_B not in page and P2 not in page
    assert 'value="2026-10-31T20:00"' in page  # The form remembers the search.


def test_search_with_no_matches_says_so(imported):
    page = imported.get("/clips?start=2027-01-01T00:00").get_data(as_text=True)
    assert "No clips match this search." in page


@pytest.mark.parametrize("query, message", [
    ("start=yesterday", "From time not understood"),
    ("end=2026-13-01T00:00", "To time not understood"),
    ("start=2026-11-02T00:00&end=2026-11-01T00:00", "after the"),
])
def test_bad_search_explains_and_shows_all_clips(imported, query, message):
    page = imported.get(f"/clips?{query}").get_data(as_text=True)
    assert message in page
    assert "3 clip(s) found" in page


def test_search_results_are_limited_but_total_is_reported(imported, monkeypatch):
    import home_media_hub.web as web
    monkeypatch.setattr(web, "SEARCH_RESULT_LIMIT", 2)
    page = imported.get("/clips").get_data(as_text=True)
    assert "3 clip(s) found; showing the newest" in page
    assert ES2_A not in page  # The oldest clip is the one left out.


def test_clip_without_hub_name_is_marked_with_file_time(config, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "renamed.mp4").write_bytes(b"x")
    page = client_for(with_clips(config, tmp_path / "Arlo", repo)).get("/clips").get_data(
        as_text=True)
    assert "Unknown camera" in page
    assert "file's modified time is shown" in page


def test_search_text_is_escaped(imported):
    page = imported.get("/clips?camera=<script>x</script>").get_data(as_text=True)
    assert "<script>x" not in page


def test_import_reports_per_clip_failures(config, stick_and_repo):
    stick, repo = stick_and_repo

    def broken_copy(src, dst):
        raise OSError("disk full")

    app = create_app(with_clips(config, stick, repo), now=lambda: NOW, copy_file=broken_copy)
    page = app.test_client().post(
        "/clips/import", follow_redirects=True).get_data(as_text=True)
    assert f"Failed: {P2}: disk full" in page
    assert not list(repo.glob("*" + PARTIAL_SUFFIX))


def test_import_with_unreachable_stick_shows_error(config, tmp_path):
    cfg = with_clips(config, tmp_path / "offline", tmp_path / "repo")
    page = client_for(cfg).post("/clips/import", follow_redirects=True).get_data(as_text=True)
    assert "not reachable" in page


def test_import_when_not_configured_shows_error(config):
    page = client_for(config).post("/clips/import", follow_redirects=True).get_data(
        as_text=True)
    assert "Set &#39;stick&#39; and &#39;repo&#39;" in page


def test_cross_site_post_is_refused(config, stick_and_repo):
    stick, repo = stick_and_repo
    client = client_for(with_clips(config, stick, repo))
    response = client.post("/clips/import", headers={"Origin": "https://evil.example"})
    assert response.status_code == 403
    assert not repo.exists()  # Nothing was imported.


def test_same_site_post_is_allowed(config, stick_and_repo):
    stick, repo = stick_and_repo
    client = client_for(with_clips(config, stick, repo))
    response = client.post("/clips/import", headers={"Origin": "http://localhost"})
    assert response.status_code == 302


def test_only_one_import_at_a_time(config, stick_and_repo):
    stick, repo = stick_and_repo
    app = create_app(with_clips(config, stick, repo), now=lambda: NOW)
    client = app.test_client()
    # Hold the lock, as a running import would.
    with app.extensions["hmh_import_lock"]:
        page = client.post("/clips/import", follow_redirects=True).get_data(as_text=True)
    assert "An import is already running." in page


@pytest.mark.parametrize("size, text", [
    (512, "512 bytes"), (2048, "2.0 KB"), (5 * 1024 ** 2, "5.0 MB"), (3 * 1024 ** 4, "3072.0 GB"),
])
def test_human_size(size, text):
    assert _human_size(size) == text


def test_dashboard_tells_same_named_cameras_apart(config):
    with HistoryStore(config.history_path) as store:
        store.record([make_status(device_id="AB63367JD3A59", name="es2"),
                      make_status(device_id="AB63367RD00D9", name="es2")], taken_at=NOW)
    page = client_for(config).get("/").get_data(as_text=True)
    assert "es2 (D3A59)" in page and "es2 (D00D9)" in page


# --- playback --------------------------------------------------------------------


def test_play_link_shows_player_and_highlights_the_row(imported):
    page = imported.get(f"/clips?play={ES2_B}").get_data(as_text=True)
    assert f'<video src="/clips/video/{ES2_B}"' in page
    assert "es2 (D00D9)</strong> 2026-11-01 08:00:00" in page
    assert '<tr class=playing>' in page


def test_each_result_has_a_play_link_that_keeps_the_search(imported):
    page = imported.get("/clips?camera=AB63367JD3A59").get_data(as_text=True)
    assert f"/clips?camera=AB63367JD3A59&amp;play={ES2_A}#player" in page


def test_older_and_newer_step_through_the_results_like_a_timeline(imported):
    # Newest first: P2 (Nov 1 12:05), ES2_B (Nov 1 08:00), ES2_A (Oct 31).
    middle = imported.get(f"/clips?play={ES2_B}").get_data(as_text=True)
    older = middle.index(f'href="/clips?play={ES2_A}#player">&larr; Older')
    newer = middle.index(f'href="/clips?play={P2}#player">Newer &rarr;')
    assert older < newer  # Older on the left, Newer on the right.

    newest = imported.get(f"/clips?play={P2}").get_data(as_text=True)
    assert 'class="button disabled"\n           href="#player">Newer &rarr;' in newest
    oldest = imported.get(f"/clips?play={ES2_A}").get_data(as_text=True)
    assert 'class="button disabled"\n           href="#player">&larr; Older' in oldest


def test_playing_a_clip_outside_the_results_is_refused_politely(imported):
    page = imported.get(f"/clips?camera=5JX1867CB0DE7&play={ES2_A}").get_data(as_text=True)
    assert "isn&#39;t in these search results" in page
    assert "<video" not in page
    assert "Showing all clips instead" not in page


def test_video_is_served_with_seeking_support(imported, stick_and_repo):
    _, repo = stick_and_repo
    whole = imported.get(f"/clips/video/{ES2_A}")
    assert whole.status_code == 200
    assert whole.mimetype == "video/mp4"
    assert whole.data == (repo / ES2_A).read_bytes()
    whole.close()

    part = imported.get(f"/clips/video/{ES2_A}", headers={"Range": "bytes=10-19"})
    assert part.status_code == 206
    assert part.headers["Content-Range"] == "bytes 10-19/2048"
    assert len(part.data) == 10
    part.close()


@pytest.mark.parametrize("name", [
    "..%2F..%2Fconfig.toml",          # trying to climb out of the repo
    "..%5Csecret.mp4",                # the same with a Windows backslash
    "missing.mp4",                    # not in the repo
    "notes.txt",                      # not a video
])
def test_only_videos_inside_the_repo_are_served(imported, stick_and_repo, name):
    _, repo = stick_and_repo
    (repo / "notes.txt").write_text("private")
    assert imported.get(f"/clips/video/{name}").status_code == 404


def test_video_route_when_clips_not_configured(config):
    assert client_for(config).get(f"/clips/video/{ES2_A}").status_code == 404
