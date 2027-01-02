"""Which app is in front, and bringing an app forward.

A click through ``computer`` brings the app it clicks forward and leaves it there, and keys typed
through ``computer`` then go to that app. The Authorizer reads the front app to know where keys
go, brings that app forward before keys or a click at a point when another came in front, and
brings your app back at the edges of the task (see its docstring). Only macOS can read and bring
apps forward here; elsewhere nothing is read or brought back.

In Act mode a task's app is brought forward, so you can see the agent work (in Background mode it is not), by
the name computer-use gives it (``app_shower``): macOS activates the running app through Launch Services
(``MacShow``), Windows restores and raises its window (``WindowsShow``). Neither sends a key or a click, so it
is no input of anyone's for hands_off to count. Elsewhere nothing is brought forward.

watch_and_click needs only to read which app is in front, to stop when another comes there
(``front_reader``): macOS reads it as above, Windows from the foreground window's process
(``WindowsFront``), Linux on X11 from the active window's process (``X11Front``), with nothing brought
back on either.
"""

import asyncio
import ctypes
from ctypes import wintypes
import logging
import os
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Iterable, Protocol, TypeVar, runtime_checkable

from . import driver_patches, mac_activation
from .window_app import names_of_window

log = logging.getLogger(__name__)

T = TypeVar("T")

# Each pattern reads "key"="value" lines (macOS 26 and before) and the record macOS 27 prints for -only queries.
_PID = re.compile(r'"pid"\s*=\s*(\d+)|^\s*pid = (\d+)', re.M)
_BUNDLE = re.compile(r'"LSBundlePath"\s*=\s*"([^"]+)"|^\s*bundle path="([^"]+)"', re.M)
_NAME = re.compile(r'"LSDisplayName"\s*=\s*"([^"]+)"|^"([^"]+)" ASN:', re.M)
_BUNDLE_ID = re.compile(r'"CFBundleIdentifier"\s*=\s*"([^"]+)"|^\s*bundleID="([^"]+)"', re.M)
# openSkydive's own bar: clicking it to answer a question brings it to the front, but it is
# never the app keys should go to or the one to bring back (src-tauri/tauri.conf.json).
OWN_BUNDLE_ID = "dev.thinkflowlab.openskydive"
_TIMEOUT = 2.0


def _value(match: re.Match[str] | None) -> str | None:
    return None if match is None else next(group for group in match.groups() if group is not None)


class Foreground(Protocol):
    def front(self) -> int | None:
        """The process id of the app in front, or None if that cannot be told."""

    def bring_back(self, app: int) -> bool:
        """Ask for this app to be in front again; whether the request was made."""

    def name(self, app: int) -> str | None:
        """The name the app shows, or None if that cannot be told."""


class MacForeground:
    """Reads the front app from Launch Services and brings one forward through it (``mac_activation``).

    ``NSRunningApplication activateWithOptions:`` was tried first:
    from the bridge, a background process, it returned YES and left the other app in front
    (macOS 26). Neither needs a permission: no Accessibility and no Automation.
    """

    def front(self) -> int | None:
        """The app in front; None for openSkydive's own bar, or if it cannot be read."""
        try:
            asn = _lsappinfo("front").strip()
            if not asn:
                return None
            info = _lsappinfo("info", "-only", "pid", "-only", "bundleid", asn)  # one call for both (2 before)
            pid, bundle = _value(_PID.search(info)), _value(_BUNDLE_ID.search(info))
        except (OSError, subprocess.SubprocessError):
            return None
        if bundle == OWN_BUNDLE_ID:
            return None
        return int(pid) if pid else None

    def bring_back(self, app: int) -> bool:
        try:
            asn = _lsappinfo("find", f"pid={app}").strip()
            path = _value(_BUNDLE.search(_lsappinfo("info", "-only", "bundlepath", asn))) if asn else None
            if path is None:
                return False  # it has quit, or has no bundle to open
            mac_activation.bring_back(path)
        except (OSError, subprocess.SubprocessError):
            return False
        return True

    def name(self, app: int) -> str | None:
        try:
            asn = _lsappinfo("find", f"pid={app}").strip()
            return _value(_NAME.search(_lsappinfo("info", "-only", "name", asn))) if asn else None
        except (OSError, subprocess.SubprocessError):
            return None


