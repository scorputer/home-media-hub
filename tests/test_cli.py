"""Tests for the ``hmh`` command line, using a fake Arlo source."""

import io
import json
from datetime import datetime, timedelta, timezone

import pytest

from conftest import make_status
from home_media_hub import __version__
from home_media_hub.arlo_adapter import ArloConnectionError
from home_media_hub.cli import EXIT_CRITICAL, EXIT_ERROR, EXIT_OK, EXIT_WARNING, main
from home_media_hub.history import HistoryStore


class FakeSource:
    """Stands in for ArloStatusSource; returns canned readings."""

    def __init__(self, statuses=(), raw=None, error=None):
        self.statuses = list(statuses)
        self.raw = raw or {}
        self.error = error
        self.closed = False

    # ``main`` calls ``source_factory(config)``; making the instance callable
    # lets one object play both the factory and the source.
    def __call__(self, config):
        return self

    def __enter__(self):
        if self.error:
            raise self.error
        return self

    def __exit__(self, *exc_info):
        self.closed = True
        return False

    def fetch(self):
        return self.statuses

    def raw_attributes(self):
        return self.raw


@pytest.fixture
def config_file(tmp_path, monkeypatch):
    """Write a minimal config file pointing at a temporary data folder."""
    data_dir = tmp_path / "data"
    path = tmp_path / "config.toml"
    # TOML strings need forward slashes (or escaped backslashes) on Windows.
    path.write_text(
        f'[arlo]\nusername = "u@example.com"\n\n[storage]\ndata_dir = "{data_dir.as_posix()}"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("HMH_ARLO_PASSWORD", "secret")
    return path, data_dir


def run(argv, source=None):
    """Run the CLI, returning (exit_code, stdout_text, stderr_text)."""
    out, err = io.StringIO(), io.StringIO()
    code = main(argv, source_factory=source or FakeSource(), out=out, err=err)
    return code, out.getvalue(), err.getvalue()


@pytest.mark.parametrize("statuses, expected_code", [
    ([make_status()], EXIT_OK),
    ([make_status(battery_percent=25)], EXIT_WARNING),
    ([make_status(online=False)], EXIT_CRITICAL),
])
def test_check_exit_codes(config_file, statuses, expected_code):
    path, _ = config_file
    code, out, _ = run(["--config", str(path), "check"], FakeSource(statuses))
    assert code == expected_code
    assert out.startswith("Arlo health check:")


def test_check_records_history_and_closes_source(config_file):
    path, data_dir = config_file
    source = FakeSource([make_status()])
    run(["--config", str(path), "check"], source)
    assert source.closed
    with HistoryStore(data_dir / "history.sqlite3") as store:
        assert len(store.readings()) == 1


def test_check_no_record_skips_history(config_file):
    path, data_dir = config_file
    run(["--config", str(path), "check", "--no-record"], FakeSource([make_status()]))
    assert not (data_dir / "history.sqlite3").exists()


def test_history_command_lists_readings(config_file):
    path, _ = config_file
    run(["--config", str(path), "check"], FakeSource([make_status(battery_percent=42)]))
    code, out, _ = run(["--config", str(path), "history", "--device", "front door"])
    assert code == EXIT_OK
    assert "Front Door" in out and "42%" in out


def test_history_rejects_non_positive_days(config_file):
    path, _ = config_file
    code, _, err = run(["--config", str(path), "history", "--days", "0"])
    assert code == EXIT_ERROR
    assert "--days" in err


def test_dump_status_prints_json(config_file):
    path, _ = config_file
    raw = {"camera:Driveway": {"batteryLevel": 64}}
    code, out, _ = run(["--config", str(path), "dump-status"], FakeSource(raw=raw))
    assert code == EXIT_OK
    assert json.loads(out) == raw


def test_missing_config_is_a_friendly_error(tmp_path):
    code, out, err = run(["--config", str(tmp_path / "missing.toml"), "check"])
    assert code == EXIT_ERROR
    assert out == ""
    assert err.startswith("Error: Config file not found")


def test_arlo_errors_are_reported_without_traceback(config_file):
    path, _ = config_file
    source = FakeSource(error=ArloConnectionError("Arlo sign-in failed."))
    code, _, err = run(["--config", str(path), "check"], source)
    assert code == EXIT_ERROR
    assert err.strip() == "Error: Arlo sign-in failed."


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_a_command_is_required(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main([])
    assert exit_info.value.code == 2  # argparse's standard usage-error code.


def test_check_credentials_ok_never_contacts_arlo_or_prints_password(config_file):
    path, _ = config_file
    source = FakeSource(error=AssertionError("Arlo must not be contacted"))
    code, out, _ = run(["--config", str(path), "check-credentials"], source)
    assert code == EXIT_OK
    assert "Username: u@example.com" in out
    assert "Password: set (6 characters)" in out
    assert "No hidden or unusual characters found." in out
    assert "secret" not in out


def test_check_credentials_reports_hidden_characters(config_file, monkeypatch):
    path, _ = config_file
    monkeypatch.setenv("HMH_ARLO_PASSWORD", "secret​")
    code, out, _ = run(["--config", str(path), "check-credentials"])
    assert code == EXIT_ERROR
    assert "PROBLEM: Password contains an invisible character: U+200B" in out


def test_check_credentials_when_password_not_set(config_file, monkeypatch):
    path, _ = config_file
    monkeypatch.delenv("HMH_ARLO_PASSWORD")
    code, out, _ = run(["--config", str(path), "check-credentials"])
    assert code == EXIT_ERROR
    assert "Password: NOT SET" in out


def _seed_draining_history(data_dir, device_id="CAM1", levels=(40, 30, 20)):
    """Store readings 48, 24 and 0 hours before now, draining ~10% per day."""
    now = datetime.now(timezone.utc)
    with HistoryStore(data_dir / "history.sqlite3") as store:
        for hours_ago, level in zip((48, 24, 1), levels):
            store.record(
                [make_status(device_id=device_id, battery_percent=level)],
                taken_at=now - timedelta(hours=hours_ago),
            )


def test_check_shows_drain_and_warns_before_battery_runs_out(config_file):
    path, data_dir = config_file
    _seed_draining_history(data_dir)
    # Today's reading continues the trend: ~10%/day from 18% is under 2 days.
    source = FakeSource([make_status(device_id="CAM1", battery_percent=18)])
    code, out, _ = run(["--config", str(path), "check"], source)
    assert code == EXIT_WARNING
    assert "%/day" in out
    assert "[WARNING] Front Door: Battery expected to run out in about 2 days" in out


def test_check_with_no_history_says_learning(config_file):
    path, _ = config_file
    code, out, _ = run(["--config", str(path), "check"], FakeSource([make_status()]))
    assert code == EXIT_OK
    assert "learning" in out


def test_no_record_still_uses_existing_history_without_writing(config_file):
    path, data_dir = config_file
    _seed_draining_history(data_dir)
    source = FakeSource([make_status(device_id="CAM1", battery_percent=18)])
    run(["--config", str(path), "check", "--no-record"], source)
    with HistoryStore(data_dir / "history.sqlite3") as store:
        assert len(store.readings()) == 3  # Nothing new was saved.


def test_no_record_without_history_creates_no_database(config_file):
    path, data_dir = config_file
    code, out, _ = run(["--config", str(path), "check", "--no-record"],
                       FakeSource([make_status()]))
    assert code == EXIT_OK and "learning" in out
    assert not (data_dir / "history.sqlite3").exists()


def test_same_named_cameras_get_separate_estimates(config_file):
    path, data_dir = config_file
    _seed_draining_history(data_dir, device_id="AAA")
    source = FakeSource([
        make_status(device_id="AAA", name="es2", battery_percent=18),
        make_status(device_id="BBB", name="es2", battery_percent=90),
    ])
    _, out, _ = run(["--config", str(path), "check"], source)
    rows = [line for line in out.splitlines() if line.startswith("es2 ")]
    assert "%/day" in rows[0]
    assert "learning" in rows[1]


# --- import-clips and web ---------------------------------------------------

@pytest.fixture
def clips_config_file(config_file, tmp_path):
    """Add a [clips] section, with one clip on a pretend USB stick."""
    path, data_dir = config_file
    stick, repo = tmp_path / "Arlo", tmp_path / "repo"
    clip = stick / "000000" / "AB63367JD3A59_00000a1a_20261031_203141.mp4"
    clip.parent.mkdir(parents=True)
    clip.write_bytes(b"video")
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f'\n[clips]\nstick = "{stick.as_posix()}"\n'
                     f'repo = "{repo.as_posix()}"\n')
    return path, stick, repo


def test_import_clips_requires_clips_section(config_file):
    path, _ = config_file
    code, _, err = run(["--config", str(path), "import-clips"])
    assert code == EXIT_ERROR
    assert "[clips]" in err


def test_import_clips_copies_then_skips_on_second_run(clips_config_file):
    path, _, repo = clips_config_file
    code, out, _ = run(["--config", str(path), "import-clips"])
    assert code == EXIT_OK
    assert "Found 1 video(s)" in out and "1 new, 0 already in the repo." in out
    assert "Copied 1 new clip(s) to the repo, skipped 0 already there." in out
    assert [p.name for p in repo.iterdir()] == ["AB63367JD3A59_00000a1a_20261031_203141.mp4"]
    code, out, _ = run(["--config", str(path), "import-clips"])
    assert "Copied 0 new clip(s) to the repo, skipped 1 already there." in out


def test_import_clips_reports_failures_with_error_code(clips_config_file, monkeypatch):
    import home_media_hub.cli as cli_module
    from home_media_hub.clips import ImportResult
    path, stick, _ = clips_config_file
    monkeypatch.setattr(cli_module, "import_clips", lambda *args, **kwargs: ImportResult(
        copied=[], skipped=0, failed=[(stick / "bad.mp4", "disk full")]))
    code, out, _ = run(["--config", str(path), "import-clips"])
    assert code == EXIT_ERROR
    assert "FAILED:" in out and "disk full" in out


def test_import_clips_missing_stick_is_a_friendly_error(clips_config_file):
    path, stick, _ = clips_config_file
    import shutil
    shutil.rmtree(stick)
    code, _, err = run(["--config", str(path), "import-clips"])
    assert code == EXIT_ERROR
    assert "Traceback" not in err and err.strip()


def _run_web(path, extra=()):
    served = {}

    def fake_serve(app, host, port):
        served.update(app=app, host=host, port=port)

    out, err = io.StringIO(), io.StringIO()
    code = main(["--config", str(path), "web", *extra], source_factory=FakeSource(),
                out=out, err=err, serve=fake_serve)
    return code, out.getvalue(), served


def test_web_serves_on_configured_address_without_opening_browser(config_file, monkeypatch):
    import webbrowser
    opened = []
    monkeypatch.setattr(webbrowser, "open", opened.append)
    path, _ = config_file
    code, out, served = _run_web(path)
    assert code == EXIT_OK
    assert (served["host"], served["port"]) == ("127.0.0.1", 8080)
    assert served["app"].name  # a real Flask app was built
    assert "http://127.0.0.1:8080/" in out
    assert opened == []


def test_web_open_flag_opens_the_browser(config_file, monkeypatch):
    import webbrowser
    opened = []
    monkeypatch.setattr(webbrowser, "open", opened.append)
    path, _ = config_file
    _run_web(path, extra=["--open"])
    assert opened == ["http://127.0.0.1:8080/"]


def test_check_report_tells_same_named_cameras_apart_but_history_keeps_real_names(config_file):
    path, data_dir = config_file
    source = FakeSource([make_status(device_id="AB63367JD3A59", name="es2", battery_percent=10),
                         make_status(device_id="AB63367RD00D9", name="es2")])
    _, out, _ = run(["--config", str(path), "check"], source=source)
    assert "es2 (D3A59): Battery" in out and "es2 (D00D9)" in out
    with HistoryStore(data_dir / "history.sqlite3") as store:
        assert set(store.device_names().values()) == {"es2"}


def test_import_clips_from_another_folder(clips_config_file, tmp_path):
    path, _, repo = clips_config_file
    moved = tmp_path / "moved" / "anything"
    moved.mkdir(parents=True)
    (moved / "5JX1867CB0DE7_00000001_20260814_214120.mp4").write_bytes(b"v")
    code, out, _ = run(["--config", str(path), "import-clips", "--from", str(moved)])
    assert code == EXIT_OK
    assert f"in {moved}" in out
    assert [p.name for p in repo.iterdir()] == ["5JX1867CB0DE7_00000001_20260814_214120.mp4"]


def test_import_clips_needs_a_folder_when_no_stick_is_set(config_file, tmp_path):
    path, _ = config_file
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f'\n[clips]\nrepo = "{(tmp_path / "repo").as_posix()}"\n')
    code, _, err = run(["--config", str(path), "import-clips"])
    assert code == EXIT_ERROR
    assert "--from FOLDER" in err


def test_import_clips_prints_progress_for_big_imports(clips_config_file, monkeypatch):
    import home_media_hub.cli as cli_module
    path, stick, _ = clips_config_file
    for number in range(4):
        (stick / "000001" / f"clip{number}.mp4").parent.mkdir(exist_ok=True)
        (stick / "000001" / f"clip{number}.mp4").write_bytes(b"v")
    monkeypatch.setattr(cli_module, "PROGRESS_EVERY", 2)
    _, out, _ = run(["--config", str(path), "import-clips"])
    assert "copied 2 of 5..." in out and "copied 4 of 5..." in out
    assert "copied 5 of 5" not in out  # The final line says it instead.


def test_web_passes_the_config_file_so_repo_can_be_changed(config_file, monkeypatch):
    import webbrowser
    monkeypatch.setattr(webbrowser, "open", lambda url: None)
    path, _ = config_file
    _, _, served = _run_web(path)
    page = served["app"].test_client().get("/clips").get_data(as_text=True)
    assert "Choose repo folder" in page
