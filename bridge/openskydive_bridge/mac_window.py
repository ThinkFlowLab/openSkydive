"""Place the window in front on a Mac through the items macOS itself puts into the app's menus."""

import asyncio
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from . import app_switch, foreground, instant, mac_frames, window_size
from .agent_port import Authorize, OnEvent
from .commands.websites import Page
from .local_agent import CommandPreview, LocalAccess, PermissionAgent
from .mac_frames import Box
from .messages import Message
from .openjiuwen_shapes import AgentFailed

DriverCall = Callable[[str, str, float, Callable[[], bool]], Awaitable[dict | None]]
READ_TITLE, PRESS_TITLE = "Read the Window menu", "Choose a Window menu item"
READ_TIMEOUT_S, PRESS_TIMEOUT_S = 6.0, 10.0
MARK = "openskydive-window:"
READY, TILED, SENT, NOTHING = "ready", "ready, placed by macOS", "sent", "nothing"
_LOOKS, _LOOK_S, _STILL_LOOKS = 60, 0.1, 4  # full screen comes with an animation of about a second
_SLACK = 2
_WINDOWS = "Window "  # how the driver begins the line of a window

_TILE = "Move & Resize"
_ITEMS = {
    "left": ("Window", _TILE, "Left"),
    "right": ("Window", _TILE, "Right"),
    "back": ("Window", _TILE, "Return to Previous Size"),
    "restore": ("Window", _TILE, "Return to Previous Size"),
    "maximize": ("Window", "Fill"),
    "minimize": ("Window", "Minimize"),
    "fullScreen": ("View", "Enter Full Screen"),
    "leaveFullScreen": ("View", "Exit Full Screen"),
}
# AppKit's own words for the same items (MenuCommands.loctable), and the driver's word for an item.
_CHINESE = {
    "menu item": "菜单项",
    "Window": "窗口", _TILE: "移动与调整大小", "View": "显示", "Left": "左侧", "Right": "右侧", "Fill": "填充", "Minimize": "最小化",
    "Return to Previous Size": "恢复上一个大小", "Enter Full Screen": "进入全屏幕", "Exit Full Screen": "退出全屏幕",
}


_PLACES = ("left", "right", "maximize")


def asked(text: str, last: str | None) -> str | None:
    kind = window_size.asked(text, last)
    return kind if kind in _ITEMS else None


def moves(text: str) -> bool:
    return window_size.requested(text) in _PLACES


def menu_code(app: str, kind: str, press: bool) -> str:
    """Finds the one enabled item in the app's English or Chinese menu, and chooses it if ``press``. A dialog or a sheet
    in front hides it. Also tells whether macOS has a size to return to, which it offers only for a window it has placed."""
    beside = _TILE if _ITEMS[kind][:-1] == ("Window",) else _ITEMS[kind][-1]  # without it, a document can have the name
    english = "menu item", beside, *_ITEMS[kind], _ITEMS["back"][-1]
    choices = [english, tuple(_CHINESE[word] for word in english)]
    return f"""app = computer.app({app!r})
keys, tiled = [], False
for role, beside, *path, name, back in {choices!r}:
    try:
        text = app.read(view='tree', menu_path=path, full=True).text
    except Exception as error:
        print(type(error).__name__)
        continue
    lines = text.split(chr(10))
    # What the driver says about each window follows its quoted title.
    flags = [line.rsplit(chr(34), 1)[-1] for line in lines if line.startswith({_WINDOWS!r})]
    asks = [line for line in lines if line.startswith({instant._SUPPLEMENTS!r}) and 'reports input' in line.rsplit(chr(34), 1)[-1]]
    dialog = bool(asks) or any('modal' in each or 'parent' in each and 'reports input' in each for each in flags)
    rows = [line.strip().partition(' ') for line in lines]
    items = [(int(key), item.partition(', Shortcut: ')[0]) for key, _, item in rows if key.isdecimal()]
    known = any(item == role + ' ' + beside for _, item in items) and not (dialog and {kind != "leaveFullScreen"!r})
    keys = [key for key, item in items if known and item == role + ' ' + name]
    tiled = any(item == role + ' ' + back for _, item in items)
    break
if len(keys) == 1:
    if {press!r}:
        app.element(keys[0]).perform_action('AXPress')
    print({MARK!r}, {SENT!r} if {press!r} else {TILED!r} if tiled else {READY!r})
else:
    print({MARK!r}, {NOTHING!r})"""