def _lsappinfo(*args: str) -> str:
    return subprocess.run(
        ["/usr/bin/lsappinfo", *args], capture_output=True, text=True, timeout=_TIMEOUT, check=False
    ).stdout


class WindowsFront:
    """Reads the app in front on Windows: the process of the foreground window (user32, through ctypes).

    ``GetForegroundWindow`` gives the window that has the focus (0 when none has, for instance while
    the focus is changing hands); ``GetWindowThreadProcessId`` gives the process id that owns it.
    Neither needs a permission. Nothing is brought forward here. ``user32`` is given for tests.
    """

    def __init__(self, user32=None):
        self._user32 = user32 if user32 is not None else _user32()

    def front(self) -> int | None:
        active = self.identity()
        return active[0] if active else None

    def identity(self) -> tuple[int, int] | None:
        try:
            window = self._user32.GetForegroundWindow()
            if not window:
                return None
            pid = ctypes.c_ulong(0)
            self._user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
        except (OSError, AttributeError, ValueError, TypeError):
            return None
        return (pid.value, window) if pid.value else None


def _user32():
    """Windows' user32 with the two calls' types declared, or None where there is none (macOS, Linux)."""
    import ctypes

    loader = getattr(ctypes, "WinDLL", None)
    if loader is None:
        return None
    from ctypes import wintypes

    try:
        user32 = loader("user32", use_last_error=True)
    except OSError:
        return None
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetForegroundWindow.argtypes = []
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    return user32


class X11Front:
    """Reads the app in front on Linux under X11: the process of the window the window manager says is active.

    The window manager names the active window in the root window's ``_NET_ACTIVE_WINDOW`` (EWMH), and the app
    sets its process id in that window's ``_NET_WM_PID``. Either can be missing (a window manager without EWMH,
    no window active, an app that does not set its pid): then it cannot be told, never a guess. A window whose
    ``WM_CLIENT_MACHINE`` names another machine runs there, so its pid says nothing here: also None. Nothing
    needs a permission; nothing is brought forward. ``display`` is an ``x11.Display`` (given for tests).
    """

    def __init__(self, display, host: str | None = None):
        self._x = display
        self._host = _short_host(host if host is not None else socket.gethostname())

    def front(self) -> int | None:
        try:
            active = self._x.cardinals(self._x.root, "_NET_ACTIVE_WINDOW")
            return self._pid(active[0]) if active and active[0] else None
        except (OSError, ValueError):
            return None

    def _pid(self, window: int) -> int | None:
        machine = self._x.text(window, "WM_CLIENT_MACHINE")
        if machine is not None and _short_host(machine) != self._host:
            return None
        pid = self._x.cardinals(window, "_NET_WM_PID")
        return pid[0] if pid and 0 < pid[0] < 2 ** 31 else None

    def windows(self) -> list[tuple[int, tuple[str, ...]]]:
        """The process of each open window, with what the window is called: its title and its class (``WM_CLASS``)."""
        try:
            listed = self._x.cardinals(self._x.root, "_NET_CLIENT_LIST") or []
        except (OSError, ValueError):
            return []
        found = []
        for window in listed:
            try:
                if (pid := self._pid(window)) is not None:
                    title = self._x.text(window, "_NET_WM_NAME") or self._x.text(window, "WM_NAME") or ""
                    found.append((pid, (title, *self._x.texts(window, "WM_CLASS"))))
            except (OSError, ValueError):  # it closed meanwhile
                continue
        return found


def _short_host(name: str) -> str:
    return name.split(".", 1)[0].casefold()


