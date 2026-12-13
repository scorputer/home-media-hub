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


def run_now(target):
    """Run a background import straight away, so tests don't need to wait."""
    target()


def client_for(config, **options):
    options.setdefault("run_import", run_now)
    app = create_app(config, now=lambda: NOW, **options)
    app.testing = True
    return app.test_client()


def start_import(client, folder):
    """Press "Import" in the dialog for ``folder``; return the JSON reply."""
    return client.post("/clips/import/start", json={"folder": str(folder)})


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


def test_clips_page_without_repo_offers_to_choose_one(config, tmp_path):
    config_file = tmp_path / "config.toml"
    config_file.write_text('[arlo]\nusername = "u@example.com"\n', encoding="utf-8")
    page = client_for(config, config_path=config_file).get("/clips").get_data(as_text=True)
    assert "Choose repo folder" in page
    assert 'data-open="repo-dialog"' in page


def test_clips_page_without_repo_or_config_file_explains(config):
    page = client_for(config).get("/clips").get_data(as_text=True)
    assert "Add <code>repo</code>" in page
    assert "Choose repo folder" not in page


def test_clips_page_shows_repo_with_change_button_and_no_stick_row(config, tmp_path):
    cfg = with_clips(config, tmp_path / "offline", tmp_path / "repo")
    page = client_for(cfg, config_path=tmp_path / "config.toml").get("/clips").get_data(
        as_text=True)
    assert "Stick" not in page  # The stick folder is no longer listed.
    assert ">Repo<" in page and "0 clip(s)" in page
    assert ">Change</button>" in page
    assert 'data-open="import-dialog"' in page
    assert "The repo is empty" in page
    # The import dialog suggests the configured stick folder.
    assert f'value="{tmp_path / "offline"}"' in page


def test_change_button_hidden_without_a_config_file(config, tmp_path):
    page = client_for(with_clips(config, None, tmp_path / "repo")).get("/clips").get_data(
        as_text=True)
    assert ">Change</button>" not in page


def test_clips_page_loads_its_script_from_this_server(config, tmp_path):
    client = client_for(with_clips(config, None, tmp_path / "repo"))
    page = client.get("/clips").get_data(as_text=True)
    assert '<script src="/static/clips.js" defer></script>' in page
    script = client.get("/static/clips.js")
    assert script.status_code == 200
    assert "showModal" in script.get_data(as_text=True)
    script.close()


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
    assert start_import(client, stick).status_code == 202
    return client


def test_scan_counts_videos_without_copying(config, stick_and_repo):
    stick, repo = stick_and_repo
    client = client_for(with_clips(config, None, repo))
    reply = client.post("/clips/import/scan", json={"folder": f'"{stick}"'})  # pasted quotes
    assert reply.status_code == 200
    assert reply.get_json() == {"folder": str(stick), "found": 3, "new": 3, "already": 0}
    assert not repo.exists()  # Nothing copied.


def test_import_copies_flat_reports_progress_and_then_skips(config, stick_and_repo):
    stick, repo = stick_and_repo
    client = client_for(with_clips(config, None, repo))
    assert client.get("/clips/import/status").get_json() == {"state": "idle"}

    reply = start_import(client, stick)
    assert reply.status_code == 202
    status = client.get("/clips/import/status").get_json()
    assert status["state"] == "done"
    assert (status["total"], status["done"], status["copied"]) == (3, 3, 3)
    assert status["failed_count"] == 0 and status["error"] is None
    assert sorted(p.name for p in repo.iterdir()) == sorted([ES2_A, ES2_B, P2])

    page = client.get("/clips").get_data(as_text=True)
    assert "3 clip(s)" in page and "2026-10-31 20:31:41" in page

    rescan = client.post("/clips/import/scan", json={"folder": str(stick)}).get_json()
    assert (rescan["new"], rescan["already"]) == (0, 3)


