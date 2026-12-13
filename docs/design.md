# Design notes

## Goals

- Replace manual battery and storage checks of an Arlo system (cameras on a
  SmartHub with local USB storage, no subscription).
- Keep everything on the home PC: no paid services, no third-party servers
  besides Arlo's own.
- Never touch recordings in Arlo's cloud. Clips are only ever copied from
  the user's own USB stick, which is treated as read-only.

## Why Arlo's cloud is involved at all

The SmartHub has no local API. It keeps an outgoing connection to Arlo's
servers and reports small status messages (battery, signal, online state)
there; commands come back the same way. The Arlo phone app reads status
from the cloud even when it is on the same Wi-Fi. pyaarlo copies the app,
so it reads status from the same place. Recordings stay on the USB key.

## Architecture

```text
            +------------------+
  Arlo  <-->|  arlo_adapter.py |  the only module that imports pyaarlo
  cloud     +--------+---------+
                     | DeviceStatus (plain data)
          +----------+-----------+
          v          v           v
     health.py   history.py   report.py
     (rules)     (SQLite)     (text)
          \          |          /
           +-------- cli.py ---+
                         |
  USB stick --> clips.py +--> web/ (browser GUI)
  (read-only)
```

- **models.py** holds plain dataclasses with no Arlo code, so everything
  except the adapter can be tested without a network.
- **arlo_adapter.py** converts pyaarlo devices into `DeviceStatus`. If Arlo
  or pyaarlo changes, this is the only file that needs fixing.
- **health.py** contains pure rules (input readings, output issues).
- **history.py** stores readings in SQLite, in UTC.
- **cli.py** connects the pieces and maps the result to an exit code.
- **clips.py** copies clips from a folder (the USB stick) into the flat
  clip repo, and indexes and searches the repo. It has no Arlo code at all.
