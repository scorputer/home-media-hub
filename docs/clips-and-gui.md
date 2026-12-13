# Clips and the browser GUI: setup guide

This guide covers two things added in 0.3.0:

- **Collecting clips:** copying the MP4 recordings from the SmartHub's USB
  stick into a folder of your choice, sorted by camera and then by day.
- **The browser GUI:** a small web page, served by your own PC, showing
  camera health and your collected clips, with an "Import new clips" button.

Neither one talks to Arlo. Clips are read from the USB stick through a
network share (or any folder), never from Arlo's cloud.

## 1. Make the USB stick's files reachable

The importer reads clips from an ordinary folder. Two common set-ups:

- **Router USB share:** the stick is plugged into the router's USB port and
  shared on the network, for example as `\\router\usb`.
- **Stick plugged into the PC:** for example `E:\Arlo`.

The SmartHub keeps its recordings in an `Arlo` folder on the stick, split
into numbered folders (`000000`, `000001`, ...). Each clip's file name
includes the ID of the camera that recorded it. Point `source` at the
`Arlo` folder: the importer looks through all the numbered folders.

Open the folder in File Explorer first and check you can play a clip.

> **Read-only, always.** The importer only reads from the stick: it never
> moves, renames or deletes anything there. If you move the stick between
> the SmartHub and the router, use **Safely eject** (in the Arlo app or the
> router's settings) before unplugging it, so the file system isn't damaged.

## 2. Add the `[clips]` section to your config

Open your config file (`notepad $HOME\.home-media-hub\config.toml`) and add:

```toml
[clips]
# Where Arlo's recordings are (the USB stick, or a share of it).
source = '\\router\usb\Arlo'
# Where collected copies go. Created if missing.
destination = 'D:\Arlo clips'
```

Use **single quotes** for Windows paths. In TOML, single-quoted strings
are taken literally, so the backslashes in `\\router\usb` stay as they
are. (Double-quoted strings would need every backslash doubled.)

Both folders must be set, or neither, and one may not be inside the other.

## 3. Import clips from the command line

```powershell
hmh import-clips
```

Example output:

```text
Copied 12 new clip(s), skipped 40 already collected.
```

Running it again only copies clips that are new. The exit code is `0` when
everything copied and `3` if any clip failed (each failure is listed with a
`FAILED:` line), so it can be scheduled like `hmh check`.

### How clips are sorted

Collected clips are laid out as `destination\<camera>\<YYYY-MM-DD>\<file>`:

- **Camera:** the camera ID in each clip's file name (its serial number)
  picks the camera folder, named after the camera. The names
  come from `hmh check` history, so run at least one check first. Clips that
  can't be matched go in `unknown-camera`.
- **Two cameras with the same name** (for example two called `es2`) get the
  end of their serial number added: `es2 (D3A59)` and `es2 (D00D9)`. The
  dashboard uses the same names.
- **Day:** the recording date in the file name. The hub names clips like
  `AB63367JD3A59_00000a1a_20261031_203141.mp4`: camera ID, a counter, then
  the date (`20261031`) and time (`20:31:41`). If a file name has no date,
  a folder named like `20261212` is used, and failing that the date the
  file was last modified. Copies keep the original modified time.

### How copying is kept safe

- Each clip is first copied to a file ending in `.partial`, then renamed once
  the copy is complete. An interrupted import never leaves a half-copied clip
  that looks finished, and the next import tries again.
- A clip already collected (same name and size) is skipped. A *different*
  clip with the same name gets a numbered name such as `clip-1.mp4`.

## 4. Open the GUI

```powershell
hmh web --open
```

This starts the web server and opens your browser at
<http://127.0.0.1:8080/>. Press **Ctrl+C** in the terminal to stop it.

- **Cameras** shows the latest reading for every device, the drain
  estimates and any issues. It reads the history database only; readings
  come from your scheduled `hmh check` runs.
- **Clips** shows the two folders, how many clips are on the stick, the most
  recently collected clips, and the **Import new clips** button.

Playing clips in the browser is planned for a later version. For now, open
the destination folder and play them as usual.

### Changing the address

```toml
[web]
host = "127.0.0.1"   # only this PC can open the page
port = 8080
```

By default the page is only reachable from the PC itself. Setting
`host = "0.0.0.0"` makes it reachable from other devices on your home
network. The GUI has **no sign-in**, so only do that on a network you
trust, and never forward the port on your router.

### Security measures

- Pages are only served to the address you configure (local-only by default).
- The import button only works from the GUI's own pages: a request coming
  from another website is refused.
- Pages can't be shown inside other websites, and load nothing from the
  internet (no external fonts, scripts or trackers).
