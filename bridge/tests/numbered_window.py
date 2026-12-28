"""A window whose controls have places, as the driver tells of them, and the app that draws the numbers."""

import json
import re
from collections.abc import Mapping, Sequence
from types import SimpleNamespace
from typing import Any  # what the driver's own objects are, in the stand-in for them

from openskydive_bridge.driver import Driving
from openskydive_bridge.instant import Target
from openskydive_bridge.protocol import Command, Event
from openskydive_bridge.scope import EveryApp, Scope
from openskydive_bridge.session import Session
from tests.test_instant import RecordingPlanner, _auto_ack_keys, _wait_for
from tests.test_commands import listed
from tests.test_press_by_name import FRONT, Shop, tree

WINDOW = (100.0, 100.0, 800.0, 600.0)
AT = (100.0, 100.0, 800.0, 600.0)


class DriverError(Exception):
    pass


class Window(Shop):
    """``boxes``: x, y, width and height of elements by number. 0 is the window. Runs the look's own code."""

    def __init__(self, *lines: str, boxes: Mapping[int, Sequence[float]], space: str = "macos:screen", app: str = "instance:A:1",
                 then: Mapping[int, tuple[str, ...]] | None = None) -> None:
        super().__init__(*lines, then=then)
        self.boxes, self.space, self.app = {0: WINDOW, **boxes}, space, app
        self.valid = True
        self.asked: list[int] = []

    def _answer(self, code: str) -> str:
        if "read_details" not in code:
            return super()._answer(code)
        printed: list[str] = []
        held: list[str] = []
        shown = tree(*self._lines).replace("instance:A:1", self.app)

        def read_details(*, element: int, length: int) -> SimpleNamespace:
            self.asked.append(element)
            if element not in self.boxes:
                raise DriverError("not recorded")
            x, y, w, h = self.boxes[element]
            bounds = json.dumps({"space": self.space, "x": x, "y": y, "width": w, "height": h, "valid": self.valid})
            page = f'Captured details (same observation):\nCaptured element {element}:\n{element} native element\n\t"name": "{{}}"\n\t"geometry.bounds": {bounds}\n\tNative actions: []'
            printed.extend((*held, page))  # the driver holds a read back until it shows the first page of it
            held.clear()
            return SimpleNamespace(text=page)

        def read(**options: object) -> SimpleNamespace:
            held.append(shown)
            return SimpleNamespace(text=shown, read_details=read_details)

        computer: Any = SimpleNamespace(app=lambda number: SimpleNamespace(read=read), list_windows=lambda app_name: listed("Shop"))
        exec(code, {"computer": computer, "ComputerUseError": DriverError, "print": printed.append})
        return "\n".join((*printed, *held))


class Bar:
    """The app's side: it draws every number, but for those in ``unseen``, or none when it cannot."""

    def __init__(self, desktop: Shop, *, scope: Scope | None = None, front=lambda: FRONT, place=lambda window: AT, wheel=None,
                 bar_in_front=None, draws: bool = True, unseen: frozenset[int] = frozenset(), confirm_all: bool = False, instant: bool = True, confirm: bool = True, judge=None) -> None:
        self.desktop, self.planner, self.events = desktop, RecordingPlanner(), []
        if judge is not None:
            self.planner.judge = judge
        self.session = Session(self.planner, lambda _: None, confirm=confirm, confirm_all=confirm_all, driving=Driving(desktop, lambda _: None),
                               scope=scope or EveryApp(), instant=instant, instant_target=front, bar_in_front=bar_in_front)
        self.session.use_numbers(place, wheel)
        self._draws, self._unseen = draws, unseen
        told = _auto_ack_keys(self.session, self.events)

        def emit(event: Event) -> None:
            told(event)
            if event.type == "numbers" and event.fields["marks"] and self._draws:
                seen = [mark["n"] for mark in event.fields["marks"] if mark["n"] not in self._unseen]
                self.session._numbers.answered(event.fields["id"], seen)

        self.session._emit = self.session._to_the_app(emit)
        self._task = 0

    async def says(self, words: str, *, mode: str = "act", allow: bool | None = None) -> str:
        self._task += 1
        since = len(self.events)
        await self.session.handle(Command("start", {"task": f"t{self._task}", "text": words, "mode": mode}))
        if allow is not None:
            question = await _wait_for(Since(self.events, since), "confirm")
            await self.session.handle(Command("answer", {"id": question.fields["id"], "allow": allow}))
        end = await _wait_for(Since(self.events, since), "done", "failed")
        return end.fields.get("summary") or end.fields.get("reason")

    @property
    def drawn(self) -> list[Mapping[str, object]]:
        return [event.fields for event in self.events if event.type == "numbers"]

    @property
    def shows(self) -> dict[int, tuple[float, ...]]:
        """The numbers that are on screen now, with their boxes."""
        marks = self.drawn[-1]["marks"] if self.drawn else []
        return {mark["n"]: (mark["x"], mark["y"], mark["w"], mark["h"]) for mark in marks}


class Since:
    """The events after the first ``skipped``, as they come."""

    def __init__(self, events: list[Event], skipped: int) -> None:
        self._events, self._skipped = events, skipped

    def __iter__(self):
        return iter(self._events[self._skipped:])