def x11_front(display=None) -> X11Front | None:
    """The X11 reader, or None where it cannot read: no X11 session (Wayland), no display, or a window manager
    that does not name the active window."""
    if display is None:
        from . import x11

        display = x11.open_display()
        if display is None:
            return None
    try:
        supported = display.cardinals(display.root, "_NET_SUPPORTED") or []
    except (OSError, ValueError):
        supported = []
    if not display.atom("_NET_ACTIVE_WINDOW") or display.atom("_NET_ACTIVE_WINDOW") not in supported:
        log.info("Cannot read the app in front here: the window manager does not name the active window (EWMH)")
        display.close()
        return None
    return X11Front(display)


def front_reader(platform: str | None = None, user32=None, display=None) -> Callable[[], int | None] | None:
    """What reads the app in front for watch_and_click (macOS, Windows, Linux on X11), or None where nothing can.

    Windows and Linux only read it: nothing is brought back there (``desktop_foreground`` stays None).
    """
    system = platform or sys.platform
    if system == "darwin":
        return MacForeground().front
    if system == "win32":
        user32 = user32 if user32 is not None else _user32()
        if user32 is None:
            log.info("Cannot read the app in front here: user32 could not be loaded")
            return None
        return WindowsFront(user32).front
    if system.startswith("linux"):
        reader = x11_front(display)
        return reader.front if reader is not None else None
    return None


def desktop_foreground() -> Foreground | None:
    """The front app of this desktop, or None where it cannot be brought back."""
    if sys.platform != "darwin":
        log.info("Cannot bring your app back to the front here after the agent uses the mouse and keyboard")
        return None
    return MacForeground()


# --- Bringing the app a task acts on forward, by its computer-use name ---------------------------------------------

Wanted = Callable[[], bool]
"""Whether the window is still wanted in front: no longer once the task is paused, stopped or told something new."""

Shower = Callable[[str, tuple[str, ...], Wanted], bool]
"""Bring the running app with this name (and, if known, these window titles) forward; whether it is in front."""


async def while_wanted(bring: Callable[[Wanted], T], wanted: Wanted) -> T:
    """Run ``bring`` in a thread, and tell it when it is no longer wanted, also when the caller is cancelled: the thread
    itself goes on then, and would bring the window forward after the task was stopped."""
    left = threading.Event()
    try:
        return await asyncio.to_thread(bring, lambda: not left.is_set() and wanted())
    finally:
        left.set()


@runtime_checkable
class BringsWindows(Protocol):
    """A ``Shower`` that can also bring one window to the front, by the system's handle for it (Windows)."""

    def bring(self, window: int, wanted: Wanted) -> bool: ...


_ENTRY = re.compile(r'^\s*\d+\) "((?:[^"\\]|\\.)*)" ASN:', re.M)
_ENTRY_PATH = re.compile(r'^\s*bundle path="([^"]+)"', re.M)
_ENTRY_ID = re.compile(r'^\s*bundleID="([^"]+)"', re.M)


def running_bundle(listing: str, name: str) -> str | None:
    """The bundle of the running app ``lsappinfo list`` names ``name`` (case ignored), never openSkydive's own.

    computer-use names a running app as macOS shows it, in the person's language (访达); a name the model wrote
    itself may be the bundle's own (Finder), so that is tried after."""
    wanted = name.strip().casefold()
    if not wanted:
        return None
    starts = list(_ENTRY.finditer(listing))
    apps = []
    for i, entry in enumerate(starts):
        block = listing[entry.end(): starts[i + 1].start() if i + 1 < len(starts) else len(listing)]
        bundle_id, path = _ENTRY_ID.search(block), _ENTRY_PATH.search(block)
        if 'type="Foreground"' not in block or path is None:
            continue  # a background agent has no window to show
        if bundle_id is not None and bundle_id.group(1) == OWN_BUNDLE_ID:
            continue
        apps.append((entry.group(1).casefold(), path.group(1)))
    for shown, path in apps:
        if shown == wanted:
            return path
    for _, path in apps:
        if os.path.splitext(os.path.basename(path))[0].casefold() == wanted:
            return path
    return None


