"""Put the windows of two named apps side by side on a Mac."""

import asyncio
from dataclasses import dataclass

from . import app_switch, foreground, window_pair
from .agent_port import Authorize, OnEvent
from .computer_media import settled
from .local_agent import CommandPreview, LocalAccess, PermissionAgent
from .mac_window import MARK, READ_TIMEOUT_S, READ_TITLE, TILED, Desk, DriverCall, Front, MacWindow, came_of
from .messages import Message
from .openjiuwen_shapes import AgentFailed


def count_code(app: str) -> str:
    """Counts the windows that the app lists at the end of its Window menu, after the last separator. Minimized windows and
    those on other desktops are there too. An app that lists none ends with another group, which is no single window either."""
    return f"""for role, name in (('menu item', 'Window'), ('菜单项', '窗口')):
    try:
        text = computer.app({app!r}).read(view='tree', menu_path=[name], full=True).text
    except Exception as error:
        print(type(error).__name__)
        continue
    rows = [line[1:].partition(' ')[2] for line in text.split(chr(10)) if line[:1] == chr(9) and line[1:2].isdecimal()]
    ends = [index for index, row in enumerate(rows) if row == role + ' (disabled)']
    if ends:
        print({MARK!r}, len(rows) - ends[-1] - 1)
    break"""


@dataclass(frozen=True)
class Side:
    name: str
    kind: str
    half: MacWindow


class MacPair(PermissionAgent):
    def __init__(self, pair: window_pair.Pair, chinese: bool, desk: Desk, access: LocalAccess, preview: CommandPreview,
                 call: DriverCall) -> None:
        super().__init__(access, preview)
        self._page, self._desk, self._call = window_pair.page(pair, chinese), desk, call
        self._sides = [Side(name, kind, MacWindow(kind, chinese, desk, access, preview, call)) for name, kind in zip(pair, ("left", "right"))]

    def bind(self, epoch: int) -> None:
        super().bind(epoch)
        for side in self._sides:
            side.half.bind(epoch)

    def _active(self) -> bool:
        return self._epoch() == self._initial

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        if (preview := await self._preview.before(self._page.title, self._page.chinese)) is not None:
            return preview
        windows = await self._windows()
        if not self._active():
            return Message("done.interrupted")
        if windows and (note := await authorize(str(self._page.title), "")) is not None:
            return note
        if windows and (offers := await self._offers(windows, on_event)):
            await self._place(windows, offers, on_event)
            return self._page.result
        self._handed_over = True
        return await self._hand_over(conversation_id, on_event, authorize)

    async def _windows(self) -> list[Front]:
        """The windows of the left and the right app, or none when it is not certain which are meant."""
        found = [await asyncio.to_thread(self._desk.only_window, side.name) for side in self._sides]
        windows = [each for each in found if each is not None and each.box != each.display and await self._only_one(each)]
        numbers, displays = {each.window for each in windows}, {each.display for each in windows}
        return windows if len(numbers) == 2 and len(displays) == 1 else []

    async def _only_one(self, window: Front) -> bool:
        return came_of(await self._call(READ_TITLE, count_code(window.app), READ_TIMEOUT_S, self._active)) == "1"

    async def _offers(self, windows: list[Front], on_event: OnEvent) -> list[str]:
        """What both menus say, or nothing when one has no such half. An app offers it only while it is in front, so both
        come forward once before a window moves."""
        start, offers = await asyncio.to_thread(self._desk.front_app), []
        for side, window in zip(self._sides, windows):
            await self._forward(side, window, on_event)
            if (found := await side.half.found(window)) is None:
                self._go_on()
                await asyncio.to_thread(self._bring_back, start)
                return []
            offers.append(found)
        return offers

    def _bring_back(self, start: app_switch.MacTarget | None) -> None:
        """The model gets the request with the app in front that was there at the start."""
        if start is not None and self._desk.front_app() != start and self._active():
            foreground.MacForeground().bring_back(start.pid)

    async def _place(self, windows: list[Front], offers: list[str], on_event: OnEvent) -> None:
        """The right app is in front already. The left one comes last and stays there."""
        left, right = self._sides
        self._go_on(await right.half.place(windows[1], offers[1] == TILED, on_event))
        await self._forward(left, windows[0], on_event)
        self._go_on(await left.half.place(windows[0], offers[0] == TILED, on_event))

    async def _forward(self, side: Side, window: Front, on_event: OnEvent) -> None:
        show = await asyncio.to_thread(app_switch.resolve, side.name)
        if show is not None and self._active():
            on_event("acted", {})
            if await asyncio.to_thread(show, self._active) and await asyncio.to_thread(
                    settled, lambda: self._desk.front(side.kind) == window):
                return
        self._go_on(None)

    def _go_on(self, *steps: Front | None) -> None:
        """Ends the command when a step did not happen or it may not act any more."""
        if None in steps or not self._active():
            raise AgentFailed(Message("failed.instantFailed", title=self._page.title))
