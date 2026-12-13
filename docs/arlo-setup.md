# Arlo health checker: setup guide

These steps assume the project is installed as described in the
[README](../README.md#quick-start).

## 1. Create the config file

```powershell
mkdir $HOME\.home-media-hub
copy config.example.toml $HOME\.home-media-hub\config.toml
notepad $HOME\.home-media-hub\config.toml
```

Set `username` to the email you use for the Arlo app. Thresholds are
optional; the defaults are 30% (warning), 15% (critical) and 2/5 bars.

## 2. Provide your Arlo password

The password is never stored in the config file. For a one-off test in the
current terminal:

```powershell
$env:HMH_ARLO_PASSWORD = 'your-arlo-password'
```

> **Use single quotes (`'...'`), not double quotes.** Inside double quotes,
> PowerShell treats `$` and the backtick (`` ` ``) as special characters, so a
> password like `Sun$hine99` silently becomes `Sun99`. Single quotes keep
> every character exactly as typed. If your password contains a single quote,
> type it twice: `'it''s-a-secret'`.

To make it permanent for your Windows user (needed for scheduled runs):

```powershell
setx HMH_ARLO_PASSWORD 'your-arlo-password'
```

`setx` stores the value as plain text in your Windows user profile. Only your
account (and administrators) can read it. It only takes effect in **new**
terminals, so open a new one afterwards.
(Storing it in Windows Credential Manager instead is a possible future improvement.)

### Check your credentials before the first sign-in

```powershell
hmh check-credentials
```

This checks the email and password **on your PC only, without contacting
Arlo**, and never prints the password. It shows the password's length (so you
can compare it with what you expect) and flags hidden characters, such as a
trailing space or a non-breaking space picked up when copying from a password
manager or web page.

`hmh check` runs the same check automatically and refuses to sign in if it
finds a problem. That matters because pyaarlo retries a rejected sign-in up to
3 times per run, and repeated failures can temporarily lock your Arlo account.
If a flagged character really is part of your password, add
`skip_password_check = true` to the `[arlo]` section of your config.

## 3. First run: two-factor sign-in

```powershell
hmh check
```

With `tfa_source = "console"`, the first run sends a code to your email
(or SMS) and asks you to type it. The session is then cached in
`~/.home-media-hub/arlo-session/`, so later runs usually skip 2FA until
Arlo expires the session.

## 4. Unattended 2FA (for scheduled checks)

When the session expires, a scheduled run can't stop and ask you for a
code. To handle this, pyaarlo can read the code from a mailbox over IMAP:

1. Set Arlo to send 2FA codes by email to a mailbox you can use for this.
   A dedicated mailbox is safest.
2. Create an app password for that mailbox if your provider requires one.
3. Update the config:

   ```toml
   [arlo]
   tfa_source = "imap"
   tfa_type = "email"
   tfa_host = "imap.example.com"
   tfa_username = "arlo-codes@example.com"
   ```

4. Store the mailbox password:

   ```powershell
   setx HMH_TFA_PASSWORD 'mailbox-app-password'
   ```

## 5. Schedule hourly checks

Find the full path to `hmh.exe` inside your virtual environment, e.g.
`C:\path\to\home-media-hub\.venv\Scripts\hmh.exe`, then create the task:

```powershell
schtasks /Create /SC HOURLY /TN "Home Media Hub - Arlo check" /TR "\"C:\path\to\home-media-hub\.venv\Scripts\hmh.exe\" check"
```

Each run adds a reading to the history. Status is read from Arlo's cloud
(where the SmartHub already reports it), so checks should not wake the
cameras. To be sure, watch `hmh history` for the first week: if batteries
drop faster than before, change the schedule (e.g. `/SC HOURLY /MO 4` for
every 4 hours).

View recent history at any time:

```powershell
hmh history --days 3
hmh history --device "Front Door"
```

## 6. Help find the USB storage field

pyaarlo doesn't have a named field for the SmartHub's USB storage. To
help add storage checks, run:

```powershell
hmh dump-status > status.json
```

Each device appears as `kind:name (serial)` with two parts:

- `device_list`: what Arlo's device list said at sign-in.
- `live_status`: values the hub sent afterwards, such as `batteryLevel`,
  `chargingState` and `chargerTech`.

Look under the `base_station:...` entry for anything that looks like storage
(for example, size, free space or SD/USB state). The dump has media links and
secrets removed, but review it yourself before sharing it.

## Troubleshooting

| Message | Fix |
|---|---|
| `Config file not found` | Create `~/.home-media-hub/config.toml` (step 1) or pass `--config PATH`. |
| `Set the HMH_ARLO_PASSWORD environment variable` | Step 2; open a new terminal after `setx`. |
| `Sign-in was NOT attempted because the credentials look wrong` | Retype the password by hand inside single quotes (step 2), then run `hmh check-credentials`. |
| `Arlo rejected the sign-in (Arlo error 9015 ...)` | Arlo didn't accept the email/password pair. Check `username` matches your arlo.com email exactly, run `hmh check-credentials`, and make sure the password was set with single quotes. Wait a while between attempts to avoid a lock-out. |
| `Arlo sign-in failed` | Check username, password and 2FA settings; delete `~/.home-media-hub/arlo-session/` to force a fresh sign-in. |
| `Installed pyaarlo has no ...` | pyaarlo changed; reinstall with `pip install -e .` to get the pinned version. |
