# Design notes

## Goals

- Replace manual battery and storage checks of an Arlo system (cameras on a
  SmartHub with local USB storage, no subscription).
- Keep everything on the home PC: no paid services, no third-party servers
  besides Arlo's own.
- Never touch recordings.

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
```

- **models.py** holds plain dataclasses with no Arlo code, so everything
  except the adapter can be tested without a network.
- **arlo_adapter.py** converts pyaarlo devices into `DeviceStatus`. If Arlo
  or pyaarlo changes, this is the only file that needs fixing.
- **health.py** contains pure rules (input readings, output issues).
- **history.py** stores readings in SQLite, in UTC.
- **cli.py** connects the pieces and maps the result to an exit code.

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

## Open questions

- **USB storage status:** which raw field (if any) reports the SmartHub's USB
  usage? To answer it, run `hmh dump-status` against the real hub.
