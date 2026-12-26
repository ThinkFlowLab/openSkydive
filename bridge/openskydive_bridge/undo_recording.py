"""The reads around one typing call that tell what it replaced (undo_log.py), for ``RealAgent._limited_call``.

They cost the typing nothing but time. The driver runs one call after another, so typing that is sent while a read is
still going waits behind it. A slow read is therefore left to end and never cancelled: a cancelled call has the driver
reset, which numbers the elements anew, and the typing would miss its field.
"""

import asyncio
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Awaitable, Callable

from .element_labels import identity
from .undo_log import Field, UndoLog, Why, may_be_secret, read_code, texts, whole_or_why, window_title

if TYPE_CHECKING:
    from .plan_runner import Reply

SLOW_S = 1.0  # how long a read is waited for
AGAIN, AGAIN_S = 3, 0.15  # reads of a field that still shows its old text, and the time between them


@dataclass
class Recording:
    """One call that types into fields of one app. ``look`` makes a read of the bridge's own."""

    undo: UndoLog
    title: str
    app: int | str  # as the code names it
    app_name: str | None  # as any driver process knows it
    words: dict[int, list[str]]  # what each field typed into is known to show
    did_more: bool  # whether the call sends other input too
    session: int
    look: Callable[[str], Awaitable["Reply | str"]]
    read_ms: float = 0.0
    _before: dict[int, str | None] = field(default_factory=dict)
    _reading: asyncio.Future | None = None

    def __post_init__(self) -> None:
        self._secret = [number for number, words in self.words.items() if may_be_secret(words)]
        self._open = [] if self.app_name is None else [n for n in self.words if n not in self._secret]

    async def before(self) -> None:
        self._before = await self._read()

    async def after(self, result: str) -> None:
        """The call ended with this result: keep what its fields said before it, or why not."""
        try:
            now = await self._now()
        except asyncio.CancelledError:
            self.cut()
            raise
        self._note_what_is_not_read()
        window = window_title(result)
        for number in self._open:
            seen = tuple(dict.fromkeys(map(identity, self.words[number])))
            before, after = self._before.get(number), now.get(number)
            if why := whole_or_why(seen[0], before, after):
                self.undo.leave_out(seen[0], why)
            else:
                self.undo.add(Field(self.app_name, seen, window, before, after, (self.session, number)))

    def cut(self) -> None:
        """The call was sent and did not end: how much of the text is there is not known."""
        self.drop()
        self._note_what_is_not_read()
        for number in self._open:
            self.undo.leave_out(self._name(number), Why.CUT)

    def drop(self) -> None:
        """The call is over or was never sent, and the driver is reset or about to be: nothing waits for a read now."""
        if self._reading is not None:
            self._reading.cancel()

    def _note_what_is_not_read(self) -> None:
        if self.did_more:
            self.undo.did_more(self.title)
        for number in self.words:
            if number in self._secret:
                self.undo.leave_out(self._name(number), Why.PASSWORD)
            elif self.app_name is None:
                self.undo.leave_out(self._name(number), Why.APP_UNKNOWN)

    def _name(self, number: int) -> str:
        return identity(self.words[number][0]) if self.words[number] else ""

    async def _now(self) -> dict[int, str | None]:
        """The fields after the call, read again while one still shows its old text: an app may show the new one late."""
        now = await self._read()
        for _ in range(AGAIN):
            if not any(now.get(number, "") == text for number, text in self._before.items() if text is not None):
                break
            await asyncio.sleep(AGAIN_S)
            now = await self._read()
        return now

    async def _read(self) -> dict[int, str | None]:
        """The texts of the fields that may be read; empty when a read failed or is still going."""
        if not self._open or self.undo.stopped:
            return {}
        started = time.monotonic()
        self._reading = reading = asyncio.ensure_future(self.look(read_code(self.app, tuple(self._open))))
        await asyncio.wait({reading}, timeout=SLOW_S)
        self.read_ms += (time.monotonic() - started) * 1000
        said = _said(reading) if reading.done() else None
        self.undo.stopped = said is None
        if not reading.done():
            reading.add_done_callback(self._ended_late)
        return texts(said or "")

    def _ended_late(self, reading: asyncio.Future) -> None:
        self.undo.stopped = _said(reading) is None


def _said(reading: asyncio.Future) -> str | None:
    """What a read that ended says; None when it failed or was refused."""
    if reading.cancelled() or reading.exception() is not None:
        return None
    reply = reading.result()
    return reply.text if not isinstance(reply, str) and reply.ok else None
