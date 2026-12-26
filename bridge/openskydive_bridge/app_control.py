"""Showing, hiding and closing one running app through the system. Each says whether it can be seen to have worked."""

import os
import sys
import time
from collections.abc import Callable
from typing import NamedTuple, Protocol

from .desk_windows import DeskWindows, Win, desk_windows
from .foreground import MacForeground, MacShow
from .instant import _mac_front_window
from .mac_apps import MacApps, RunningApplications

SHOWS_WITHIN_S = 3.0
_FRAME_HOST = "applicationframehost"  # one process has the windows of every Store app


class App(NamedTuple):
    """An app as the driver lists it."""

    name: str
    names: tuple[str, ...]  # the others it has
    running: bool
    windows: int
    identity: str  # its bundle's on macOS
    titles: tuple[str, ...]  # of some of its windows, long ones cut with "…"


class AppControl(Protocol):
    """``None``: it is not sure which running app is meant, and nothing was done."""

    def show(self, app: App) -> bool | None: ...
    def hide(self, app: App) -> bool | None: ...
    def close(self, app: App) -> bool | None: ...


def _seen(so: Callable[[], bool]) -> bool:
    until = time.monotonic() + SHOWS_WITHIN_S
    while not so():
        if time.monotonic() > until:
            return False
        time.sleep(0.05)
    return True


class OnMac:
    def __init__(self, apps: MacApps) -> None:
        self._apps = apps

    def _process(self, app: App) -> int | None:
        found = self._apps.running(app.identity) if app.identity else []
        return found[0] if len(found) == 1 else None

    def show(self, app: App) -> bool | None:
        if (pid := self._process(app)) is None or not MacShow()(app.name):
            return None
        return _seen(lambda: MacForeground().front() == pid)

    def hide(self, app: App) -> bool | None:
        if (pid := self._process(app)) is None:
            return None
        self._apps.hide(pid)
        return _seen(lambda: _mac_front_window(pid) is None)

    def close(self, app: App) -> bool | None:
        if (pid := self._process(app)) is None:
            return None
        self._apps.quit(pid)
        return _seen(lambda: not _alive(pid))


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


class ByWindows:
    """Windows and Linux: an app is the windows of its process."""

    def __init__(self, windows: DeskWindows) -> None:
        self._windows = windows

    def _of(self, app: App) -> list[Win]:
        """All windows of the one process that has a window with a title of the app's."""
        every = self._windows.open()
        titled = [win for win in every if any(_same_title(shown, win.title) for shown in app.titles)]
        if len({win.pid for win in titled}) != 1 or not titled[0].pid:
            return []
        return titled if titled[0].program.casefold() == _FRAME_HOST else [win for win in every if win.pid == titled[0].pid]

    def show(self, app: App) -> bool | None:
        if not (wins := self._of(app)):
            return None
        chosen = next((win for win in wins if not self._windows.is_minimised(win.id)), wins[0])
        self._windows.activate(chosen)
        return _seen(lambda: self._windows.front() in {win.id for win in wins})

    def hide(self, app: App) -> bool | None:
        if not (wins := self._of(app)):
            return None
        for win in wins:
            self._windows.minimise(win)
        return _seen(lambda: all(self._windows.is_minimised(win.id) for win in wins))

    def close(self, app: App) -> bool | None:
        if not (wins := self._of(app)):
            return None
        for win in wins:
            self._windows.close(win)
        return _seen(lambda: not {win.id for win in wins} & {win.id for win in self._windows.open()})


def _same_title(shown: str, title: str) -> bool:
    title = " ".join(title.split())
    return title.startswith(shown[:-1]) if shown.endswith("…") else title == shown


def app_control() -> AppControl | None:
    """What this desktop can do with an app, or None where it can do nothing (Wayland)."""
    if sys.platform == "darwin":
        return OnMac(RunningApplications())
    windows = desk_windows(sys.platform)
    return ByWindows(windows) if windows is not None else None