def came_of(result: dict | None) -> str | None:
    if result is None or result.get("isError"):
        return None
    text = "\n".join(str(block.get("text") or "") for block in result.get("content") or ())
    return next((line.removeprefix(MARK).strip() for line in text.splitlines() if line.startswith(MARK)), None)


def display_of(box: Box, displays: tuple[Box, ...]) -> Box | None:
    """The one with the middle of the window."""
    x, y = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
    return next((each for each in displays if each[0] <= x < each[2] and each[1] <= y < each[3]), None)


@dataclass(frozen=True)
class Front:
    app: str
    window: int
    box: Box
    display: Box
    displays: tuple[Box, ...]


def _is_half(kind: str, now: Box, display: Box, width: float, height: float) -> bool:
    """An app can be wider than a half at its smallest size."""
    aside = now[0] + now[2] - display[0] - display[2]
    return (aside > 0 if kind == "right" else aside < 0) and 0.35 <= width <= 0.8 and height >= 0.7


def reached(kind: str, before: Front, now: Box, target: Box | None) -> bool:
    """Whether macOS did it."""
    elsewhere = display_of(now, before.displays) != before.display
    return not (elsewhere and kind in (*_PLACES, "fullScreen")) and _fits(kind, before, now, target)


def _fits(kind: str, before: Front, now: Box, target: Box | None) -> bool:
    """The exact numbers depend on the Dock and on margins between windows."""
    left, top, right, bottom = before.display
    width, height = (now[2] - now[0]) / (right - left), (now[3] - now[1]) / (bottom - top)
    match kind:
        case "left" | "right":
            return _is_half(kind, now, before.display, width, height)
        case "maximize":
            return width >= 0.8 and height >= 0.7
        case "fullScreen":
            return now != before.box and (now[0], now[2], now[3]) == (left, right, bottom)
        case "leaveFullScreen":
            return now not in (before.box, before.display)
        case "back":
            return target is not None and all(abs(edge - wanted) <= _SLACK for edge, wanted in zip(now, target))
    return now != before.box


@dataclass(frozen=True)
class Undo:
    after: Front
    box: Box
    moved: str  # the command that did it
    way_back: str  # the command whose menu item leads to ``box``


class Desk:
    """The window in front, and the last move here for ``put it back``."""

    def __init__(self) -> None:
        self.undo: Undo | None = None
        self._read = instant.desktop_target_reader("darwin")

    def front(self, kind: str) -> Front | None:
        """None when a dialog is in front of it. A full screen window has its toolbar above it, so there it is no sign of one."""
        target = self._read() if self._read else None
        if target is None or not isinstance(target.window, int):
            return None
        if kind != "leaveFullScreen" and mac_frames.covered(target.window):
            return None
        return self._placed(target.app, target.window, mac_frames.frame(target.window))

    def front_app(self) -> app_switch.MacTarget | None:
        target = self._read() if self._read else None
        return app_switch.lookup(target.app) if target else None

    def only_window(self, name: str) -> Front | None:
        """The one window on screen of the one running app with this name, without a dialog in front of it."""
        app = app_switch.lookup(name)
        shown = instant._mac_front_window(app.pid) if app else None
        if shown is None:
            return None
        owner, window, _, count, _ = shown
        return None if count != 1 or mac_frames.covered(window) else self._placed(owner, window, mac_frames.frame(window))

    def _placed(self, app: str, window: int, box: Box | None) -> Front | None:
        displays = mac_frames.displays()
        display = display_of(box, displays) if box else None
        return Front(app, window, box, display, displays) if box and display else None

    def undo_for(self, before: Front) -> Undo | None:
        return self.undo if self.undo and self.undo.after == before else None

    def _now(self, kind: str, before: Front) -> Box | None:
        """The place of the window. A minimized one has none, so for that its old place stands for being off the screen."""
        if kind == "minimize":
            return None if mac_frames.on_screen(before.window) else before.box
        return mac_frames.frame(before.window)

    def settled(self, kind: str, before: Front, target: Box | None) -> Front | None:
        """The window once it has stopped moving, or None when it did not get there."""
        seen: deque[Box | None] = deque(maxlen=_STILL_LOOKS)
        for _ in range(_LOOKS):
            now = self._now(kind, before)
            seen.append(now)
            if now and seen.count(now) == _STILL_LOOKS and (kind == "minimize" or reached(kind, before, now, target)):
                return self._placed(before.app, before.window, now)
            time.sleep(_LOOK_S)
        return None


