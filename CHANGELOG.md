# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project
uses [Semantic Versioning](https://semver.org/).

## [0.3.0] - Unreleased

### Added
- `hmh import-clips [--from FOLDER]`: copies every MP4 clip from the
  SmartHub's USB stick (`Arlo/000000/`, `000001/`, ..., or a network share
  of it), or any other folder, into one flat folder, the clip repo, keeping
  the original names. It reports how many are new before copying and
  prints progress. The source folder is only read. Copies go through a
  `.partial` file, clips already in the repo are skipped, and failures are
  listed with exit code 3.
- `hmh web [--open]`: a local browser GUI (Flask + Waitress) with a Cameras
  page (latest readings, drain, issues) and a Clips page (repo folder and
  clip count, and a search of the repo by camera, one or all, and a
  date/time range).
  **Import new clips** opens a dialog box asking for the folder (suggesting
  the `stick` folder), scans it and reports how many videos are new, then
  imports them in the background with a live progress bar.
  **Change** next to the repo saves a new repo folder in `config.toml`
  (only that line is changed; comments are kept). Both dialogs have a
  **Browse…** button that opens the Windows folder window (only when
  the page is opened on the hub PC itself). Camera and recording time are read from the
  hub's file names (`<camera ID>_<counter>_<YYYYMMDD>_<HHMMSS>.mp4`).
  Each result has a Play link: the clip plays in the page, with seeking,
  and ← Older / Newer → buttons step through the search results.
  Local-only by default, refuses cross-site form posts and sets security
  headers.
- New optional `[clips]` (repo, and optionally stick) and `[web]` (host, port)
  config sections, with validation.
- New guide: docs/clips-and-gui.md.

### Changed
- Cameras that share a name are shown with the end of their serial number,
  e.g. `es2 (D3A59)`, in the `hmh check` report and the GUI. History keeps
  the real Arlo names.

## [0.2.0] - Unreleased

### Added
- Battery drain tracking: `hmh check` shows each camera's drain (% per day)
  and estimated days left, worked out from stored readings since its last
  charge. Shows `learning` until there are 24 hours and 3 readings.
- New warning when a battery is expected to run out within
  `days_left_warning` days (default 3; 0 turns it off).
- Report shows "(plugged in)" when a charger is connected but not charging,
  and a Power column with the camera's Power Management setting number.
- History stores charger state and power mode; existing databases are
  upgraded automatically and keep their readings.
- `HistoryStore.readings()` can filter by serial number.

## [0.1.0] - Unreleased

### Added
- Phase 1: Arlo health checker.
  - `hmh check`: reads battery, charging, signal and online status for the
    SmartHub, cameras and doorbells; prints a report; exits 0/1/2/3.
  - `hmh history`: shows stored readings from a local SQLite database.
  - `hmh dump-status`: prints raw status fields with media links and
    secrets removed, to help discover the USB storage field.
  - Status-only Arlo adapter: media library and thumbnail fetching disabled,
    enforced by a static guard-rail test and pyaarlo contract tests.
  - TOML configuration with validated thresholds; passwords from
    environment variables.
- GitHub Actions CI: flake8 plus pytest with a 90% coverage minimum, on
  Windows and Linux, Python 3.11 and 3.13.
- Documentation: README, design notes and Arlo setup guide.
- MIT license.
- `hmh check-credentials`: checks the email and password for hidden
  characters (trailing spaces, non-breaking or zero-width spaces, control
  characters) without contacting Arlo. `hmh check` runs the same check
  first and refuses to sign in if it fails, to avoid Arlo lock-outs.
  `skip_password_check` in `[arlo]` turns the password check off.
- `hmh dump-status` now shows each device's live status values (e.g.
  charging and charger details) as well as the sign-in device list, and
  labels devices with their serial number so same-named cameras stay apart.
- Clear explanation when Arlo rejects the sign-in (Arlo error 9015), in
  place of pyaarlo's raw `error in new response=...` log lines.

### Fixed
- Readings could be stale: pyaarlo saved every device's last status to
  `aarlo.pickle` and reloaded it at the next start, so a run could report
  the previous run's numbers (and skip waiting for fresh ones). The status
  cache is now disabled and any old cache file is deleted; the sign-in
  session cache is kept.
- Cameras on a SmartHub showed as "mains" with no status, and the report
  said "OK". The hub sends camera status a few seconds after sign-in; the
  checker now waits for it (up to 30 seconds). Cameras are no longer
  assumed mains-powered when Arlo has not said so, and a camera that sends
  no status at all is reported as a warning.
- Setup docs and README now set passwords with single quotes; double quotes
  let PowerShell silently alter passwords containing `$` or backticks.
- Passwords no longer appear if the settings object is ever printed.