class MacShow:
    """Brings a running app forward (``mac_activation``): macOS switches to the Space its window is on, shows a hidden
    app again, and a minimized window when the app shows no other. An app that is not running is not started here."""

    def __call__(self, name: str, titles: tuple[str, ...] = (), wanted: Wanted = lambda: True) -> bool:
        try:
            path = running_bundle(_lsappinfo("list"), name)
            if path is None or not wanted():
                return False
            mac_activation.bring_forward(path, wanted, mac_activation.FIRST_SCRIPT_S)
        except (OSError, subprocess.SubprocessError):
            return False
        return True  # also when no longer wanted: the app may be in front, and the caller then brings yours back


Window = tuple[int, str, str]  # the window, its title, its program's file name without .exe


def pick_window(windows: Iterable[Window], name: str, titles: tuple[str, ...] = (),
                names_of: Callable[[int], tuple[str, ...]] = lambda window: ()) -> int | None:
    """The window of the app named ``name``, front-most first: of the app itself, one with a title computer-use showed
    for it, then any; else one with such a title, else one titled just the name. The app itself is known by its program,
    or else by ``names_of`` its window, the names computer-use calls it by. A title may have changed since it was shown.
    Never one whose title only holds the name (Notes - Google Docs): None rather than a guess."""
    windows = list(windows)
    wanted = name.strip().casefold()
    if not wanted:
        return None
    shown = {title.casefold() for title in titles}
    own = [w for w in windows if w[2].casefold() == wanted] or [
        w for w in windows if wanted in (known.casefold() for known in names_of(w[0]))]
    titled = [w for w in own or windows if _as_shown(w[1]) in shown]
    found = titled or own or [w for w in windows if w[1].casefold() == wanted]
    return found[0][0] if found else None


def _as_shown(title: str) -> str:
    """A title as computer-use's app list writes it, to compare with one from there."""
    title = " ".join(title.split())
    return (title[:63] + "…" if len(title) > 64 else title).casefold()


SW_RESTORE = 9
GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_DLGMODALFRAME, WS_EX_TOPMOST, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x1, 0x8, 0x80, 0x08000000
CHROMIUM_CLASS = "Chrome_WidgetWin_"
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def _class_name(user32, window: int) -> str:
    text = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(window, text, len(text))
    return text.value


def browser_window(user32, window: int) -> int | None:
    """``window`` itself, or the browser's when it is a small one of Chrome's or Edge's, as after a new bookmark.
    None for a dialog: it waits for an answer, and the browser's window takes no input until then."""
    owner = user32.GetWindow(window, GW_OWNER)
    if not owner:
        return window
    small = user32.GetWindowLongW(window, GWL_EXSTYLE) & (WS_EX_TOOLWINDOW | WS_EX_DLGMODALFRAME) == WS_EX_TOOLWINDOW
    same_browser = (user32.GetWindowThreadProcessId(window, None) == user32.GetWindowThreadProcessId(owner, None)
                    and all(_class_name(user32, each).startswith(CHROMIUM_CLASS) for each in (window, owner)))
    takes_input = not user32.GetWindow(owner, GW_OWNER) and user32.IsWindowEnabled(owner)
    return owner if small and same_browser and takes_input else None


def instant_window(user32, window: int, cloaked: Callable[[int], bool]) -> bool:
    """Only direct shortcuts to normal windows on the current desktop. Explicit Show may still restore one."""
    return not (user32.IsIconic(window) or user32.GetWindowLongW(window, -20) & 0x80 or cloaked(window))


def window_attribute(window: int, number: int, value: wintypes.DWORD | wintypes.RECT) -> None:
    """Fill ``value`` with what the compositor says about this window."""
    query = ctypes.windll.dwmapi.DwmGetWindowAttribute
    query.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    query.restype = ctypes.c_long
    if query(window, number, ctypes.byref(value), ctypes.sizeof(value)) != 0:
        raise OSError(f"Could not read window attribute {number}")


def is_cloaked(window: int) -> bool:
    value = wintypes.DWORD()
    window_attribute(window, 14, value)  # DWMWA_CLOAKED: the window is on another desktop
    return bool(value.value)


