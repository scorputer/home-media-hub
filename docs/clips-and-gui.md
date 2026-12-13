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

## 2. Choose the repo folder

The *repo* is the folder your clips are copied into and searched in. The
easiest way to set it is in the GUI: run `hmh web --open`, open **Clips**,
and press **Choose repo folder** (or **Change**, next to the current repo).
Type or paste a full path such as `D:\Arlo clips`, or press **Browse…**
to pick the folder in the usual Windows folder window, then press
**Save**:

- the folder is created if it doesn't exist;
- it is saved in your config file, changing only the `repo =` line, so
  your comments and other settings stay as they are;
- the Clips page switches to it straight away.

Changing the repo doesn't move any clips: the app simply copies to, and
searches, the new folder from then on.

You can also set it, and optionally a default folder to import from, in
the `[clips]` section of your config file
(`notepad $HOME\.home-media-hub\config.toml`):

```toml
[clips]
# The clip repo: one flat folder that all clips are copied into.
repo = 'D:\Arlo clips'
# Optional: the folder the import suggests (and hmh import-clips reads).
stick = '\\router\usb\Arlo'
```

Use **single quotes** for Windows paths. In TOML, single-quoted strings
are taken literally, so the backslashes in `\\router\usb` stay as they
are. (Double-quoted strings would need every backslash doubled.)

The stick folder needs a repo, and neither may be inside the other.

## 3. Import clips

### From the GUI

1. Press **Import new clips**. A dialog box asks for the folder to import
   from, already filled in with your `stick` folder if you set one.
   Change it to any folder the clips are in, for example where you moved
   them. Pasting a path copied with File Explorer's *Copy as path* works:
   the quotes are removed for you. Or press **Browse…** to pick the
   folder in a Windows folder window.
2. Press **Scan folder** (or Enter). The folder and all its sub-folders are
   searched, and the dialog reports what it found, for example
   *Found 2,813 videos: 2,812 new, 1 already in the repo.* Nothing is
   copied yet.
3. Press **Import 2,812 clips**. A progress bar shows
   *Copying 120 of 2,812 clips…* and the file being copied. You can close
   the dialog while it runs: the import carries on, and reopening the
   dialog shows its progress.
4. When it finishes, the dialog reports how many clips were copied and
   lists any that failed. Press **Close** to refresh the clip list.

Only one import runs at a time.

### From the command line

```powershell
hmh import-clips
```

reads your `stick` folder, or use `--from` for any other folder:

```powershell
hmh import-clips --from 'E:\Old Arlo backup'
```

Example output:

```text
Found 2813 video(s) in \\router\usb\Arlo: 2812 new, 1 already in the repo.
  copied 100 of 2812...
  copied 200 of 2812...
  ...
Copied 2812 new clip(s) to the repo, skipped 1 already there.
```

Either way, every clip is copied into the repo **with its original
name**, all side by side: no sub-folders. Because each name holds the
camera and the recording time, nothing is lost by flattening.

Running it again only copies clips that are new. The command's exit code
is `0` when everything copied and `3` if any clip failed (each failure is
listed with a `FAILED:` line), so it can be scheduled like `hmh check`.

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
- **Clips** shows the repo folder and its clip count (with **Change**),
  the **Import new clips** button, the search, and the player.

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

### The Browse… button

A web page can't see your folders, so **Browse…** asks the hub to open
the Windows folder window on the PC that runs `hmh web`. It can open
behind the browser: if nothing seems to happen, look on the taskbar.
The button only works when the page is opened on that PC itself; from
another device it says so, and you type the path instead.

### Security measures

- Pages are only served to the address you configure (local-only by default).
- The Import, Change and Browse buttons only work from the GUI's own
  pages: a request coming from another website is refused.
- Browse only opens a folder window for requests from the PC itself.
- The page's only script is loaded from the GUI itself; scripts written into
  pages, or from anywhere else, are blocked by the browser.
- Pages can't be shown inside other websites, and load nothing from the
  internet (no external fonts, scripts or trackers).
