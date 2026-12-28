"""Size, move or leave the ordinary window in front on Windows."""

import ctypes
import re
from collections.abc import Callable
from ctypes import wintypes
from functools import partial

from . import app_switch, foreground, instant, linux_window, window_tile
from .commands.websites import Page
from .computer_media import settled
from .messages import Message

_REQUESTS = {
    "next": re.compile(r"(?:(?:switch|go) to )?(?:the )?next window|(?:切换到)?下一个窗口"),
    "left": re.compile(r"(?:put this window on the )?left half|(?:把当前窗口放到)?左半屏"),
    "right": re.compile(r"(?:put this window on the )?right half|(?:把当前窗口放到)?右半屏"),
    "back": re.compile(r"put (?:it|this window) back|把(?:当前)?窗口放回原位"),
    "other": re.compile(r"(?:move|put)(?: it| this window)? (?:on|to) the other screen|(?:把当前窗口)?移到另一个屏幕"),
    "fullScreen": re.compile(r"(?:(?:go|enter|make (?:it|this window)) )?full ?screen|(?:当前窗口)?(?:进入)?全屏(?:显示(?:当前窗口)?)?"),
    "leaveFullScreen": re.compile(r"(?:exit|leave) full ?screen|退出全屏(?:模式)?"),
    "minimize": re.compile(r"minimi[sz]e(?: this| this window| the window)?|最小化(?:当前窗口|窗口)?"),
    "maximize": re.compile(r"maximi[sz]e(?: this| this window| the window)?|最大化(?:当前窗口|窗口)?"),
    "restore": re.compile(r"restore (?:the|this) window|还原(?:当前)?窗口"),
}
CHINESE = {
    "next": ("切换到下一个窗口", "已切换到下一个窗口。"),
    "minimize": ("最小化当前窗口", "已最小化窗口。"),
    "maximize": ("最大化当前窗口", "已最大化窗口。"),
    "restore": ("还原当前窗口", "已还原窗口。"),
    "left": ("把当前窗口移到左半屏", "已把窗口移到左半屏。"),
    "right": ("把当前窗口移到右半屏", "已把窗口移到右半屏。"),
    "back": ("撤销上次窗口移动", "已把窗口放回原位。"),
    "other": ("把当前窗口移到另一个屏幕", "已把窗口移到另一个屏幕。"),
    "fullScreen": ("全屏显示当前窗口", "窗口已全屏显示。"),
    "leaveFullScreen": ("退出全屏", "已退出全屏。"),
}
ALREADY = {
    "maximize": "窗口已经是最大化状态。",
    "left": "窗口已经在左半屏。",
    "right": "窗口已经在右半屏。",
}
_SHOW = {"minimize": 6, "maximize": 3, "restore": foreground.SW_RESTORE}
_BOX = {"move": 0x40000, "minimize": 0x20000, "maximize": 0x10000, "restore": 0x10000}


def requested(text: str) -> str | None:
    command = (instant.whole_command(text) or "").casefold()
    return next((kind for kind, pattern in _REQUESTS.items() if pattern.fullmatch(command)), None)


BY_THE_MODEL = "by the model"
_WEB = re.compile(r"chrom|firefox|navigator|vivaldi|opera|brave|edge|librewolf|waterfox|epiphany|falkon|floorp|konqueror|midori|browser|\bzen\b", re.IGNORECASE)


def shows_web_pages(*names: str | None) -> bool:
    """Whether one of a program's names can be a browser's. Broad on purpose: a program taken for one only goes to the model."""
    return any(_WEB.search(name) for name in names if name)


def asked(text: str, last: str | None) -> str | None:
    """The command in ``text``. ``last``: what sized a window before it. A window that was minimized, or that the model may
    have minimized, is not the one in front."""
    kind = requested(text)
    return None if kind == "restore" and last in ("minimize", BY_THE_MODEL) else kind


def moves(text: str) -> bool:
    return requested(text) in ("left", "right", "other")


def pages(kind: str, chinese: bool) -> list[Page]:
    """The change, and for some the answer that the window is so already. The resolver takes the one that is true."""
    heading, summary = CHINESE[kind]
    title = Message(f"step.{kind}Window")
    results = {kind: (Message(f"done.{kind}Window"), summary)}
    if kind in ALREADY:
        results[f"already {kind}"] = Message(f"done.{kind}Already"), ALREADY[kind]
    if chinese:
        title = title.worded(heading)
    return [Page(key, title, result.worded(words) if chinese else result, chinese) for key, (result, words) in results.items()]


def _same_process(user: ctypes.CDLL, handle: int, pid: int) -> bool:
    current = wintypes.DWORD()
    user.GetWindowThreadProcessId(handle, ctypes.byref(current))
    return current.value == pid


def _eligible(user: ctypes.CDLL, handle: int, kind: str) -> bool:
    if user.GetWindow(handle, foreground.GW_OWNER) or not user.IsWindowEnabled(handle) or not user.IsWindowVisible(handle):
        return False
    if not foreground.instant_window(user, handle, foreground.is_cloaked):
        return False
    style = user.GetWindowLongW(handle, -16)
    return style & _BOX[kind] != 0


def _reached(user: ctypes.CDLL, handle: int, kind: str) -> bool:
    if kind == "minimize":
        return bool(user.IsIconic(handle))
    return not user.IsIconic(handle) and bool(user.IsZoomed(handle)) == (kind == "maximize")


def resolve(user: ctypes.CDLL, kind: str, there: bool) -> app_switch.Switch | None:
    active = foreground.shortcut_window()
    if not active:
        return None
    pid, handle = map(int, active[1].split(":"))
    try:
        if not _eligible(user, handle, kind) or _reached(user, handle, kind) != there:
            return None
    except OSError:
        return None
    if there:
        return lambda allowed: allowed() and foreground.shortcut_window() == active and _reached(user, handle, kind)
    return partial(_change, user, kind, active, pid, handle)


def _change(user: ctypes.CDLL, kind: str, active: tuple[str, str], pid: int, handle: int, allowed: Callable[[], bool]) -> bool:
    try:
        if not allowed() or not _eligible(user, handle, kind) or _reached(user, handle, kind):
            return False
        if foreground.shortcut_window() != active or not allowed():
            return False
        if not user.ShowWindowAsync(handle, _SHOW[kind]):
            return False
        return settled(lambda: _reached(user, handle, kind)) and _same_process(user, handle, pid)
    except OSError:
        return False


def for_platform(system: str) -> app_switch.Resolver | None:
    if system == "linux":
        return linux_window.for_session()
    if system != "win32":
        return None
    user, kernel = foreground._user32(), foreground._kernel32()
    if user is None or kernel is None:
        return None
    foreground._declare_show(user, kernel)
    user.IsZoomed.argtypes = [wintypes.HWND]
    user.IsZoomed.restype = wintypes.BOOL
    user.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
    user.ShowWindowAsync.restype = wintypes.BOOL
    window_tile.declare(user)
    sizes = for_user(user)
    return lambda key: app_switch.next_window() if key == "next" else sizes(key)


def for_user(user: ctypes.CDLL) -> app_switch.Resolver:
    moves = window_tile.Moves(user, lambda handle: _eligible(user, handle, "move"))

    def either(key: str) -> app_switch.Switch | None:
        kind = key.removeprefix("already ")
        there = kind != key
        return resolve(user, kind, there) if kind in _SHOW else moves.resolve(kind, there)

    return either