def test_progress_is_visible_while_the_import_runs(config, stick_and_repo):
    """Hold the import half-way and check what the dialog would see."""
    stick, repo = stick_and_repo
    seen = []
    client = None

    def copy_and_peek(src, dst):
        import shutil
        shutil.copy2(src, dst)
        seen.append(client.get("/clips/import/status").get_json())

    client = client_for(with_clips(config, None, repo), copy_file=copy_and_peek)
    start_import(client, stick)
    assert [s["state"] for s in seen] == ["running"] * 3
    assert [s["done"] for s in seen] == [0, 1, 2]  # Updated after each clip.
    assert all(s["total"] == 3 for s in seen)
    assert seen[1]["current"].endswith(".mp4")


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
    assert "3 clip(s) found; showing the\n      newest 2" in page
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

    client = client_for(with_clips(config, None, repo), copy_file=broken_copy)
    start_import(client, stick)
    status = client.get("/clips/import/status").get_json()
    assert (status["copied"], status["failed_count"]) == (0, 3)
    assert {"name": P2, "error": "disk full"} in status["failed"]
    assert not list(repo.glob("*" + PARTIAL_SUFFIX))


def test_long_failure_lists_are_shortened(config, tmp_path, monkeypatch):
    import home_media_hub.web.import_job as import_job
    monkeypatch.setattr(import_job, "MAX_FAILURES_SHOWN", 2)
    stick = tmp_path / "Arlo"
    stick.mkdir()
    for number in range(5):
        (stick / f"clip{number}.mp4").write_bytes(b"x")

    def broken_copy(src, dst):
        raise OSError("bad")

    client = client_for(with_clips(config, None, tmp_path / "repo"), copy_file=broken_copy)
    start_import(client, stick)
    status = client.get("/clips/import/status").get_json()
    assert status["failed_count"] == 5 and len(status["failed"]) == 2


@pytest.mark.parametrize("folder, message", [
    ("", "Enter the folder"),
    ("C:/does/not/exist/anywhere", "not found or not reachable"),
])
def test_scan_and_start_explain_bad_folders(config, tmp_path, folder, message):
    client = client_for(with_clips(config, None, tmp_path / "repo"))
    for url in ("/clips/import/scan", "/clips/import/start"):
        reply = client.post(url, json={"folder": folder})
        assert reply.status_code == 400
        assert message in reply.get_json()["error"]
    assert client.get("/clips/import/status").get_json() == {"state": "idle"}


