"""qa/live/win_clipboard.py with made-up Windows libraries whose memory is real."""

import ctypes
from types import SimpleNamespace

import pytest

from tests import live_path  # noqa: F401 - makes qa/live importable
import win_clipboard
from win_clipboard import TEXT, Clipboard, held_key, of_windows, text


class Windows:
    def __init__(self, busy: int = 0) -> None:
        self.busy, self.tries, self.opened, self.data, self.memory, self.refuses, self.windows, self.empties = busy, 0, 0, {}, {}, False, 0, 1

    def CreateWindowExW(self, *arguments):  # noqa: N802 - Windows' own names
        assert arguments == (0, "Static", None, 0, 0, 0, 0, 0, -3, None, None, None)
        self.windows += 1
        return 77

    def DestroyWindow(self, window):  # noqa: N802
        assert (window, self.opened) == (77, 0)
        self.windows -= 1

    def OpenClipboard(self, owner):  # noqa: N802
        assert owner == 77
        self.tries += 1
        if self.tries <= self.busy:
            return 0
        self.opened += 1
        return 1

    def CloseClipboard(self):  # noqa: N802
        self.opened -= 1

    def EmptyClipboard(self):  # noqa: N802
        self.data = {}
        return self.empties

    def RegisterClipboardFormatW(self, name):  # noqa: N802
        return 0xC000 + len(name)

    def SetClipboardData(self, number, memory):  # noqa: N802
        assert self.opened == 1
        if self.refuses:
            return None
        self.data[number] = memory
        return memory

    def GetClipboardData(self, number):  # noqa: N802
        assert self.opened == 1
        return self.data.get(number)

    def GetClipboardSequenceNumber(self):  # noqa: N802
        return 41

    def GlobalAlloc(self, flags, size):  # noqa: N802
        assert flags == 2  # GMEM_MOVEABLE, which the clipboard needs
        self.memory[len(self.memory) + 1] = ctypes.create_string_buffer(size)
        return len(self.memory)

    def GlobalLock(self, memory):  # noqa: N802
        return ctypes.addressof(self.memory[memory])

    def GlobalUnlock(self, memory):  # noqa: N802
        return 0

    def GlobalSize(self, memory):  # noqa: N802
        return len(self.memory[memory])


def test_every_format_comes_back():
    windows = Windows(busy=3)
    clipboard = Clipboard(windows, windows)
    clipboard.put({TEXT: text("a\u4f60"), "HTML Format": b"<b>\0"})
    assert set(windows.data) == {13, 0xC000 + 11} and windows.opened == 0
    assert clipboard.take((TEXT, "HTML Format", "none")) == {TEXT: b"a\0\x60\x4f\0\0", "HTML Format": b"<b>\0"}
    assert (windows.opened, windows.windows) == (0, 0) and clipboard.count() == 41


def test_content_that_windows_does_not_take_is_an_error():
    windows = Windows()
    windows.refuses = True
    with pytest.raises(OSError, match="did not take 'HTML Format'"):
        Clipboard(windows, windows).put({"HTML Format": b"x"})
    windows.empties = 0
    with pytest.raises(OSError, match="not be emptied"):
        Clipboard(windows, windows).put({})
    assert (windows.opened, windows.windows) == (0, 0)


def test_a_clipboard_that_stays_busy_is_an_error(monkeypatch):
    waited = []
    monkeypatch.setattr(win_clipboard.time, "sleep", waited.append)
    windows = Windows(busy=1000)
    with pytest.raises(OSError, match="keeps the clipboard open"):
        Clipboard(windows, windows).put({})
    assert waited == [0.01] * 100 and windows.windows == 0


def test_windows_libraries_get_their_types(monkeypatch):
    libraries = {}

    def library(name):
        made = SimpleNamespace(**{each: SimpleNamespace() for each in dir(Windows) if each[0].isupper()})
        return libraries.setdefault(name, made)

    monkeypatch.setattr(ctypes, "WinDLL", library, raising=False)
    assert isinstance(of_windows(), Clipboard)
    assert libraries["kernel32"].GlobalLock.restype is ctypes.c_void_p and libraries["user32"].GetClipboardData.argtypes == [ctypes.c_uint]


def test_the_held_key_goes_up_again_also_after_an_error(monkeypatch):
    presses = []
    monkeypatch.setattr(ctypes, "WinDLL", lambda name: SimpleNamespace(keybd_event=lambda *key: presses.append(key)), raising=False)
    with pytest.raises(ValueError), held_key():
        assert presses == [(0x87, 0, 0, 0)]
        raise ValueError
    assert presses[1:] == [(0x87, 0, 2, 0)]
