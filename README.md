# home-media-hub

[![CI](https://github.com/scorputer/home-media-hub/actions/workflows/ci.yml/badge.svg)](https://github.com/scorputer/home-media-hub/actions/workflows/ci.yml)

A local-first home media hub that runs on an always-on Windows PC.

| Part | Status | What it does |
|---|---|---|
| **Arlo health checker** | Available | Checks battery, charging, signal and online status for every Arlo camera and the SmartHub, keeps a history, and reports problems. |
| **Clip repo** | Available | Copies MP4 recordings from the SmartHub's USB stick (or a share of it) into one flat folder, the clip repo. |
| **Browser GUI** | Available | A local web page showing device health, an import button, a search of the clip repo by camera and date/time, and a player to watch clips in the browser. |
| Alerts | Phase 2 (planned) | Windows notifications and/or email when something needs attention. |
| DVD library | Phase 4 (planned) | Setup guide and helper scripts for MakeMKV, HandBrake and Jellyfin (Fire TV app). |

## Design principles

1. **Status only, never recordings.** The checker reads small status values
   from Arlo, the same way the Arlo app and your SmartHub do. It never lists,
   downloads or streams recordings or snapshots. This is enforced in code
   *and* by an automated test that fails the build if media features are
   ever used. See [docs/design.md](docs/design.md).
2. **Your data stays on your PC.** History is kept in a local SQLite file,
   clips are copied from your own USB stick, and the GUI is served by your
   own PC. No paid services, no third-party servers besides Arlo's own.
3. **Unknown means unknown.** If Arlo doesn't report a value, the checker
   says so instead of guessing.
4. **Every change is tested.** Unit tests run in GitHub Actions on Windows
   and Linux for every push and pull request.

## Quick start

Requires Python 3.11 or newer.

```powershell
git clone https://github.com/scorputer/home-media-hub.git
cd home-media-hub
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e .
```

Create your config file and set your Arlo password for this terminal:

```powershell
mkdir $HOME\.home-media-hub
copy config.example.toml $HOME\.home-media-hub\config.toml
notepad $HOME\.home-media-hub\config.toml
$env:HMH_ARLO_PASSWORD = 'your-arlo-password'
```

Use **single quotes** around the password. In PowerShell, double quotes treat
`$` and the backtick (`` ` ``) as special characters, which silently changes
some passwords.

Check the email and password for hidden characters (this does not contact
Arlo, and never prints the password):

```powershell
hmh check-credentials
```

Run a check (the first run asks for Arlo's two-factor code):

```powershell
hmh check
```

Example output:

```text
Arlo health check: WARNING

Device      Type          Battery         Signal  Power  Drain     Days left  Status
----------  ------------  --------------  ------  -----  --------  ---------  ------
SmartHub    base_station  mains           -       -      -         -          online
Front Door  camera        24%             4/5     2      9.5%/day  ~3         online
Garage      camera        81%             2/5     2      1.2%/day  ~68        online
Back Door   camera        40% (charging)  3/5     2      charging  -          online

[WARNING] Front Door: Battery low (24%)
[WARNING] Front Door: Battery expected to run out in about 3 days
[WARNING] Garage: Weak signal (2/5 bars)
```

**Drain** and **Days left** are estimated from your stored readings since each
camera's last charge. They show `learning` until there are at least 24 hours
and 3 readings, so schedule regular checks (see the setup guide) to start
collecting data. **Power** is the camera's Power Management setting from the
Arlo app, as Arlo's number.

Full setup, including unattended two-factor sign-in and scheduling hourly
checks with Windows Task Scheduler, is in [docs/arlo-setup.md](docs/arlo-setup.md).

### Clips and the GUI

Start the GUI, choose a repo folder on the Clips page, and press
**Import new clips** to pick the folder to copy from. Or from the command
line:

```powershell
hmh import-clips --from 'E:\Arlo'   # copy new clips into the repo
hmh web --open        # open the GUI at http://127.0.0.1:8080/, search and play
```

Setup details are in [docs/clips-and-gui.md](docs/clips-and-gui.md).

## Commands

| Command | What it does |
|---|---|
| `hmh check` | Read status now, save it to history, print a report. |
| `hmh check --no-record` | Same, but don't save to history. |
| `hmh history [--device NAME] [--days N]` | Show stored readings (default: last 7 days). |
| `hmh dump-status` | Print raw status fields as JSON (media links and secrets removed). |
| `hmh check-credentials` | Check the email and password for hidden characters, without contacting Arlo. |
| `hmh import-clips [--from FOLDER]` | Copy new clips from FOLDER (default: the `stick` folder) and its sub-folders into the flat clip repo. Never changes FOLDER. |
| `hmh web [--open]` | Start the browser GUI (Ctrl+C to stop); `--open` also opens your browser. |

`hmh check` exit codes: `0` healthy, `1` warnings, `2` critical, `3` error.
`hmh check-credentials` exits `0` if the credentials look fine and `3` if not.
`hmh import-clips` exits `0` if every clip copied and `3` if any failed.

## Development

```powershell
pip install -e ".[dev]"
python -m flake8 src tests      # Style check (PEP 8)
python -m pytest --cov          # Tests with coverage (minimum 90%)
```

Project layout:

```text
src/home_media_hub/
    arlo_adapter.py   The only module that talks to Arlo (via pyaarlo)
    config.py         Loads and validates config.toml
    models.py         Plain data types (DeviceStatus, HealthIssue, ...)
    health.py         Rules that turn readings into issues
    history.py        SQLite history store
    drain.py          Battery drain estimates from history
    report.py         Plain-text report formatting
    clips.py          Copies clips to the repo and searches them (no Arlo code)
    config_file.py    Changes one setting in config.toml, keeping comments
    web/              The browser GUI (Flask app, import job, folder picker,
                      templates, CSS, JS)
    cli.py            The `hmh` command
tests/                Unit tests (run in GitHub Actions)
docs/                 Design notes and setup guides
```

See [CHANGELOG.md](CHANGELOG.md) for release history.

## License

[MIT](LICENSE)

## Known limitations

- **USB storage status is not read yet.** pyaarlo has no named field for the
  SmartHub's USB storage. Run `hmh dump-status` and look for a storage-related
  field. Once we know what your hub reports, adding storage checks is a small change.
- **Arlo's API is unofficial.** pyaarlo is a community library; an Arlo change
  can break it. All Arlo code is isolated in one module, and contract tests
  flag incompatible pyaarlo releases.