def _helper_command(target: int, front: int) -> list[str] | None:
    if not driver_patches.offers_bring_forward():
        return None
    # End the executable itself on cancellation, without a virtual environment launcher in between.
    python = os.path.join(sys.base_prefix, "python.exe")
    return [python, "-I", "-S", str(Path(__file__).with_name("windows_activation.py")), str(target), str(front)]


def ask_a_new_process(target: int, front: int, wanted: Wanted) -> bool:
    """Let a process that has just started ask Windows, as the driver does. It is ended after ``_HELPER_SECONDS``, and
    as soon as the window is not wanted, so that it cannot bring the window forward later.

    Whether one was started. What Windows answered is not said: only the window in front tells."""
    started = False
    try:
        command = _helper_command(target, front)
        if command is None:
            log.info("The driver cannot bring a window forward for the bridge (patch 0075 is not there)")
            return False
        if not wanted():
            return False
        until = time.monotonic() + _HELPER_SECONDS
        with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
            started = True
            try:
                while (still := wanted()) and time.monotonic() < until:
                    try:
                        said, _ = process.communicate(timeout=_LOOK_SECONDS)
                    except subprocess.TimeoutExpired:
                        continue
                    log.info("A new process asked for the window: %s", said.decode("ascii", "replace").strip()[:40])
                    return True
                log.info("A new process was ended before it had asked for the window: %s",
                         "it took too long" if still else "the window is no longer wanted")
            finally:
                process.kill()  # nothing for one that has ended
    except (OSError, RuntimeError, ValueError, ImportError, subprocess.SubprocessError) as error:
        log.info("A new process could not ask for the window: %s", type(error).__name__)
    return started


_HELPER_SECONDS = 1.0
_LOOK_SECONDS = 0.01  # between two looks at the window in front and at whether it is still wanted
_SETTLE_SECONDS = 0.3  # Windows may show a granted window in front a moment after the call


