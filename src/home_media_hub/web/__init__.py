"""The browser GUI, started with ``hmh web``.

What it shows
-------------
* **Dashboard** (``/``): every device's latest reading from the history
  database (battery, signal, drain, days left) and any health issues.
  It reads *stored* readings only and never signs in to Arlo itself, so
  opening the page can't trigger two-factor prompts or failed sign-ins.
  Readings come from scheduled ``hmh check`` runs.
* **Clips** (``/clips``): the configured source and destination, the most
  recently collected clips, and an "Import new clips" button.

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
from datetime import datetime, timezone
from urllib.parse import urlsplit

from flask import Flask, abort, flash, redirect, render_template, request, url_for

from home_media_hub import __version__
from home_media_hub.clips import ClipError, collected_clips, find_clips, import_clips
from home_media_hub.drain import estimates_from_history
from home_media_hub.health import evaluate, worst_severity
from home_media_hub.history import HistoryStore
from home_media_hub.models import with_distinct_names
from home_media_hub.report import STATUS_HEADERS, status_cells

# Number of recent clips listed on the Clips page.
RECENT_CLIP_LIMIT = 50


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


def _same_origin(req):
    """True unless the request clearly came from a different website.

    Browsers send an ``Origin`` (or at least a ``Referer``) header with form
    POSTs. If either names a different host than ours, refuse the request.
    """
    claimed = req.headers.get("Origin") or req.headers.get("Referer")
    if not claimed:
        return True  # Not a cross-site browser request.
    return urlsplit(claimed).netloc == req.host


def create_app(config, now=None, copy_file=shutil.copy2):
    """Build the Flask app for ``config``.

    :param now: For tests: a function returning the current time.
    :param copy_file: For tests: the function used to copy each clip.
    """
    app = Flask(__name__)
    # A fresh random key each start; only used for one-off flash messages.
    app.secret_key = secrets.token_hex(32)
    app.config["HMH_CONFIG"] = config
    now = now or (lambda: datetime.now(timezone.utc))
    import_lock = threading.Lock()  # Only one import at a time.
    # Stored on the app so tests can check the "already running" message.
    app.extensions["hmh_import_lock"] = import_lock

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
        clips = config.clips
        source_count, source_error = None, None
        if clips.configured:
            try:
                if clips.source.is_dir():
                    source_count = len(find_clips(clips.source))
                else:
                    source_error = "Not reachable. Is the USB stick switched to the router?"
            except OSError as exc:
                source_error = f"Not reachable ({exc})"
        recent = collected_clips(clips.destination, RECENT_CLIP_LIMIT) if clips.configured else []
        return render_template(
            "clips.html",
            clips=clips,
            source_count=source_count,
            source_error=source_error,
            recent=[
                {"camera": c.camera, "day": c.day, "name": c.name,
                 "size": _human_size(c.size_bytes)}
                for c in recent
            ],
        )

    @app.post("/clips/import")
    def run_import():
        clips = config.clips
        if not clips.configured:
            flash("Set 'source' and 'destination' in the [clips] section of your config.",
                  "error")
            return redirect(url_for("clips_page"))
        if not import_lock.acquire(blocking=False):
            flash("An import is already running.", "error")
            return redirect(url_for("clips_page"))
        try:
            devices = {}
            if config.history_path.exists():
                with HistoryStore(config.history_path) as store:
                    devices = store.device_names()
            result = import_clips(clips.source, clips.destination, devices, copy=copy_file)
        except ClipError as exc:
            flash(str(exc), "error")
        else:
            flash(f"Copied {len(result.copied)} new clip(s); "
                  f"{result.skipped} already collected.", "ok")
            for source, error in result.failed:
                flash(f"Failed: {source.name}: {error}", "error")
        finally:
            import_lock.release()
        return redirect(url_for("clips_page"))

    return app