class MacWindow(PermissionAgent):
    def __init__(self, kind: str, chinese: bool, desk: Desk, access: LocalAccess, preview: CommandPreview, call: DriverCall) -> None:
        super().__init__(access, preview)
        self._kind, self._desk, self._call = kind, desk, call
        self._page, *already = window_size.pages(kind, chinese)
        self._unchanged = already[0].result if already else self._page.result

    def _active(self) -> bool:
        return self._initial is not None and self._epoch() == self._initial

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        if (preview := await self._preview.before(self._page.title, self._page.chinese)) is not None:
            return preview
        before = await asyncio.to_thread(self._desk.front, self._kind)
        found = await self.found(before) if before else None
        if not self._active():
            return Message("done.interrupted")
        if before is None or found is None:
            self._handed_over = True
            return await self._hand_over(conversation_id, on_event, authorize)
        return await self._once_allowed(before, found == TILED, on_event, authorize)

    async def _once_allowed(self, before: Front, tiled: bool, on_event: OnEvent, authorize: Authorize) -> str:
        if (note := await authorize(str(self._page.title), "")) is not None:
            return note
        if not self._active():
            return Message("done.interrupted")
        after = await self.place(before, tiled, on_event)
        if after is None:
            return Message("done.interrupted")
        if self._kind == "back":
            named = Message("done.backWindowOf", app=before.app)
            return named.worded(f"已把“{before.app}”放回原位。") if self._page.chinese else named
        return self._unchanged if after.box == before.box else self._page.result

    def _item(self, before: Front) -> str | None:
        """The command whose menu item does this one: none for ``put it back`` when the window or a display changed, and
        none that changes the size of a full screen window."""
        if before.box == before.display and self._kind not in ("fullScreen", "leaveFullScreen"):
            return None
        if self._kind != "back":
            return self._kind
        undo = self._desk.undo_for(before)
        return undo.way_back if undo else None

    async def found(self, before: Front) -> str | None:
        """``READY`` or ``TILED`` when the menu offers it for this window, else None."""
        kind = self._item(before)
        if kind is None:
            return None
        found = came_of(await self._call(READ_TITLE, menu_code(before.app, kind, False), READ_TIMEOUT_S, self._active))
        return found if found in (READY, TILED) else None

    async def place(self, before: Front, tiled: bool, on_event: OnEvent) -> Front | None:
        """The window afterwards. None when nothing was sent, because the window or a permission changed."""
        kind, undo = self._item(before), self._desk.undo_for(before)
        if kind is None or not await self._press(before, kind, on_event):
            return None
        after = await asyncio.to_thread(self._desk.settled, self._kind, before, undo.box if undo else None)
        if after is None or not (tiled or after.box != before.box or await self._is_placed(before, kind)):
            raise AgentFailed(Message("failed.instantFailed", title=self._page.title))
        self._remember(before, after, tiled, undo)
        return after

    async def _press(self, before: Front, kind: str, on_event: OnEvent) -> bool:
        """Whether the item was chosen. False when nothing was sent."""
        sent = False

        def allowed() -> bool:
            nonlocal sent
            sent = self._active() and self._desk.front(self._kind) == before
            if sent:
                on_event("acted", {})
            return sent

        came = came_of(await self._call(PRESS_TITLE, menu_code(before.app, kind, True), PRESS_TIMEOUT_S, allowed))
        if sent and came != NOTHING:
            self._desk.undo = None
            if came != SENT:
                raise AgentFailed(Message("failed.instantUnsure", title=self._page.title))
        return sent and came != NOTHING

    async def _is_placed(self, before: Front, kind: str) -> bool:
        """Whether macOS took on a window that did not move. One that only looks like a half would not count."""
        if kind == "minimize":
            return True
        return came_of(await self._call(READ_TITLE, menu_code(before.app, kind, False), READ_TIMEOUT_S, self._active)) == TILED

    def _remember(self, before: Front, after: Front, tiled: bool, undo: Undo | None) -> None:
        """macOS returns a window to its place before the first move, so a move after a move is undone by its own item."""
        if self._kind not in _PLACES:
            return
        if after.box == before.box:
            self._desk.undo = undo
        elif not tiled:
            self._desk.undo = Undo(after, before.box, self._kind, "back")
        elif undo:
            self._desk.undo = Undo(after, before.box, self._kind, undo.moved)


def for_platform(system: str) -> Desk | None:
    return Desk() if system == "darwin" else None