class WindowsShow:
    """Restores the app's window if it is minimized and makes it the foreground window (user32, through ctypes).

    Windows lets a process that has not had the last input take the foreground only in some cases, so ``ask`` has a
    process that has just started call ``SetForegroundWindow``, with the same foreground check as the driver. The bridge
    does not try first: a call that Windows refuses can tell other programs that the window is in front before it is, and
    they are not told again once it is, so that the window's own app may go on as if it were covered. The bridge calls
    only where no process could be started; after one that was, what it did is not known, and nothing more is tried.
    Joining the input of the window in front (``AttachThreadInput``) does not do: Windows denies it for a Store app such
    as Settings or Calculator. No key or click is sent, and nothing is asked when another window came forward since, as
    the person may have gone there, or once ``wanted`` says no.
    ``windows`` lists the top-level windows, front-most first (given for tests, as the others are).
    """

    def __init__(self, user32=None, kernel32=None, windows: Callable[[], list[Window]] | None = None,
                 ask: Callable[[int, int, Wanted], bool] = ask_a_new_process,
                 names_of: Callable[[int], tuple[str, ...]] = names_of_window):
        self._user32 = user32 if user32 is not None else _user32()
        self._kernel32 = kernel32 if kernel32 is not None else _kernel32()
        self._windows = windows if windows is not None else self._listed
        self._apps = windows if windows is not None else lambda: self._enumerate(True)
        self._ask = ask
        self._names_of = names_of

    def __call__(self, name: str, titles: tuple[str, ...] = (), wanted: Wanted = lambda: True) -> bool:
        try:
            window = pick_window(self._windows(), name, titles, self._names_of)
        except (OSError, AttributeError, ValueError, TypeError):
            return False
        return window is not None and self.bring(window, wanted, dialog=True)

    def _shows_an_app(self, window: int, program: str) -> bool:
        """False for the desktop and the taskbar, which are File Explorer's too."""
        if program.casefold() != "explorer":
            return True
        kind = _class_name(self._user32, window)
        if not kind:
            raise ValueError("Explorer window class unavailable")
        return kind in {"CabinetWClass", "ExploreWClass"}

    def _in_alt_tab(self, window: int, program: str) -> bool:
        user = self._user32
        if user.GetWindowLongW(window, GWL_EXSTYLE) & (WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE) or is_cloaked(window):
            return False
        return (program.casefold() != OWN_PROGRAM and user.GetWindowTextLengthW(window) > 0
                and self._shows_an_app(window, program))

    def next_window(self) -> tuple[int, int] | None:
        """The window behind the one in front, where the order on screen is the order in which they were used."""
        user = self._user32
        try:
            order = [window for window, _, program in self._apps() if self._in_alt_tab(window, program)]
            if len(order) < 2 or order[0] != user.GetForegroundWindow():
                return None
            if any(user.GetWindowLongW(window, GWL_EXSTYLE) & WS_EX_TOPMOST for window in order):
                return None
            behind = order[1]
            return self._owned(behind) if user.IsWindowEnabled(behind) and not user.IsIconic(behind) else None
        except (OSError, ValueError):
            return None

    def title_in_front(self) -> str | None:
        """The title of the app window that the person used last: the one in front, or the one behind openSkydive's own bar."""
        user = self._user32
        try:
            listed = self._apps()
            order = [window for window, _, program in listed if self._in_alt_tab(window, program) and not user.IsIconic(window)]
            front = user.GetForegroundWindow()
            if front not in order:
                if not any(window == front and program.casefold() == OWN_PROGRAM for window, _, program in listed):
                    return None
                front = next((window for window in order if not user.GetWindowLongW(window, GWL_EXSTYLE) & WS_EX_TOPMOST), None)
            if front is None:
                return None
            text = ctypes.create_unicode_buffer(user.GetWindowTextLengthW(front) + 1)
            user.GetWindowTextW(front, text, len(text))
            return text.value or None
        except (OSError, ValueError):
            return None

    def _owned(self, window: int) -> tuple[int, int] | None:
        pid = ctypes.c_ulong(0)
        self._user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
        return (pid.value, window) if pid.value else None

    def _matches(self, name: str, window: int, program: str) -> bool:
        if program.casefold() == OWN_PROGRAM or not self._shows_an_app(window, program):
            return False
        return name == program.casefold() or any(name == alias.casefold() for alias in self._names_of(window))

    def named_window(self, name: str) -> tuple[int, int] | None:
        key = name.casefold()
        if key in {"", "applicationframehost", "openskydive"}:
            return None
        try:
            matches = [handle for handle, _, program in self._apps() if self._matches(key, handle, program)]
            if len(matches) != 1:
                return None
            window = matches[0]
            if is_cloaked(window) or not self._user32.IsWindowEnabled(window):
                return None
            return self._owned(window)
        except (OSError, ValueError):
            return None

    def active(self) -> tuple[int, int] | None:
        return WindowsFront(self._user32).identity()

    def _stands_in(self, window: int, other: int) -> bool:
        """Whether ``other`` takes input in the place of the disabled ``window``: an enabled window of its program that
        it owns, through others too. False when in doubt."""
        user = self._user32
        try:
            if user.IsWindowEnabled(window) or not user.IsWindowEnabled(other):
                return False
            owner = other
            for _ in range(8):  # a dialog of a dialog, and so on
                owner = user.GetWindow(owner, GW_OWNER)
                if not owner or owner == window:
                    break
            ours, its = self._owned(window), self._owned(other)
            return bool(owner == window and ours and its and ours[0] == its[0])
        except (OSError, AttributeError, ValueError, TypeError):
            return False

    def _takes_input(self, window: int) -> int:
        """The dialog to ask for in ``window``'s place, or ``window`` itself.

        A modal dialog disables its owner. Asked for the owner, Windows makes that the active window of its thread, even
        where it refuses to bring it forward, and a press of a button in the dialog can then be lost. Of the windows it
        owns, the one asked for is the one used last, as for Alt+Tab, not one that only lies on top."""
        user = self._user32
        try:
            dialog = user.GetLastActivePopup(window)
            if (dialog and self._stands_in(window, dialog) and user.IsWindowVisible(dialog) and not user.IsIconic(dialog)
                    and not user.GetWindowLongW(dialog, GWL_EXSTYLE) & (WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
                    and not is_cloaked(dialog)):
                return dialog
        except (OSError, AttributeError, ValueError, TypeError):
            pass
        return window

    def _restore(self, window: int, wanted: Wanted) -> bool:
        if self._user32.IsIconic(window):
            if not wanted():
                return False
            self._user32.ShowWindow(window, SW_RESTORE)
        return wanted()

    def bring(self, window: int, wanted: Wanted = lambda: True, *, dialog: bool = False) -> bool:
        """``dialog``: where one waits over the window for an answer, it comes to the front in the window's place and
        counts as it. Without it only ``window`` counts, as for a step that is sent to that window."""
        try:
            if not wanted():
                return False
            u = self._user32
            before = u.GetForegroundWindow() or 0
            if not self._restore(window, wanted):
                return False
            front = u.GetForegroundWindow() or 0
            if front == window:
                return True
            if dialog and front and self._stands_in(window, front):
                return True  # a request could make another of the app's windows the active one
            if before and front and front != before:
                log.info("Another window came forward, so the task's window stays behind")
                return False
            target = self._takes_input(window) if dialog else window  # looked at right before the request
            if not self._ask(target, front, wanted):
                if (u.GetForegroundWindow() or 0) not in (0, front) or not wanted():
                    log.info("The task's window is no longer wanted in front, or another one came: it is not asked for")
                    return False
                u.SetForegroundWindow(target)
            now = self._settled(target, front, wanted)
            if now == window:
                return target == window or bool(u.IsWindowEnabled(window))  # its dialog closed on the way
            return now == target == self._takes_input(window)  # it must still be there to be seen
        except (OSError, AttributeError, ValueError, TypeError):
            return False

    def _settled(self, window: int, front: int, wanted: Wanted) -> int:
        """The window in front, once it is ``window`` or one that is not ``front``, after a short wait, or once
        ``window`` is not wanted."""
        until = time.monotonic() + _SETTLE_SECONDS
        while (now := self._user32.GetForegroundWindow() or 0) in (0, front) and now != window:
            if time.monotonic() >= until or not wanted():
                break
            time.sleep(_LOOK_SECONDS)
        return now

    def _listed(self) -> list[Window]:
        return self._enumerate(False)

    def _enumerate(self, apps: bool) -> list[Window]:
        u, found = self._user32, []

        def each(window, _):
            try:
                if not u.IsWindowVisible(window) or u.GetWindow(window, GW_OWNER):
                    return True
                if apps:
                    program = self._program(window)
                    if not program:
                        return False
                    found.append((window, "", program))
                    return True
                length = u.GetWindowTextLengthW(window)
                if length <= 0:
                    return True
                text = ctypes.create_unicode_buffer(length + 1)
                u.GetWindowTextW(window, text, length + 1)
                found.append((window, text.value, self._program(window)))
            except (OSError, ValueError, TypeError):
                return not apps
            return True

        callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        u.EnumWindows.argtypes = [callback, wintypes.LPARAM]
        u.EnumWindows.restype = wintypes.BOOL
        if not u.EnumWindows(callback(each), wintypes.LPARAM()) and apps:
            return []
        return found

    def _program(self, window) -> str:
        import ctypes

        pid = ctypes.c_ulong(0)
        self._user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
        k = self._kernel32
        process = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not process:
            return ""
        try:
            size = ctypes.c_ulong(1024)
            path = ctypes.create_unicode_buffer(size.value)
            if not k.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size)):
                return ""
        finally:
            k.CloseHandle(process)
        stem = os.path.basename(path.value.replace("\\", "/"))
        return stem[:-4] if stem.lower().endswith(".exe") else stem


