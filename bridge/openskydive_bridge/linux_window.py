"""Ask the window manager on X11 to size the window in front or to bring the next one forward (EWMH)."""

import socket
from collections.abc import Callable
from dataclasses import dataclass

from . import app_switch, foreground, instant, x11
from .computer_media import settled

_USER = 2  # the request comes from the person, so the window manager does not hold it back
_ICONIC = 3
_EVERY_DESKTOP = 0xFFFFFFFF
_NORMAL = "_NET_WM_WINDOW_TYPE_NORMAL"
_MAXIMIZED = ("_NET_WM_STATE_MAXIMIZED_VERT", "_NET_WM_STATE_MAXIMIZED_HORZ")
_FULL, _HIDDEN = ("_NET_WM_STATE_FULLSCREEN",), ("_NET_WM_STATE_HIDDEN",)


@dataclass(frozen=True)
class Change:
    states: tuple[str, ...]
    on: bool
    actions: tuple[str, ...]  # what the window has to allow
    never_in: tuple[str, ...]  # a full screen window stays full screen, whatever its normal size


_MAXIMIZES = ("_NET_WM_ACTION_MAXIMIZE_VERT", "_NET_WM_ACTION_MAXIMIZE_HORZ")
_CHANGES = {
    "maximize": Change(_MAXIMIZED, True, _MAXIMIZES, _FULL),
    "restore": Change(_MAXIMIZED, False, _MAXIMIZES, _FULL),
    "fullScreen": Change(_FULL, True, ("_NET_WM_ACTION_FULLSCREEN",), ()),
    "leaveFullScreen": Change(_FULL, False, ("_NET_WM_ACTION_FULLSCREEN",), ()),
    "minimize": Change(_HIDDEN, True, ("_NET_WM_ACTION_MINIMIZE",), ()),
}
Window = tuple[int, int]  # the window and its process


def _has(display: x11.Display, window: int, name: str, atoms: tuple[str, ...]) -> list[bool]:
    listed = display.cardinals(window, name) or []
    return [display.atom(atom) in listed for atom in atoms]


def _reached(display: x11.Display, window: int, change: Change) -> bool:
    has = _has(display, window, "_NET_WM_STATE", change.states)
    return all(has) if change.on else not any(has)


def _open_to(display: x11.Display, window: int, change: Change) -> bool:
    return (all(_has(display, window, "_NET_WM_ALLOWED_ACTIONS", change.actions))
            and not any(_has(display, window, "_NET_WM_STATE", change.never_in)))


def _ordinary(display: x11.Display, window: int) -> bool:
    kinds = display.cardinals(window, "_NET_WM_WINDOW_TYPE")
    return not display.cardinals(window, "WM_TRANSIENT_FOR") and (not kinds or display.atom(_NORMAL) in kinds)


def _front(display: x11.Display) -> Window | None:
    target = instant.X11Reader(display, foreground._short_host(socket.gethostname())).settled()
    if target is None or target.x11_pid is None or not _ordinary(display, int(target.window)):
        return None
    return int(target.window), target.x11_pid


def _sizes(display: x11.Display, change: Change, there: bool) -> app_switch.Switch | None:
    front = _front(display)
    if front is None or not _open_to(display, front[0], change):
        return None
    if _reached(display, front[0], change) != there:
        return None

    def apply(allowed: Callable[[], bool]) -> bool:
        with x11.opened() as display:
            if not allowed() or _front(display) != front or not _open_to(display, front[0], change) or not allowed():
                return False
            if there:
                return _reached(display, front[0], change)
            _ask(display, front[0], change)
            return settled(lambda: _reached(display, front[0], change))

    return apply


def _ask(display: x11.Display, window: int, change: Change) -> None:
    if change.states == _HIDDEN:
        display.ask(window, "WM_CHANGE_STATE", (_ICONIC,))
        return
    first, *second = map(display.atom, change.states)
    display.ask(window, "_NET_WM_STATE", (int(change.on), first, second[0] if second else 0, _USER))


def _passed_over(display: x11.Display, window: int, desktops: list[int]) -> bool:
    """A minimized window, one on another desktop, a panel and openSkydive's own."""
    away = (display.cardinals(window, "_NET_WM_DESKTOP") or [_EVERY_DESKTOP])[0] not in desktops
    return away or any(_has(display, window, "_NET_WM_STATE", (*_HIDDEN, "_NET_WM_STATE_SKIP_TASKBAR"))) or _is_ours(display, window)


def _unclear(display: x11.Display, window: int) -> bool:
    """A window kept above the others hides the order of use, and a dialog belongs to another window."""
    return any(_has(display, window, "_NET_WM_STATE", ("_NET_WM_STATE_ABOVE",))) or not _ordinary(display, window)


def _behind(display: x11.Display) -> Window | None:
    """The window under the one in front."""
    desktops = [*(display.cardinals(display.root, "_NET_CURRENT_DESKTOP") or []), _EVERY_DESKTOP]
    listed = display.cardinals(display.root, "_NET_CLIENT_LIST_STACKING") or []
    order = [window for window in reversed(listed) if not _passed_over(display, window, desktops)]
    front = _front(display)
    if front is None or len(order) < 2 or order[0] != front[0] or any(_unclear(display, each) for each in order):
        return None
    pids = display.cardinals(order[1], "_NET_WM_PID")
    return (order[1], pids[0]) if pids else None


def _is_ours(display: x11.Display, window: int) -> bool:
    return any(name.casefold() == instant.OWN_PROGRAM for name in display.texts(window, "WM_CLASS"))


def _next(display: x11.Display) -> app_switch.Switch | None:
    front, behind = _front(display), _behind(display)
    if behind is None:
        return None

    def apply(allowed: Callable[[], bool]) -> bool:
        with x11.opened() as display:
            if not allowed() or _front(display) != front or _behind(display) != behind or not allowed():
                return False
            display.ask(behind[0], "_NET_ACTIVE_WINDOW", (_USER,))
            return settled(lambda: _front(display) == behind)

    return apply


def resolve(key: str) -> app_switch.Switch | None:
    kind = key.removeprefix("already ")
    try:
        with x11.opened() as display:
            if kind == "next":
                return _next(display)
            change = _CHANGES.get(kind)
            return _sizes(display, change, kind != key) if change else None
    except OSError:
        return None


def for_session() -> app_switch.Resolver | None:
    return resolve if x11.session_problem() is None else None