def test_importing_the_repo_into_itself_is_refused(config, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    client = client_for(with_clips(config, None, repo))
    reply = client.post("/clips/import/scan", json={"folder": str(repo)})
    assert "outside the clip repo" in reply.get_json()["error"]


def test_import_without_repo_is_refused(config, tmp_path):
    client = client_for(config)
    for url in ("/clips/import/scan", "/clips/import/start"):
        reply = client.post(url, json={"folder": str(tmp_path)})
        assert reply.status_code == 400
        assert "Choose a repo folder first" in reply.get_json()["error"]


def test_folder_that_vanishes_after_scan_is_reported(config, stick_and_repo, monkeypatch):
    import home_media_hub.web.import_job as import_job
    from home_media_hub.clips import ClipError

    def fail(*args, **kwargs):
        raise ClipError("USB stick was unplugged")

    monkeypatch.setattr(import_job, "import_clips", fail)
    stick, repo = stick_and_repo
    client = client_for(with_clips(config, None, repo))
    start_import(client, stick)
    status = client.get("/clips/import/status").get_json()
    assert status["state"] == "done"
    assert status["error"] == "USB stick was unplugged"


def test_cross_site_post_is_refused(config, stick_and_repo):
    stick, repo = stick_and_repo
    client = client_for(with_clips(config, None, repo))
    response = client.post("/clips/import/start", json={"folder": str(stick)},
                           headers={"Origin": "https://evil.example"})
    assert response.status_code == 403
    assert not repo.exists()  # Nothing was imported.


def test_same_site_post_is_allowed(config, stick_and_repo):
    stick, repo = stick_and_repo
    client = client_for(with_clips(config, None, repo))
    response = client.post("/clips/import/start", json={"folder": str(stick)},
                           headers={"Origin": "http://localhost"})
    assert response.status_code == 202


def test_only_one_import_at_a_time(config, stick_and_repo):
    stick, repo = stick_and_repo
    started = []
    # A runner that never runs the work, so the first import stays "running".
    client = client_for(with_clips(config, None, repo), run_import=started.append)
    assert start_import(client, stick).status_code == 202
    second = start_import(client, stick)
    assert second.status_code == 409
    assert second.get_json() == {"error": "An import is already running."}
    assert len(started) == 1


def test_job_refuses_a_second_start_even_if_asked_directly(stick_and_repo):
    from home_media_hub.clips import scan_folder
    from home_media_hub.web.import_job import ImportJob
    stick, repo = stick_and_repo
    job = ImportJob(copy=None, runner=lambda target: None)
    scan = scan_folder(stick, repo)
    assert job.start(scan, repo) is True
    assert job.start(scan, repo) is False


# --- changing the repo folder ------------------------------------------------------


@pytest.fixture
def config_file(tmp_path):
    """A real config file with a comment, so we can check it is kept."""
    path = tmp_path / "config.toml"
    path.write_text(
        '# my settings\n[arlo]\nusername = "u@example.com"\n\n'
        '[clips]\n# where clips go\nrepo = \'C:\\old\'\n',
        encoding="utf-8",
    )
    return path


def repo_client(config, config_file, repo=None, **options):
    cfg = with_clips(config, None, repo or config_file.parent / "old-repo")
    return client_for(cfg, config_path=config_file, **options)


def test_change_repo_saves_config_creates_folder_and_switches(config, config_file, tmp_path):
    client = repo_client(config, config_file)
    new_repo = tmp_path / "new clips"
    reply = client.post("/clips/repo", json={"folder": f"  {new_repo}  "})
    assert reply.status_code == 200
    assert reply.get_json() == {"repo": str(new_repo)}
    assert new_repo.is_dir()

    text = config_file.read_text(encoding="utf-8")
    assert f"repo = '{new_repo}'" in text
    assert "# my settings" in text and "# where clips go" in text  # Comments kept.

    page = client.get("/clips").get_data(as_text=True)
    assert str(new_repo) in page  # The page uses the new repo straight away.


@pytest.mark.parametrize("folder, message", [
    ("", "Enter the folder"),
    ("relative\\folder", "full path"),
])
def test_change_repo_rejects_bad_folders(config, config_file, folder, message):
    before = config_file.read_text(encoding="utf-8")
    reply = repo_client(config, config_file).post("/clips/repo", json={"folder": folder})
    assert reply.status_code == 400
    assert message in reply.get_json()["error"]
    assert config_file.read_text(encoding="utf-8") == before


def test_change_repo_refuses_a_file(config, config_file, tmp_path):
    a_file = tmp_path / "a-file.txt"
    a_file.write_text("x")
    reply = repo_client(config, config_file).post("/clips/repo", json={"folder": str(a_file)})
    assert reply.status_code == 400


def test_change_repo_refuses_a_folder_that_cannot_be_created(config, config_file, tmp_path):
    a_file = tmp_path / "a-file.txt"
    a_file.write_text("x")
    reply = repo_client(config, config_file).post(
        "/clips/repo", json={"folder": str(a_file / "inside")})
    assert reply.status_code == 400
    assert "Can't use" in reply.get_json()["error"]


def test_change_repo_must_not_overlap_the_stick(config, config_file, tmp_path):
    stick = tmp_path / "Arlo"
    cfg = with_clips(config, stick, tmp_path / "repo")
    client = client_for(cfg, config_path=config_file)
    reply = client.post("/clips/repo", json={"folder": str(stick / "copies")})
    assert reply.status_code == 400
    assert "outside the stick folder" in reply.get_json()["error"]


def test_change_repo_needs_a_config_file(config, tmp_path):
    client = client_for(with_clips(config, None, tmp_path / "repo"))
    reply = client.post("/clips/repo", json={"folder": str(tmp_path / "new")})
    assert reply.status_code == 400
    assert "no config file" in reply.get_json()["error"]


def test_change_repo_waits_for_a_running_import(config, config_file, stick_and_repo):
    stick, repo = stick_and_repo
    client = repo_client(config, config_file, repo=repo, run_import=lambda target: None)
    start_import(client, stick)
    reply = client.post("/clips/repo", json={"folder": str(repo.parent / "other")})
    assert reply.status_code == 409


def test_change_repo_from_another_site_is_refused(config, config_file, tmp_path):
    before = config_file.read_text(encoding="utf-8")
    reply = repo_client(config, config_file).post(
        "/clips/repo", json={"folder": str(tmp_path / "evil")},
        headers={"Origin": "https://evil.example"})
    assert reply.status_code == 403
    assert config_file.read_text(encoding="utf-8") == before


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


def test_big_counts_have_thousands_separators(config, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    for number in range(1001):
        (repo / f"CAM1_{number:08x}_20261101_120000.mp4").write_bytes(b"")
    page = client_for(with_clips(config, None, repo)).get("/clips").get_data(as_text=True)
    assert "1,001 clip(s)</td>" in page
    assert "1,001 clip(s) found" in page


# --- Browse buttons --------------------------------------------------------------


def test_both_dialogs_have_a_browse_button(config, tmp_path):
    page = client_for(with_clips(config, None, tmp_path / "repo"),
                      config_path=tmp_path / "config.toml").get("/clips").get_data(as_text=True)
    assert 'data-browse="import-folder"' in page
    assert 'data-browse="repo-folder"' in page


def test_browse_returns_the_chosen_folder(config, tmp_path):
    asked = {}

    def fake_picker(initial, title):
        asked.update(initial=initial, title=title)
        return r"D:\Arlo clips"

    client = client_for(with_clips(config, None, tmp_path / "repo"), folder_picker=fake_picker)
    reply = client.post("/folders/browse", json={"initial": ' "C:\\old" ', "purpose": "repo"})
    assert reply.status_code == 200
    assert reply.get_json() == {"folder": r"D:\Arlo clips"}
    assert asked == {"initial": "C:\\old", "title": "Choose the folder to keep clips in"}


def test_browse_cancelled_returns_null(config, tmp_path):
    client = client_for(with_clips(config, None, tmp_path / "repo"),
                        folder_picker=lambda initial, title: None)
    reply = client.post("/folders/browse", json={"purpose": "import"})
    assert reply.get_json() == {"folder": None}


def test_browse_only_answers_this_pc(config, tmp_path):
    opened = []
    client = client_for(with_clips(config, None, tmp_path / "repo"),
                        folder_picker=lambda initial, title: opened.append(1))
    reply = client.post("/folders/browse", json={},
                        environ_base={"REMOTE_ADDR": "192.168.1.50"})
    assert reply.status_code == 403
    assert opened == []  # No window popped up on the PC.


def test_browse_without_a_desktop_explains(config, tmp_path):
    from home_media_hub.web.folder_picker import PickerUnavailable

    def no_desktop(initial, title):
        raise PickerUnavailable("No desktop to show a folder window on.")

    client = client_for(with_clips(config, None, tmp_path / "repo"), folder_picker=no_desktop)
    reply = client.post("/folders/browse", json={})
    assert reply.status_code == 501
    assert "No desktop" in reply.get_json()["error"]


def test_only_one_folder_window_at_a_time(config, tmp_path):
    replies = []
    client = None

    def picker_that_tries_again(initial, title):
        # While this window is "open", a second Browse click arrives.
        replies.append(client.post("/folders/browse", json={}))
        return "C:\\first"

    client = client_for(with_clips(config, None, tmp_path / "repo"),
                        folder_picker=picker_that_tries_again)
    first = client.post("/folders/browse", json={})
    assert first.get_json() == {"folder": "C:\\first"}
    assert replies[0].status_code == 409
    assert "already open" in replies[0].get_json()["error"]


def test_browse_from_another_site_is_refused(config, tmp_path):
    client = client_for(with_clips(config, None, tmp_path / "repo"),
                        folder_picker=lambda initial, title: "C:\\x")
    reply = client.post("/folders/browse", json={},
                        headers={"Origin": "https://evil.example"})
    assert reply.status_code == 403