- **web/** is a small Flask app served by Waitress. It reads the history
  database and the clip folders; it never signs in to Arlo.

## How "status only" is enforced

Out of the box, pyaarlo does two media-related things when it connects:
it requests each camera's recording list (the "media library") and each
camera's latest thumbnail. We prevent both:

| Layer | Mechanism |
|---|---|
| Construction | `ArloMediaLibrary` is temporarily replaced with `_NullMediaLibrary` while pyaarlo starts, so its library never makes requests. The real class is always restored afterwards. |
| Start-up refreshes | A `PyArlo` subclass overrides `_refresh_camera_media` and `_refresh_camera_thumbnails` to do nothing. |
| Settings | `library_days=0` and `save_media_to=""` as an extra safety net. |
| Code review | `tests/test_no_media_access.py` scans `src/` and fails if any media attribute (e.g. `last_video`, `download_video`) is used. |
| Hub media features | The SmartHub has its own local-storage media library and "RATLS" playback tunnel. pyaarlo only starts these when a program calls `build_media_library()` / `build_ratls()`; ours never does, and the guard test forbids both. |
| Upgrades | `tests/test_pyaarlo_contract.py` checks the installed pyaarlo still works the way the overrides assume. pyaarlo is pinned to `<0.9`. |

These overrides rely on two private pyaarlo details (the module-level
`ArloMediaLibrary` name and the two `_refresh_*` methods). That is a
deliberate trade-off: the contract tests make an incompatible upgrade fail
loudly in CI rather than quietly fetching media.

**Residual note:** the checker connects, reads, and disconnects within a few
seconds. While connected, pyaarlo still receives Arlo's live event messages
(e.g. "motion started"), which can include links to new media. The checker
never follows them.

## Waiting for camera status

Base stations such as the SmartHub send their cameras' status (battery,
signal, online state) as a separate event a few seconds *after* sign-in.
Reading immediately returns empty values. `ArloStatusSource` therefore waits
after connecting, checking every 0.5 s, until every camera and doorbell has
reported at least one status value, or 30 seconds pass. A device still silent
after that is reported as "No status received from Arlo" (a warning), never
as healthy.

## Data handling

| Data | Where it lives |
|---|---|
| Arlo password, IMAP password | Environment variables only (`HMH_ARLO_PASSWORD`, `HMH_TFA_PASSWORD`). |
| Arlo session cache (to skip 2FA on each run) | `~/.home-media-hub/arlo-session/` |
| Device status between runs | Not kept by pyaarlo (`save_state=False`), so every run reports fresh values. Only our own history database keeps past readings. |
| Readings history | `~/.home-media-hub/history.sqlite3` |
| Config (no secrets) | `~/.home-media-hub/config.toml` |
| Collected clips | The `[clips] repo` folder you choose. The stick is only read. |

`hmh dump-status` removes any field whose name suggests a media link or a
secret (`url`, `image`, `video`, `token`, `auth`, ...) before printing.

## Health rules

| Condition | Severity |
|---|---|
| Camera/doorbell that sent no status at all | Warning (other rules skipped) |
| Device reported as unavailable | Critical (other rules skipped) |
| Battery at or below `battery_critical` (default 15%), not charging | Critical |
| Battery at or below `battery_warning` (default 30%), not charging | Warning |
| Battery device with no reported level | Warning |
| Signal at or below `signal_warning` (default 2/5 bars) | Warning |
| Expected to run out within `days_left_warning` days (default 3), unless already critical | Warning |

## Battery drain estimates

`drain.py` is pure logic, with no Arlo or database code:

1. Take one device's readings from the last 30 days, **by serial number** so
   same-named cameras stay apart.
2. Find the current discharge period: walk back from the newest reading and
   stop at a reading taken on a charger, or at a rise of 3+ percentage points
   (a recharge in between). Smaller rises are treated as Arlo's normal wobble.
3. With at least 24 hours and 3 readings in that period, fit a least-squares
   line through the battery levels; its slope is the drain in % per day.
   Using every reading means one odd value barely moves the estimate.
4. Days left = current % / drain rate. Drain under 0.1%/day is "stable".

States shown: `learning` (not enough data), `charging`, plugged in (charger
connected but not charging), `stable`, or a rate such as `4.0%/day`.

History also stores each reading's **charger state** and **power mode**, so
the effect of changing a camera's Power Management setting on its drain can
be compared before and after. Databases from 0.1.0 gain these columns
automatically on first open; existing readings are kept.

## Clip collection

The importer works on any folder, so it doesn't care whether the stick is in
the PC or shared by the router. Every clip in the stick's numbered folders
(`Arlo/000000`, `000001`, ...) is copied, under its original name, into
one flat folder: the repo.

- Copies are written to `*.partial` and renamed when complete, so a crash
  can't leave a truncated clip that looks finished. Same name and size
  means "already there"; a different clip with the same name gets a
  numbered name.
- No sorting into folders is needed, because the hub's file names
  (`<camera ID>_<counter>_<YYYYMMDD>_<HHMMSS>.mp4`) already hold the camera
  and the recording time.

## Importing from the GUI

The import dialog works in two steps so you see what will happen first:

1. **Scan** (`POST /clips/import/scan`): `clips.scan_folder` lists the
   videos under the folder and checks which are already in the repo. It
   copies nothing.
2. **Start** (`POST /clips/import/start`): the folder is scanned again on
   the server (the browser's numbers are never trusted) and
   `web.import_job.ImportJob` copies the new clips on a background thread.
   The dialog polls `GET /clips/import/status` twice a second for
   `done`/`total`/`current` and draws the progress bar.

Only one import runs at a time; a second start gets "409 Conflict". The
folder must exist and must not overlap the repo, so a repo can never be
imported into itself.

The dialog needs a little JavaScript (`web/static/clips.js`). It is loaded
from the app itself, so the strict `default-src 'self'` Content Security
Policy still blocks any inline or outside script.

## Changing the repo from the GUI

`POST /clips/repo` checks the folder (full path, outside the stick
folder), creates it, and saves it with `config_file.save_setting`. That
edits only the `repo =` line in `config.toml` (adding it, or the
`[clips]` section, if missing), so the user's comments survive. The
edited file is validated with `load_config` and written to a temporary
file that replaces the original in one step, so a bad edit or a crash
can't break the config. The running app switches to the new repo
immediately. It is refused while an import is running.

## Folder picker

Browsers never reveal real folder paths, so the **Browse…** buttons
call `POST /folders/browse`, which opens tkinter's `askdirectory` on
the server PC (`web/folder_picker.py`) and returns the chosen path (or
`null` if cancelled). Because the window appears on the server's
desktop, the endpoint only answers requests from `127.0.0.1`/`::1`
(403 otherwise), allows one window at a time (409), and returns 501
when there is no desktop or no tkinter. The picker is injected into
`create_app`, so tests use a fake and never open a window.

## Clip index and search

`clips.index_clips` lists the repo folder (top level only) and reads each
file name into a camera ID and a recording time. `clips.search_clips`
filters that list by camera and by a time range (start inclusive, end
exclusive; the GUI adds a minute to "To" so it includes that whole minute).

- **No database.** The index is rebuilt from the folder on every page
  load, so it can never disagree with the files. Listing a folder with
  `os.scandir` is fast enough for tens of thousands of clips; a cached
  index can be added later if a repo ever grows beyond that.
- **Camera names** come from history through `models.distinct_names`, the
  same function the report and dashboard use, so `es2 (D3A59)` means the
  same camera everywhere. An ID not in history is shown as the ID.
- **Names that don't match** the hub's pattern are still listed, as
  "Unknown camera" with the file's modified time.
- The search form uses GET, so a search is a bookmarkable URL and changes
  nothing; only the Import button uses POST.

## Clip playback

- The page uses the browser's built-in `<video>` element: no JavaScript,
  plug-ins or transcoding. The hub records H.264 MP4, which every current
  browser plays directly.
- `?play=<file name>` (added to the current search) shows the player above
  the results. Only a clip in the current results can be played, so
  Older/Newer always walk through what the search found. Older is on the
  left and Newer on the right, like a timeline.
- `/clips/video/<file name>` sends the file with Flask's
  `send_from_directory`, which refuses any name that would leave the repo
  folder (404), and answers HTTP range requests (206 Partial Content) so
  the player can seek without downloading the whole clip. Only video file
  names are served.

## Browser GUI

- Flask with Jinja2 templates (HTML is escaped automatically), served by
  Waitress, a production-quality pure-Python server that runs on Windows.
- Binds to `127.0.0.1` by default; there is no sign-in, so the docs warn
  before exposing it to the network.
- POST requests from other websites are refused (Origin/Referer check), and
  every response sets `X-Frame-Options: DENY`, `nosniff` and a
  `default-src 'self'` Content Security Policy. No external resources are
  loaded.
- Only one import runs at a time (a lock); a second click gets a message.

## Open questions

- **Power mode names:** which `powerSaveMode` number (1/2/3) matches which
  Arlo app setting (Best Battery Life / Optimized / Best Video)? Shown as the
  number until confirmed on real hardware.
- **USB storage status:** which raw field (if any) reports the SmartHub's USB
  usage? To answer it, run `hmh dump-status` against the real hub.
- **Clip time zone:** is the time in clip file names local time or UTC? It
  only matters for clips recorded near midnight, which could land in the
  next or previous day's folder. Compare a clip's name with the time shown
  for it in the Arlo app to confirm.
