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


def with_clips(config, source, destination):
    """Return ``config`` with a [clips] section."""
    return type(config)(
        arlo=config.arlo, thresholds=config.thresholds, data_dir=config.data_dir,
        clips=ClipSettings(source=source, destination=destination),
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


def test_clips_page_when_not_configured(config):
    page = client_for(config).get("/clips").get_data(as_text=True)
    assert "isn't set up yet" in page


def test_clips_page_reports_unreachable_source(config, tmp_path):
    cfg = with_clips(config, tmp_path / "offline", tmp_path / "dest")
    page = client_for(cfg).get("/clips").get_data(as_text=True)
    assert "Not reachable" in page
    assert "disabled" in page  # Import button is disabled.


@pytest.fixture
def stick_and_dest(tmp_path):
    stick = tmp_path / "stick"
    clip = stick / "arlo" / "P2SERIAL" / "20261212" / "clip.mp4"
    clip.parent.mkdir(parents=True)
    clip.write_bytes(b"x" * 2048)
    return stick, tmp_path / "dest"


def test_import_button_copies_clips_and_lists_them(config, stick_and_dest):
    stick, dest = stick_and_dest
    cfg = with_clips(config, stick, dest)
    seed(cfg, [(1, [make_status(device_id="P2SERIAL", name="p2")])])
    client = client_for(cfg)

    before = client.get("/clips").get_data(as_text=True)
    assert "1 clip(s) on the stick" in before
    assert "No clips collected yet" in before

    page = client.post("/clips/import", follow_redirects=True).get_data(as_text=True)
    assert "Copied 1 new clip(s); 0 already collected." in page
    assert (dest / "p2" / "2026-12-12" / "clip.mp4").exists()
    assert "2026-12-12" in page and "2.0 KB" in page

    again = client.post("/clips/import", follow_redirects=True).get_data(as_text=True)
    assert "Copied 0 new clip(s); 1 already collected." in again


def test_import_reports_per_clip_failures(config, stick_and_dest):
    stick, dest = stick_and_dest

    def broken_copy(src, dst):
        raise OSError("disk full")

    app = create_app(with_clips(config, stick, dest), now=lambda: NOW, copy_file=broken_copy)
    page = app.test_client().post(
        "/clips/import", follow_redirects=True).get_data(as_text=True)
    assert "Failed: clip.mp4: disk full" in page
    assert not list(dest.rglob("*" + PARTIAL_SUFFIX))


def test_import_with_unreachable_source_shows_error(config, tmp_path):
    cfg = with_clips(config, tmp_path / "offline", tmp_path / "dest")
    page = client_for(cfg).post("/clips/import", follow_redirects=True).get_data(as_text=True)
    assert "not reachable" in page


def test_import_when_not_configured_shows_error(config):
    page = client_for(config).post("/clips/import", follow_redirects=True).get_data(
        as_text=True)
    assert "Set &#39;source&#39; and &#39;destination&#39;" in page


def test_cross_site_post_is_refused(config, stick_and_dest):
    stick, dest = stick_and_dest
    client = client_for(with_clips(config, stick, dest))
    response = client.post("/clips/import", headers={"Origin": "https://evil.example"})
    assert response.status_code == 403
    assert not dest.exists()  # Nothing was imported.


def test_same_site_post_is_allowed(config, stick_and_dest):
    stick, dest = stick_and_dest
    client = client_for(with_clips(config, stick, dest))
    response = client.post("/clips/import", headers={"Origin": "http://localhost"})
    assert response.status_code == 302


def test_only_one_import_at_a_time(config, stick_and_dest):
    stick, dest = stick_and_dest
    app = create_app(with_clips(config, stick, dest), now=lambda: NOW)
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
