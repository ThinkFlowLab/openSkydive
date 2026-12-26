"""The reads around one typing call that tell what it replaced (undo_log.py), for ``RealAgent._limited_call``.

The driver runs one call after another and is reset when a call in it is cancelled. So each read ends before anything else
is sent: typing that waited behind one would spend its own time limit there, and a pause would have to wait as well.
"""

import asyncio
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable
from uuid import uuid4

from .code_loop import Cut
from .element_labels import identity
from .plan_runner import Reply
from .undo_log import Field, UndoLog, Why, read_code, texts, own_lines, whole_or_why, why_not_read, window_title

LIMIT_S = 15.0  # a read with no answer by then is cut and the driver reset, as a call that sends input is (code_loop)
SLOW_S = 1.0  # an app whose read takes longer is not read again for the same request
AGAIN, AGAIN_S = 3, 0.15  # reads of a field that still shows its old text, and the time between them


@dataclass
class Recording:
    """One call that types into fields of one app. ``look`` makes a read of the bridge's own: its answer, or None when it
    may not be made now (a pause, the person speaking, a new instruction), which says nothing of the app."""

    undo: UndoLog
    title: str
    app: int | str  # as the code names it
    app_name: str | None  # as any driver process knows it
    words: dict[int, list[str]]  # what the run was shown of each field typed into
    did_more: bool  # whether the call sends other input too
    session: int
    look: Callable[[str], Awaitable[Reply | Cut | None]]
    read_ms: float = 0.0
    _before: dict[int, str | None] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self._left = {number: why_not_read(words) or (Why.APP_UNKNOWN if self.app_name is None else None)
                      for number, words in self.words.items()}
        self._open = [number for number, why in self._left.items() if why is None]
        self._names = {number: tuple(dict.fromkeys(map(identity, own_lines(words) or words))) for number, words in self.words.items()}

    async def before(self) -> None:
        self._before = await self._read()

    async def after(self, result: str, worked: bool) -> None:
        """The call ended with this result: keep what its fields said before it, or why not."""
        try:
            now = await self._now(AGAIN if worked and not self.did_more else 0)
        except asyncio.CancelledError:
            self.cut()
            raise
        self._note_what_is_not_read()
        window = window_title(result)
        for number in self._open:
            seen = self._names[number]
            before, after = self._before.get(number), now.get(number)
            why = whole_or_why(seen[0], before, after)
            if why is None and not worked and before == after:
                why = Why.UNREAD  # the app may still show what the failed call typed
            if why is not None:
                self.undo.leave_out(seen[0], why)
            else:
                self.undo.add(Field(self.app_name, seen, window, before, after, (self.session, number)))

    def cut(self) -> None:
        """The call was sent and did not end: how much of the text is there is not known."""
        self._note_what_is_not_read()
        for number in self._open:
            self.undo.leave_out(self._name(number), Why.CUT)

    def _note_what_is_not_read(self) -> None:
        if self.did_more:
            self.undo.did_more(self.title)
        for number, why in self._left.items():
            if why is not None:
                self.undo.leave_out(self._name(number), why)

    def _name(self, number: int) -> str:
        return next(iter(self._names[number]), "")

    async def _now(self, again: int) -> dict[int, str | None]:
        """The fields after the call. One that still shows its old text is read ``again``, as an app may show the new one
        late; not after a call that failed or sent other input, which may have emptied it (a message sent)."""
        now = await self._read()
        for _ in range(again):
            if not any(text is not None and now.get(number) == text for number, text in self._before.items()):
                break
            await asyncio.sleep(AGAIN_S)
            now = await self._read()
        return now

    async def _read(self) -> dict[int, str | None]:
        """The texts of the fields that may be read; empty when a read failed or the run is held."""
        if not self._open or self.undo.stopped:
            return {}
        started, word = time.monotonic(), f"OSD_FIELD_{uuid4().hex}"
        try:
            reply = await self.look(read_code(self.app, tuple(self._open), word))
        except Exception as error:  # noqa: BLE001 - as a read that failed: the typing goes on, and the run log says so
            reply = Reply(False, type(error).__name__)
        took = time.monotonic() - started
        self.read_ms += took * 1000
        if reply is None:
            return {}
        answered = isinstance(reply, Reply) and reply.ok
        self.undo.stopped = took > SLOW_S or not answered
        return texts(reply.text, word) if answered else {}
