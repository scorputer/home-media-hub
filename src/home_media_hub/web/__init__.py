"""The browser GUI, started with ``hmh web``.

What it shows
-------------
* **Dashboard** (``/``): every device's latest reading from the history
  database (battery, signal, drain, days left) and any health issues.
  It reads *stored* readings only and never signs in to Arlo itself, so
  opening the page can't trigger two-factor prompts or failed sign-ins.
  Readings come from scheduled ``hmh check`` runs.
* **Clips** (``/clips``): the repo folder (with a "Change" button), an
  "Import new clips" button that opens a dialog (scan a folder, then
  import with a progress bar), and a search of the repo by camera (one or
  all) and by a date/time range. Search uses a normal GET form, so a search is just a
  URL you can bookmark, e.g. ``/clips?camera=AB63367JD3A59&start=...``.
  Each result has a Play link; the player appears above the results,
  with Newer/Older buttons to step through what the search found.
* **Clip video** (``/clips/video/<file name>``): the clip itself, for the
  browser's built-in video player.

Beginner notes
--------------
* Flask maps a URL to a Python function with ``@app.get("/path")``. The
  function returns the page, usually by filling in an HTML *template*
  from the ``templates`` folder with ``render_template``.
* Templates use Jinja2: ``{{ value }}`` inserts a value (HTML-escaped
  automatically, so camera names can't inject markup) and
  ``{% for ... %}`` repeats a block.
* ``create_app`` is an "app factory": tests call it with a test config and
  use Flask's built-in test client instead of a real browser.

Security
--------
By default the GUI listens on 127.0.0.1, which means "this PC only".
Buttons that change things use POST requests, and POSTs coming from
another website are refused (a "cross-site request forgery" check), so a
malicious page in your browser can't press the Import button for you.
"""

import secrets
import shutil
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from flask import (
    Flask,
    abort,
    render_template,
    request,
    send_from_directory,
    url_for,
)

from home_media_hub import __version__
from home_media_hub.clips import (
    VIDEO_SUFFIXES,
    ClipError,
    camera_choices,
    clean_folder_text,
    index_clips,
    scan_folder,
    search_clips,
)
from home_media_hub.config import ConfigError, is_inside
from home_media_hub.config_file import save_setting
from home_media_hub.drain import estimates_from_history
from home_media_hub.health import evaluate, worst_severity
from home_media_hub.history import HistoryStore
from home_media_hub.models import with_distinct_names
from home_media_hub.report import STATUS_HEADERS, status_cells
from home_media_hub.web.folder_picker import PickerUnavailable, pick_folder
from home_media_hub.web.import_job import ImportJob, start_thread

# Number of recent clips listed on the Clips page.
# Most search results shown on one page; the total is still reported.
SEARCH_RESULT_LIMIT = 500
# The format browsers send from an <input type="datetime-local">.
DATETIME_LOCAL_FORMAT = "%Y-%m-%dT%H:%M"
ALL_CAMERAS = ""
# Requests from these addresses come from the PC running the hub itself.
LOCAL_ADDRESSES = {"127.0.0.1", "::1"}
# Titles for the folder window, by which Browse button opened it.
BROWSE_TITLES = {
    "repo": "Choose the folder to keep clips in",
    "import": "Choose the folder to import clips from",
}


