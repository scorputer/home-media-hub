"""Tests for the Browse buttons' folder window, using a stand-in for tkinter.

No real window is ever opened: CI machines have no desktop.
"""

import os

import pytest

from home_media_hub.web.folder_picker import PickerUnavailable, pick_folder


class FakeTclError(Exception):
    pass


def fake_tk(answer="C:/test1", fail_to_start=False):
    """A tiny stand-in for the tkinter module that records how it was used."""
    calls = {}

    class Root:
        def withdraw(self):
            calls["withdrawn"] = True

        def attributes(self, name, value):
            calls[name] = value

        def destroy(self):
            calls["destroyed"] = True

    class FileDialog:
        @staticmethod
        def askdirectory(**options):
            calls["options"] = options
            return answer

    class Module:
        TclError = FakeTclError
        filedialog = FileDialog

        @staticmethod
        def Tk():
            if fail_to_start:
                raise FakeTclError("no display name and no $DISPLAY")
            return Root()

    return Module, calls


def test_chosen_folder_is_returned_in_windows_style():
    module, calls = fake_tk(answer="C:/test1/clips")
    assert pick_folder(tk_module=module) == os.path.normpath("C:/test1/clips")
    # The window opens in front, with no empty main window, and is cleaned up.
    assert calls["withdrawn"] and calls["-topmost"] is True and calls["destroyed"]


@pytest.mark.parametrize("cancelled", ["", ()])
def test_cancel_returns_none(cancelled):
    module, calls = fake_tk(answer=cancelled)
    assert pick_folder(tk_module=module) is None
    assert calls["destroyed"]


def test_starts_in_the_current_folder_if_it_exists(tmp_path):
    module, calls = fake_tk()
    pick_folder(initial=str(tmp_path), title="Pick one", tk_module=module)
    assert calls["options"]["initialdir"] == str(tmp_path)
    assert calls["options"]["title"] == "Pick one"


def test_missing_start_folder_is_ignored(tmp_path):
    module, calls = fake_tk()
    pick_folder(initial=str(tmp_path / "gone"), tk_module=module)
    assert calls["options"]["initialdir"] is None


def test_no_desktop_is_explained():
    module, _ = fake_tk(fail_to_start=True)
    with pytest.raises(PickerUnavailable, match="No desktop"):
        pick_folder(tk_module=module)


def test_missing_tkinter_is_explained(monkeypatch):
    import builtins
    real_import = builtins.__import__

    def no_tkinter(name, *args, **kwargs):
        if name.startswith("tkinter"):
            raise ImportError("No module named 'tkinter'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_tkinter)
    with pytest.raises(PickerUnavailable, match="no tkinter"):
        pick_folder()
