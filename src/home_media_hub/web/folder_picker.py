"""Show the standard Windows "Select Folder" window for the GUI's Browse buttons.

Why the hub opens the window, not the browser
---------------------------------------------
For privacy, a web page is never told the real location of a folder you
choose in the browser: it only gets the files' names. But the hub needs
the full path (such as ``D:\\Arlo clips``) to copy clips there. The hub
runs on the same PC as your browser, so it opens the folder window itself
using ``tkinter``, the window toolkit that comes with Python, and sends
the chosen path back to the page.

Limits
------
* The window opens on the PC running ``hmh web``. The Browse endpoint only
  answers requests from that PC, so nobody else on the network can pop up
  windows on it.
* If there's no desktop to show a window on (for example ``hmh web``
  running as a background task), :class:`PickerUnavailable` is raised and
  you can still type the path.
"""

import os


class PickerUnavailable(Exception):
    """Raised when no folder window can be shown on this PC."""


def pick_folder(initial=None, title="Select folder", tk_module=None):
    """Ask for a folder and return its path, or None if cancelled.

    :param initial: Folder to start in, if it exists.
    :param tk_module: For tests: a stand-in for the ``tkinter`` module.
    :raises PickerUnavailable: if tkinter is missing or there's no desktop.
    """
    if tk_module is None:
        try:
            import tkinter as tk_module
            import tkinter.filedialog  # noqa: F401  (loads tk_module.filedialog)
        except ImportError as exc:
            raise PickerUnavailable("This Python has no tkinter, so Browse can't "
                                    "show a folder window. Type the path instead.") from exc
    try:
        root = tk_module.Tk()
    except tk_module.TclError as exc:
        raise PickerUnavailable("No desktop to show a folder window on. "
                                "Type the path instead.") from exc
    try:
        root.withdraw()                        # No empty main window, just the dialog.
        root.attributes("-topmost", True)      # Open in front of the browser.
        start = initial if initial and os.path.isdir(initial) else None
        chosen = tk_module.filedialog.askdirectory(
            parent=root, initialdir=start, title=title, mustexist=False)
    finally:
        root.destroy()
    # Cancel gives "" (or an empty tuple on some versions).
    if not chosen:
        return None
    # tkinter answers with forward slashes ("C:/test1"); show Windows style.
    return os.path.normpath(chosen)
