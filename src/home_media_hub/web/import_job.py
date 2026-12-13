"""Run one clip import in the background and report its progress.

Why a background job?
---------------------
Copying a few thousand clips takes minutes. If the web request did the
copying itself, the browser would sit waiting with no feedback (and might
give up). Instead the import runs on its own thread, and the page asks
"how far along are you?" every half second through ``snapshot()``.

Beginner notes
--------------
* A *thread* is a second line of work running at the same time as the web
  server, which keeps answering page requests meanwhile.
* Both threads touch the same progress numbers, so every read and write
  goes through ``self._lock``. Without it, the page could read the numbers
  half-way through an update.
* Only one import may run at a time: two imports into the same repo could
  both decide a clip is new and copy it twice.
"""

import threading

from home_media_hub.clips import ClipError, import_clips

# Failures listed in the progress report; the total count is always given.
MAX_FAILURES_SHOWN = 20


def start_thread(target):
    """Run ``target()`` on a background thread (tests replace this)."""
    # daemon=True: the thread won't keep the program alive after Ctrl+C.
    threading.Thread(target=target, name="clip-import", daemon=True).start()


class ImportJob:
    """The state of the current (or last) import, safe to share between threads."""

    def __init__(self, copy, runner=start_thread):
        """
        :param copy: The file copy function passed on to ``import_clips``.
        :param runner: Starts the work; ``start_thread`` unless testing.
        """
        self._copy = copy
        self._runner = runner
        self._lock = threading.Lock()
        self._state = {"state": "idle"}

    def snapshot(self):
        """Return a copy of the current progress, ready to send as JSON."""
        with self._lock:
            return dict(self._state)

    def start(self, scan, repo):
        """Start importing the clips found by ``scan`` into ``repo``.

        :param scan: A :class:`~home_media_hub.clips.ScanResult`, made just
            before, so its folder is already checked.
        :return: False (and nothing starts) if an import is already running.
        """
        with self._lock:
            if self._state["state"] == "running":
                return False
            self._state = {
                "state": "running",
                "folder": str(scan.folder),
                "total": len(scan.new),
                "done": 0,
                "current": "",
            }
        self._runner(lambda: self._run(scan, repo))
        return True

    def _progress(self, done, total, clip):
        with self._lock:
            self._state.update(done=done, total=total, current=clip.name)

    def _run(self, scan, repo):
        try:
            result = import_clips(scan.folder, repo, copy=self._copy,
                                  progress=self._progress, scan=scan)
        except ClipError as exc:
            final = {"error": str(exc), "copied": 0, "skipped": 0, "failed": [],
                     "failed_count": 0}
        else:
            final = {
                "error": None,
                "copied": len(result.copied),
                "skipped": result.skipped,
                "failed_count": len(result.failed),
                "failed": [{"name": clip.name, "error": error}
                           for clip, error in result.failed[:MAX_FAILURES_SHOWN]],
            }
        with self._lock:
            self._state.update(final, state="done", current="")