def _kernel32():
    """Windows' kernel32, or None where there is none."""
    import ctypes

    loader = getattr(ctypes, "WinDLL", None)
    if loader is None:
        return None
    try:
        return loader("kernel32", use_last_error=True)
    except OSError:
        return None


OWN_PROGRAM = "openskydive"  # openSkydive's own program on Windows, without .exe


def bar_in_front_reader(own_pid: Callable[[], int | None], platform: str | None = None) -> Callable[[], bool] | None:
    """What tells whether openSkydive itself is in front, where no app can be brought back (Windows, Linux on X11);
    None on macOS (``desktop_foreground``) and where nothing can tell (Wayland). ``own_pid``: the app's process on Linux."""
    system = platform or sys.platform
    if system == "win32":
        user32, kernel32 = _user32(), _kernel32()
        if user32 is None or kernel32 is None:
            return None
        _declare_show(user32, kernel32)
        return WindowsBarInFront(user32, kernel32)
    own = own_pid() if system.startswith("linux") else None
    front = front_reader(system) if own is not None else None
    return None if front is None else lambda: front() == own


def shortcut_window(apps_only: bool = False) -> tuple[str, str] | None:
    """The executable name for the question and the process and window for the driver. ``apps_only``: None for the
    desktop and the taskbar."""
    user32, kernel32 = _user32(), _kernel32()
    if user32 is None or kernel32 is None:
        return None
    _declare_show(user32, kernel32)
    front = WindowsFront(user32)
    active = front.identity()
    if not active:
        return None
    pid, window = active
    try:
        show = WindowsShow(user32, kernel32, lambda: [])
        program = show._program(window)
        if apps_only and not show._shows_an_app(window, program):
            return None
    except (OSError, ValueError):
        return None
    if not program or program.casefold() == OWN_PROGRAM or front.identity() != active:
        return None
    return program, f"{pid}:{window}"


