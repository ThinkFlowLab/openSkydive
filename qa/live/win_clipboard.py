"""The Windows clipboard by format, and a held key, for the live tests on Windows."""

import ctypes
import time
from collections.abc import Iterator
from contextlib import contextmanager

MOVEABLE = 2
TEXT = "text"
CF_UNICODETEXT = 13
NOT_KEPT = "ExcludeClipboardContentFromMonitorProcessing"  # with this, Windows leaves the text out of the history and the cloud
OPENS_WITHIN_TRIES = 100
F24, KEY_UP = 0x87, 2
MESSAGES_ONLY = -3  # the parent of a window that is never shown


def text(words: str) -> bytes:
    return (words + "\0").encode("utf-16-le")


class Clipboard:
    def __init__(self, user32, kernel32) -> None:
        self._user32, self._kernel32 = user32, kernel32

    def _number(self, name: str) -> int:
        return CF_UNICODETEXT if name == TEXT else self._user32.RegisterClipboardFormatW(name)

    @contextmanager
    def _open(self) -> Iterator[None]:
        """With a window of its own: without one, Windows can give the clipboard to a second program meanwhile."""
        window = self._user32.CreateWindowExW(0, "Static", None, 0, 0, 0, 0, 0, MESSAGES_ONLY, None, None, None)
        try:
            for _ in range(OPENS_WITHIN_TRIES):
                if window and self._user32.OpenClipboard(window):
                    break
                time.sleep(0.01)
            else:
                raise OSError("another program keeps the clipboard open")
            try:
                yield
            finally:
                self._user32.CloseClipboard()
        finally:
            self._user32.DestroyWindow(window)

    def put(self, contents: dict[str, bytes]) -> None:
        with self._open():
            if not self._user32.EmptyClipboard():
                raise OSError("the clipboard could not be emptied")
            for name, data in contents.items():
                memory = self._kernel32.GlobalAlloc(MOVEABLE, len(data))
                ctypes.memmove(self._kernel32.GlobalLock(memory), data, len(data))
                self._kernel32.GlobalUnlock(memory)
                if not self._user32.SetClipboardData(self._number(name), memory):
                    raise OSError(f"the clipboard did not take {name!r}")

    def take(self, names: tuple[str, ...]) -> dict[str, bytes]:
        """What is there of these formats."""
        with self._open():
            found = {}
            for name in names:
                if memory := self._user32.GetClipboardData(self._number(name)):
                    size = self._kernel32.GlobalSize(memory)
                    found[name] = ctypes.string_at(self._kernel32.GlobalLock(memory), size)
                    self._kernel32.GlobalUnlock(memory)
            return found

    def count(self) -> int:
        """Goes up with each change of the clipboard."""
        return self._user32.GetClipboardSequenceNumber()


def of_windows() -> Clipboard:
    user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    for library, name, result, *arguments in (
        (user32, "CreateWindowExW", ctypes.c_void_p, ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint, *[ctypes.c_int] * 4,
         *[ctypes.c_void_p] * 4), (user32, "DestroyWindow", ctypes.c_int, ctypes.c_void_p),
        (user32, "OpenClipboard", ctypes.c_int, ctypes.c_void_p), (user32, "GetClipboardData", ctypes.c_void_p, ctypes.c_uint),
        (user32, "SetClipboardData", ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p),
        (user32, "RegisterClipboardFormatW", ctypes.c_uint, ctypes.c_wchar_p),
        (kernel32, "GlobalAlloc", ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t), (kernel32, "GlobalLock", ctypes.c_void_p, ctypes.c_void_p),
        (kernel32, "GlobalUnlock", ctypes.c_int, ctypes.c_void_p), (kernel32, "GlobalSize", ctypes.c_size_t, ctypes.c_void_p),
    ):
        function = getattr(library, name)
        function.restype, function.argtypes = result, arguments
    return Clipboard(user32, kernel32)


@contextmanager
def held_key() -> Iterator[None]:
    """F24 is down, a key that means nothing to a page."""
    press = ctypes.WinDLL("user32").keybd_event
    press(F24, 0, 0, 0)
    time.sleep(0.05)
    try:
        yield
    finally:
        press(F24, 0, KEY_UP, 0)
