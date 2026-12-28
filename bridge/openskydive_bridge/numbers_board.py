"""The numbers that are on screen now: asked for from the app, and taken away once they may point at something else."""

import asyncio
import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from uuid import uuid4

from .instant import Target
from .numbered import Numbered
from .protocol import Event
from .window_place import Place, Reader

log = logging.getLogger(__name__)

STAY_S = 30  # the page keeps to it as well, should the bridge be gone
LATELY_S = 10  # a number that is said while it goes
ASKED_S = 300  # the one that a question is about
LOOK_EVERY_S = 0.3
DRAWN_WITHIN_S = 3.0


@dataclass(frozen=True)
class Desk:
    """What the system says of the windows and the wheel, without a look into any app."""

    front: Callable[[], Target | None]
    bar_in_front: Callable[[], bool] | None
    place: Reader
    wheel: Callable[[str], float | None] | None


@dataclass(frozen=True)
class Shown:
    source: str  # the app and the window, as the driver names them for as long as its session lasts
    target: Target
    controls: Mapping[int, Numbered]


class NumbersBoard:
    def __init__(self, emit: Callable[[Event], None], desk: Desk, clock: Callable[[], float] = time.monotonic) -> None:
        self._emit, self._desk, self._clock = emit, desk, clock
        self._id = ""  # of what the app was asked to draw last; empty once it is gone
        self._drawn: asyncio.Future[frozenset[int]] | None = None
        self._watch: asyncio.Task[None] | None = None
        self._place: Place | None = None
        self._last: frozenset[int] = frozenset()  # the numbers that showed last, but for those the person hid
        self._gone_at = 0.0
        self.shown: Shown | None = None

    async def show(self, shown: Shown) -> int:
        """Draws them, and gives the highest number the person sees; 0 when the app could draw none."""
        self.dismiss()
        place = await asyncio.to_thread(self._desk.place, shown.target.window)
        self._drawn = asyncio.get_running_loop().create_future()
        asked = self._ask(shown.controls, STAY_S, outlined=False)
        try:
            seen = await asyncio.wait_for(self._drawn, DRAWN_WITHIN_S)
        except TimeoutError:
            seen = frozenset()
        except asyncio.CancelledError:
            self.hide()
            raise
        controls = {number: one for number, one in shown.controls.items() if number in seen}
        if not controls or self._id != asked:
            self.hide()
            return 0
        self.shown, self._last = Shown(shown.source, shown.target, controls), frozenset(controls)
        self._place = place
        self._watch = asyncio.create_task(self._watching(asked, shown.target, STAY_S))
        return max(controls)

    def point_at(self, number: int) -> None:
        """Leaves only this number, with a frame around its control. It can be asked for once."""
        shown = self.shown
        if shown is None:
            return
        self._forget()
        asked = self._ask({number: shown.controls[number]}, ASKED_S, outlined=True)
        self._watch = asyncio.create_task(self._watching(asked, shown.target, ASKED_S))

    def _ask(self, controls: Mapping[int, Numbered], seconds: int, *, outlined: bool) -> str:
        marks = [{"n": number, "x": one.box.x, "y": one.box.y, "w": one.box.w, "h": one.box.h} for number, one in controls.items()]
        self._id = uuid4().hex
        self._emit(Event("numbers", {"id": self._id, "marks": marks, "outlined": outlined, "seconds": seconds}))
        return self._id

    def answered(self, id: str, seen: list[object]) -> None:
        """Which of them are on screen, from the app. None: Esc was pressed, their time is over, or it cannot draw them."""
        if id != self._id:
            return
        if self._drawn is not None and not self._drawn.done():
            self._drawn.set_result(frozenset(number for number in seen if isinstance(number, int)))
        elif not seen:
            self._forget()

    def hide(self) -> None:
        if self._id:
            self._emit(Event("numbers", {"id": self._id, "marks": [], "outlined": False, "seconds": 0}))
        self._forget()

    def dismiss(self) -> None:
        """The person wants them gone: from now on a number is a name again."""
        self.hide()
        self._last = frozenset()

    def just_gone(self, number: int) -> bool:
        """Whether this number showed until a moment ago, so that it is what the person means."""
        return self.shown is None and number in self._last and self._clock() - self._gone_at < LATELY_S

    def _forget(self) -> None:
        if self._id:
            self._gone_at = self._clock()
        self._id, self.shown = "", None
        if self._watch is not None and self._watch is not asyncio.current_task():
            self._watch.cancel()
        self._watch = None

    async def _watching(self, asked: str, target: Target, seconds: int) -> None:
        began = self._clock()
        try:
            while self._clock() - began < seconds and not await asyncio.to_thread(self._changed, target, began):
                await asyncio.sleep(LOOK_EVERY_S)
        except Exception as error:  # noqa: BLE001 - whatever cannot be read, nothing tells what is under the numbers now
            log.warning("The window under the numbers cannot be read, so they go: %s", type(error).__name__)
        if self._id == asked:
            self.hide()

    def _changed(self, target: Target, began: float) -> bool:
        turned = self._desk.wheel("scroll") if self._desk.wheel is not None else None
        if turned is not None and turned < self._clock() - began:
            return True
        front = self._desk.front()
        if front is None:  # on Linux openSkydive's own bar has the keyboard while a command is typed
            return self._desk.bar_in_front is None or not self._desk.bar_in_front()
        same = (front.app, front.window, front.title) == (target.app, target.window, target.title)
        return not same or self._desk.place(target.window) != self._place
