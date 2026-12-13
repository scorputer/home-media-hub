# Clips and the browser GUI: setup guide

This guide covers two things added in 0.3.0:

- **The clip repo:** copying the MP4 recordings from the SmartHub's USB
  stick into one flat folder of your choice, the *repo*.
- **The browser GUI:** a small web page, served by your own PC, showing
  camera health and letting you search the repo by camera and date/time and
  watch clips, with an "Import new clips" button.

Neither one talks to Arlo. Clips are read from the USB stick through a
network share (or any folder), never from Arlo's cloud.

## 1. Find the stick's `Arlo` folder

The SmartHub keeps its recordings in an `Arlo` folder on the stick, split
into numbered folders: `000000`, `000001`, `000002` and so on. Each file
name says which camera recorded the clip and when:

```text
AB63367JD3A59_00000a1a_20261031_203141.mp4
^ camera ID   ^ counter ^ date   ^ time (20:31:41)
  (serial)
```

The importer reads from an ordinary folder, so the stick can be reached
however suits you:

- **Router USB share:** the stick is plugged into the router's USB port and
  shared on the network, for example `\\router\usb\Arlo`.
- **Stick plugged into the PC:** for example `E:\Arlo`.
- **A test folder** with a few clips copied into it, for example `C:\test1`.

Open the folder in File Explorer first and check you can play a clip.

> **Read-only, always.** The importer only reads from the stick: it never
> moves, renames or deletes anything there. If you move the stick between
> the SmartHub and the router, use **Safely eject** (in the Arlo app or the
> router's settings) before unplugging it, so the file system isn't damaged.

## 2. Add the `[clips]` section to your config

Open your config file (`notepad $HOME\.home-media-hub\config.toml`) and add:

```toml
[clips]
# The stick's Arlo folder (the importer looks in all its numbered folders).
stick = '\\router\usb\Arlo'
# The clip repo: one flat folder that all clips are copied into.
repo = 'D:\Arlo clips'
```

Use **single quotes** for Windows paths. In TOML, single-quoted strings
are taken literally, so the backslashes in `\\router\usb` stay as they
are. (Double-quoted strings would need every backslash doubled.)

Both folders must be set, or neither, and one may not be inside the other.

## 3. Import clips

From the GUI, press **Import new clips**, or from the command line:

```powershell
hmh import-clips
```

Example output:

```text
Copied 12 new clip(s) to the repo, skipped 40 already there.
```

Every clip from every numbered folder is copied into the repo **with its
original name**, all side by side: no sub-folders. Because each name holds
the camera and the recording time, nothing is lost by flattening.

Running it again only copies clips that are new. The exit code is `0` when
everything copied and `3` if any clip failed (each failure is listed with a
`FAILED:` line), so it can be scheduled like `hmh check`.

### How copying is kept safe

- Each clip is first copied to a file ending in `.partial`, then renamed once
  the copy is complete. An interrupted import never leaves a half-copied clip
  that looks finished, and the next import tries again.
- A clip already in the repo (same name and size) is skipped. A *different*
  clip with the same name is kept too, as `<name>-1.mp4`.
- Copies keep the original file's modified time.

## 4. Open the GUI, search and play

```powershell
hmh web --open
```

This starts the web server and opens your browser at
<http://127.0.0.1:8080/>. Press **Ctrl+C** in the terminal to stop it.

- **Cameras** shows the latest reading for every device, the drain
  estimates and any issues. It reads the history database only; readings
  come from your scheduled `hmh check` runs.
- **Clips** shows the stick and repo folders with their clip counts, the
  **Import new clips** button, the search, and the player.

### Searching the repo

- **Camera:** *All cameras*, or one camera from the list. The list holds
  every camera that has clips in the repo, by name. Names come from
  `hmh check` history, so run at least one check first; until then a camera
  is listed by its ID. Two cameras with the same name get the end of their
  ID added, e.g. `es2 (D3A59)` and `es2 (D00D9)`, as on the Cameras page.
- **From / To:** an optional date and time range. Either can be left empty.
  *To* includes the whole minute, so "To 20:31" finds a clip from 20:31:41.

Results are listed newest first, up to 500 at a time (the total found is
always shown). The search is part of the page address, so you can bookmark
one, for example the last week of a single camera.

The recording time comes from the file name, exactly as the hub wrote it.
A clip whose name doesn't follow the hub's pattern (for example one you
renamed) is listed as *Unknown camera* with its file's modified time,
marked with `*`.

The GUI reads the repo folder each time the page loads, so its list always
matches what is in the folder: there is no separate database to update.

### Playing clips

Every result has a **▶ Play** link. The clip plays above the results in
the browser's own video player, so you can pause, scrub to any point, go
full screen or change the volume as usual. The row being played is
highlighted.

**← Older** and **Newer →** step through the clips your search found,
without going back to the list, like moving along a timeline: earlier
clips to the left, later ones to the right. For example, search one camera
for one evening, play the earliest clip, then press **Newer →** to watch
the evening clip by clip.

Playback streams the file from the repo on your PC: nothing is uploaded
anywhere, and only clips inside the repo folder can be played.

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
