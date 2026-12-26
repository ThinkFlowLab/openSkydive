"""The open windows of every app on Windows and Linux (X11), and what the system itself does with one: raise, minimise, close.

No key and no click is sent. Closing asks the app, as its close button does, so it can still ask about unsaved work."""

import ctypes
from typing import NamedTuple, Protocol

from . import x11
from .foreground import X11Front, WindowsShow, _declare_show, _kernel32, _user32, is_cloaked

WM_CLOSE, SW_MINIMIZE = 0x0010, 6
_BY_THE_PERSON = 2  # EWMH: the request comes from the person and not from an app of its own accord
_ICONIC = 3


class Win(NamedTuple):
    id: int
    pid: int
    title: str
    program: str


class DeskWindows(Protocol):
    def open(self) -> list[Win]: ...
    def front(self) -> int | None: ...
    def is_minimised(self, window: int) -> bool: ...
    def activate(self, window: Win) -> None: ...
    def minimise(self, window: Win) -> None: ...
    def close(self, window: Win) -> None: ...


class Win32Windows:
    def __init__(self, user32: ctypes.CDLL, kernel32: ctypes.CDLL) -> None:
        self._user32, self._kernel32 = user32, kernel32
        user32.ShowWindowAsync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]

    def open(self) -> list[Win]:
        found = []
        for window, title, program in WindowsShow(self._user32, self._kernel32)._listed():
            pid = ctypes.c_ulong(0)
            self._user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
            if not is_cloaked(window):
                found.append(Win(window, pid.value, title, program))
        return found

    def front(self) -> int | None:
        return self._user32.GetForegroundWindow() or None

    def is_minimised(self, window: int) -> bool:
        return bool(self._user32.IsIconic(window))

    def activate(self, window: Win) -> None:
        WindowsShow(self._user32, self._kernel32, lambda: [(window.id, window.title, window.program)])(window.program)

    def minimise(self, window: Win) -> None:
        self._user32.ShowWindowAsync(window.id, SW_MINIMIZE)

    def close(self, window: Win) -> None:
        self._user32.PostMessageW(window.id, WM_CLOSE, 0, 0)


class X11Windows:
    """Through the window manager (EWMH), which is asked as a taskbar asks it."""

    def __init__(self, display: x11.Display) -> None:
        self._x, self._reader = display, X11Front(display)

    def open(self) -> list[Win]:
        found = []
        for window in self._x.cardinals(self._x.root, "_NET_CLIENT_LIST") or []:
            try:
                title = self._x.text(window, "_NET_WM_NAME") or self._x.text(window, "WM_NAME") or ""
                program = (self._x.texts(window, "WM_CLASS") or [""])[-1]
                found.append(Win(window, self._reader._pid(window) or 0, title, program))
            except (OSError, ValueError):  # it closed meanwhile
                continue
        return found

    def front(self) -> int | None:
        return (self._x.cardinals(self._x.root, "_NET_ACTIVE_WINDOW") or [0])[0] or None

    def is_minimised(self, window: int) -> bool:
        return (self._x.cardinals(window, "WM_STATE") or [0])[0] == _ICONIC

    def activate(self, window: Win) -> None:
        self._x.request(window.id, "_NET_ACTIVE_WINDOW", _BY_THE_PERSON)

    def minimise(self, window: Win) -> None:
        self._x.iconify(window.id)

    def close(self, window: Win) -> None:
        self._x.request(window.id, "_NET_CLOSE_WINDOW", 0, _BY_THE_PERSON)


def desk_windows(platform: str) -> DeskWindows | None:
    """This desktop's windows, or None where they cannot be reached (macOS, which has apps for this, and Wayland)."""
    if platform == "win32":
        user32, kernel32 = _user32(), _kernel32()
        if user32 is None or kernel32 is None:
            return None
        _declare_show(user32, kernel32)
        return Win32Windows(user32, kernel32)
    display = x11.open_display() if platform.startswith("linux") else None
    return X11Windows(display) if display is not None else None