class WindowsBarInFront:
    """Whether the window in front on Windows is one of openSkydive's own. False when it cannot be read."""

    def __init__(self, user32, kernel32):
        self._user32 = user32
        self._program = WindowsShow(user32, kernel32, lambda: [])._program

    def __call__(self) -> bool:
        try:
            window = self._user32.GetForegroundWindow()
            return bool(window) and self._program(window).casefold() == OWN_PROGRAM
        except (OSError, AttributeError, ValueError, TypeError):
            return False


def app_shower(platform: str | None = None) -> Shower | None:
    """What brings a task's app forward here (macOS, Windows), or None where nothing can."""
    system = platform or sys.platform
    if system == "darwin":
        return MacShow()
    if system == "win32":
        user32, kernel32 = _user32(), _kernel32()
        if user32 is None or kernel32 is None:
            log.info("Cannot bring a task's app forward here: user32 could not be loaded")
            return None
        _declare_show(user32, kernel32)
        return WindowsShow(user32, kernel32)
    log.info("Cannot bring a task's app forward on this desktop")
    return None


def _declare_show(user32, kernel32) -> None:
    """The types of the calls ``WindowsShow`` makes, so a window handle passes whole on 64-bit Windows."""
    import ctypes
    from ctypes import wintypes

    for call, restype, argtypes in (
        ("GetWindowLongW", wintypes.LONG, [wintypes.HWND, ctypes.c_int]),
        ("GetClassNameW", ctypes.c_int, [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]),
        ("IsWindowEnabled", wintypes.BOOL, [wintypes.HWND]),
        ("IsIconic", wintypes.BOOL, [wintypes.HWND]),
        ("ShowWindow", wintypes.BOOL, [wintypes.HWND, ctypes.c_int]),
        ("SetForegroundWindow", wintypes.BOOL, [wintypes.HWND]),
        ("IsWindowVisible", wintypes.BOOL, [wintypes.HWND]),
        ("GetWindow", wintypes.HWND, [wintypes.HWND, ctypes.c_uint]),
        ("GetLastActivePopup", wintypes.HWND, [wintypes.HWND]),
        ("GetWindowTextLengthW", ctypes.c_int, [wintypes.HWND]),
        ("GetWindowTextW", ctypes.c_int, [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]),
    ):
        getattr(user32, call).restype = restype
        getattr(user32, call).argtypes = argtypes
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                    ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


def title_in_front() -> str | None:
    """As ``WindowsShow.title_in_front``; None on the other systems, where it is not read."""
    if sys.platform != "win32" or (user32 := _user32()) is None or (kernel32 := _kernel32()) is None:
        return None
    return WindowsShow(user32, kernel32).title_in_front()