def _human_size(size_bytes):
    """1536000 -> "1.5 MB"."""
    size = float(size_bytes)
    for unit in ("bytes", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "bytes" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"  # pragma: no cover - loop always returns.


def _local_time(moment):
    """Show a UTC time in the PC's own time zone, e.g. "2026-12-12 18:05"."""
    return moment.astimezone().strftime("%Y-%m-%d %H:%M")


def _device_names(config):
    """Return {serial: name} from history, without creating a database."""
    if not config.history_path.exists():
        return {}
    with HistoryStore(config.history_path) as store:
        return store.device_names()


def _parse_search_time(text, label):
    """Turn a datetime-local value into a datetime.

    :return: (datetime or None, error message or None). Empty means "no limit".
    """
    if not text:
        return None, None
    try:
        return datetime.strptime(text, DATETIME_LOCAL_FORMAT), None
    except ValueError:
        return None, f"{label} time not understood: {text!r}."


def _search_from_args(args):
    """Read the search form, returning (form values, filters, error messages).

    ``end`` is inclusive to the minute: "to 20:31" includes a clip recorded
    at 20:31:41, so one minute is added before filtering with "before end".
    """
    form = {name: args.get(name, "").strip() for name in ("camera", "start", "end")}
    errors = []
    start, error = _parse_search_time(form["start"], "From")
    errors += [error] if error else []
    end, error = _parse_search_time(form["end"], "To")
    errors += [error] if error else []
    if start and end and start > end:
        errors.append("The 'From' time is after the 'To' time.")
    filters = {
        "camera_key": form["camera"] or None,
        "start": start,
        "end": end + timedelta(minutes=1) if end else None,
    }
    return form, filters, errors


def choose_repo(folder_text, stick, config_path):
    """Check, create and save a new repo folder; return the new clip settings.

    :raises ClipError: if the folder can't be used.
    :raises ConfigError: if the config file can't be updated.
    """
    text = clean_folder_text(folder_text)
    if not text:
        raise ClipError("Enter the folder to keep clips in.")
    repo = Path(text)
    if not repo.is_absolute():
        raise ClipError(f"Enter a full path, such as D:\\Arlo clips (got {text!r}).")
    if stick is not None and (is_inside(repo, stick) or is_inside(stick, repo)):
        raise ClipError("The repo must be outside the stick folder (and not contain it).")
    try:
        # "Created if missing." Also fails (FileExistsError) if it's a file.
        repo.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ClipError(f"Can't use {repo} as the repo: {exc}") from exc
    return save_setting(config_path, "clips", "repo", str(repo)).clips


def _same_origin(req):
    """True unless the request clearly came from a different website.

    Browsers send an ``Origin`` (or at least a ``Referer``) header with form
    POSTs. If either names a different host than ours, refuse the request.
    """
    claimed = req.headers.get("Origin") or req.headers.get("Referer")
    if not claimed:
        return True  # Not a cross-site browser request.
    return urlsplit(claimed).netloc == req.host


def create_app(config, now=None, copy_file=shutil.copy2, run_import=start_thread,
               config_path=None, folder_picker=pick_folder):
    """Build the Flask app for ``config``.

    :param folder_picker: For tests: replaces the Windows "Select Folder"
        window opened by the Browse buttons.

    :param config_path: The config file, so the "Change" button can save a
        new repo folder in it. Without it the repo can't be changed here.

    :param now: For tests: a function returning the current time.
    :param copy_file: For tests: the function used to copy each clip.
    :param run_import: For tests: how the background import is started
        (tests run it straight away instead of on a thread).
    """
    app = Flask(__name__)
    # A fresh random key each start; only used for one-off flash messages.
    app.secret_key = secrets.token_hex(32)
    app.config["HMH_CONFIG"] = config
    # The clip settings can change while the app runs (the repo "Change"
    # button), so everything reads them from here, not from ``config``.
    live = {"clips": config.clips}
    now = now or (lambda: datetime.now(timezone.utc))
    import_job = ImportJob(copy=copy_file, runner=run_import)
    picker_lock = threading.Lock()  # One folder window at a time.
    # Stored on the app so tests can look at it.
    app.extensions["hmh_import_job"] = import_job

    @app.before_request
    def refuse_cross_site_posts():
        if request.method == "POST" and not _same_origin(request):
            abort(403)

    @app.after_request
    def security_headers(response):
        # Basic hardening: no framing, no content-type guessing, only load
        # resources from this app itself.
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "default-src 'self'"
        return response

    @app.context_processor
    def common_values():
        return {"version": __version__}

    @app.template_filter("thousands")
    def thousands(number):
        """In templates, ``{{ 2813 | thousands }}`` shows "2,813"."""
        return f"{number:,}"

    @app.get("/")
    def dashboard():
        rows, issues, last_checked = [], [], None
        if config.history_path.exists():
            with HistoryStore(config.history_path) as store:
                latest = store.latest_readings()
                # Same-named cameras get serial endings so rows can be told apart.
                statuses = with_distinct_names([reading.status for reading in latest])
                estimates = estimates_from_history(store, statuses, now())
            issues = evaluate(statuses, config.thresholds, estimates)
            rows = [status_cells(s, estimates.get(s.device_id)) for s in statuses]
            if latest:
                last_checked = _local_time(max(reading.taken_at for reading in latest))
        worst = worst_severity(issues)
        return render_template(
            "dashboard.html",
            headers=STATUS_HEADERS,
            rows=rows,
            issues=issues,
            summary="OK" if worst is None else worst.value.upper(),
            last_checked=last_checked,
        )

    @app.get("/clips")
    def clips_page():
        clips = live["clips"]
        if not clips.configured:
            return render_template("clips.html", clips=clips,
                                   can_change_repo=config_path is not None)
        form, filters, errors = _search_from_args(request.args)
        index = index_clips(clips.repo, _device_names(config))
        # If the form had a mistake, show everything rather than a wrong subset.
        found = index if errors else search_clips(index, **filters)

        def link(name):
            """URL of this page with the current search, playing ``name``.

            ``#player`` makes the browser scroll to the player.
            """
            return url_for("clips_page", **{k: v for k, v in form.items() if v},
                           play=name, _anchor="player")

        def row(clip):
            return {"camera": clip.camera,
                    "recorded": clip.recorded_at.strftime("%Y-%m-%d %H:%M:%S"),
                    "time_from_name": clip.time_from_name,
                    "name": clip.name,
                    "size": _human_size(clip.size_bytes),
                    "play_url": link(clip.name)}

        # ?play=<file name> shows a player above the results. Only a clip that
        # is in the current results can be played, so the Newer/Older buttons
        # always step through what the search found.
        playing, play_error = None, None
        names = [clip.name for clip in found]
        wanted = request.args.get("play", "")
        if wanted in names:
            position = names.index(wanted)
            playing = row(found[position])
            playing["video_url"] = url_for("clip_video", name=wanted)
            # Results are newest first: the newer clip is the one before.
            playing["newer_url"] = link(names[position - 1]) if position > 0 else None
            playing["older_url"] = link(names[position + 1]) if position + 1 < len(names) else None
        elif wanted:
            play_error = f"Can't play {wanted!r}: it isn't in these search results."

        return render_template(
            "clips.html",
            clips=clips,
            repo_count=len(index),
            cameras=camera_choices(index),
            all_cameras=ALL_CAMERAS,
            form=form,
            errors=errors,
            searched=any(form.values()),
            total=len(found),
            playing=playing,
            play_error=play_error,
            can_change_repo=config_path is not None,
            results=[row(clip) for clip in found[:SEARCH_RESULT_LIMIT]],
        )

    @app.get("/clips/video/<name>")
    def clip_video(name):
        """Send one clip from the repo to the browser's video player.

        Only plain video file names directly inside the repo are served:
        ``send_from_directory`` refuses anything that tries to climb out of
        the folder (such as ``..\\secret``) with "404 Not Found". It also
        answers "range" requests, which is what lets the player jump to
        any point in a clip without downloading all of it first.
        """
        clips = live["clips"]
        if not clips.configured or Path(name).suffix.lower() not in VIDEO_SUFFIXES:
            abort(404)
        return send_from_directory(clips.repo, name, mimetype="video/mp4", conditional=True)

    def json_folder():
        """The folder typed into the import dialog (sent as JSON)."""
        data = request.get_json(silent=True) or {}
        return str(data.get("folder", ""))

    @app.post("/clips/import/scan")
    def scan_for_import():
        """Count the videos in a folder, and how many are new. Copies nothing."""
        if not live["clips"].configured:
            return {"error": "Choose a repo folder first."}, 400
        try:
            scan = scan_folder(json_folder(), live["clips"].repo)
        except ClipError as exc:
            return {"error": str(exc)}, 400
        return {"folder": str(scan.folder), "found": scan.found,
                "new": len(scan.new), "already": scan.already}

    @app.post("/clips/import/start")
    def start_import():
        """Start copying a folder's new clips in the background."""
        repo = live["clips"].repo
        if repo is None:
            return {"error": "Choose a repo folder first."}, 400
        if import_job.snapshot()["state"] == "running":
            return {"error": "An import is already running."}, 409
        try:
            # Scanned again (not trusted from the dialog), so the numbers are
            # current and the folder is checked on the server.
            scan = scan_folder(json_folder(), repo)
        except ClipError as exc:
            return {"error": str(exc)}, 400
        if not import_job.start(scan, repo):
            return {"error": "An import is already running."}, 409
        return import_job.snapshot(), 202

    @app.get("/clips/import/status")
    def import_status():
        """How far the current or last import has got (polled by the dialog)."""
        return import_job.snapshot()

    @app.post("/folders/browse")
    def browse_for_folder():
        """Open the Windows folder window on this PC; return the chosen path.

        Answers ``{"folder": "D:\\Arlo clips"}``, or ``{"folder": null}`` if
        the window was cancelled. The request waits while the window is open.
        """
        if request.remote_addr not in LOCAL_ADDRESSES:
            # Only the person at this PC can see the window it would open.
            return {"error": "Browse only works on the PC running the hub. "
                             "Type the path instead."}, 403
        if not picker_lock.acquire(blocking=False):
            return {"error": "A folder window is already open. Look for it behind "
                             "the browser."}, 409
        try:
            data = request.get_json(silent=True) or {}
            title = BROWSE_TITLES.get(data.get("purpose"), "Select folder")
            folder = folder_picker(clean_folder_text(data.get("initial", "")), title=title)
        except PickerUnavailable as exc:
            return {"error": str(exc)}, 501
        finally:
            picker_lock.release()
        return {"folder": folder}

    @app.post("/clips/repo")
    def change_repo():
        """Save a new repo folder in config.toml and start using it.

        Clips already in the old repo are not moved; the app simply copies
        to, and searches, the new folder from now on.
        """
        if config_path is None:
            return {"error": "The repo can't be changed here: no config file is known."}, 400
        if import_job.snapshot()["state"] == "running":
            return {"error": "Wait for the import to finish first."}, 409
        try:
            new_clips = choose_repo(json_folder(), live["clips"].stick, config_path)
        except (ClipError, ConfigError) as exc:
            return {"error": str(exc)}, 400
        live["clips"] = new_clips
        return {"repo": str(new_clips.repo)}

    return app
