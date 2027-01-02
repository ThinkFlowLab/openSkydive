"""The bridge's connection to the driver, kept for the bridge's life.

The computer-use library's ``McpConnection`` serves one server process and does not notice that the process ended:
every later call then fails at once. ``DriverConnection`` holds one at a time and is used in its place. It looks before
each call whether the server is still there. When it is not, the old connection is closed, its worker is made sure to be
gone, and only then the next one starts. This is the only place that replaces one.

A call that was sent is never sent again: when the server ends during one, nobody knows how far it came, and the caller is
told so. A reset or a "forget" with no server to ask starts none: there is no worker left to clear. Nor does the end of
an activity turn, or anything after ``close``.
"""

import asyncio
import itertools
import logging
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import replace
from typing import Any, AsyncIterator, Callable
from uuid import uuid4

from . import driver_leftovers
from .messages import Message
from .openjiuwen_shapes import AgentFailed

logger = logging.getLogger(__name__)

FORGET = "_forget"  # the argument of a computer_use call with no code that tells the driver what to forget (its patch 0057)
RESET_TOOL = "computer_use_reset"  # the driver's own tool: kills the worker running code

CLOSE_S = 10.0  # how long the old connection may take to close, as the library's own ``close``
NOTICE_S = 0.2  # after a call failed, how long the connection may take to show that its server ended
BEGAN_ANEW = ("Not run: the computer-use driver ended just before this call. Names and element numbers from before are gone. "
              "Read the app again, then go on.")
NOTHING_RUNS = "The driver's server had ended, and its worker with it."
NOT_SENT = "Not sent: this call was no longer wanted, or the driver was not ready for it."

_numbers = itertools.count(1)


def kept(connection: Any) -> Any:
    """``connection``, not started yet, replaced from now on when its server ends. What is not the library's own (or is
    kept already) stays as it is."""
    if isinstance(connection, DriverConnection) or not hasattr(connection, "_serve"):
        return connection
    return DriverConnection(connection)


def _ended(connection: Any) -> bool:
    """Whether the server behind the library's connection is gone. The library's task waits on; the MCP session has closed
    its streams. What cannot be told counts as there."""
    task = connection._task
    if task is None:
        return False
    if task.done():
        return True
    try:
        streams = connection.session._write_stream.statistics()
        return streams.open_send_streams == 0 or streams.open_receive_streams == 0
    except AttributeError:  # still starting, or a library that changed (test_driver_reconnect.py says so)
        return False


class DriverConnection:
    """The library's connection as its users know it (``call``, ``activity_turn``, ``start``, ``close``...)."""

    def __init__(self, first: Any):
        self.config = first.config
        self._turn: ContextVar[Any] = ContextVar("openskydive_driver_turn", default=None)
        self._told: ContextVar[int | None] = ContextVar("openskydive_driver_number", default=None)
        self._lock = asyncio.Lock()
        self._replacing: asyncio.Task | None = None
        self._ending: set[asyncio.Task] = set()
        self._closed = False
        self._lost = False  # a server that had served ended, and none has started since
        self._gone: Any = None  # the connection already counted as ended
        self._number = next(_numbers)
        self._take(first)

    def _take(self, connection: Any) -> None:
        """Its server, and what that starts, carry a mark of their own, by which a worker left behind is found. The turn
        is the holder's: one that ended stays ended on every connection."""
        self._mark = uuid4().hex
        connection.config = replace(self.config, env={**self.config.env, driver_leftovers.MARK: self._mark})
        connection._turn = self._turn
        self._inner = connection

    def _is_gone(self) -> bool:
        if self._gone is not self._inner and _ended(self._inner):
            self._gone = self._inner
            self._number = next(_numbers)
        return self._gone is self._inner

    @property
    def session(self) -> Any:
        return None if self._is_gone() else self._inner.session

    @property
    def info(self) -> Any:
        return self._inner.info

    @property
    def _needs_reset(self) -> bool:
        """Whether the library resets the worker by itself before the next call. A server that ended is a new session
        already (``seen``), counted once."""
        return not self._is_gone() and self._inner._needs_reset

    def seen(self) -> int:
        """Which server the next call goes to: a number that only grows, new as soon as the last server is seen to be gone.
        Calls made from this context are for that one: when it ends before they are sent, they are not run on the next."""
        self._is_gone()
        self._told.set(self._number)
        return self._number

    async def start(self) -> None:
        async with self._lock:
            await self._started()

    async def call(self, name: str, arguments: Any, *, may: Callable[[], bool] | None = None, **allowed: Any) -> Any:
        """``may``: asked at the last moment before the call is sent. So that the library has nothing to wait for after
        that, a reset it owes is done first, and nothing is sent while the end of an activity turn is still going."""
        turn = self._turn.get()
        async with self._lock:
            if turn is not None and turn.ended:
                return turn.rejected_call()
            gone = self._is_gone()
            if name == RESET_TOOL or isinstance(arguments, dict) and FORGET in arguments:
                if gone:
                    await self._replaced()
                if self._inner._task is None and not self._closed:
                    return _result(NOTHING_RUNS)
            elif self._told.get() not in (None, self._number):
                return _result(BEGAN_ANEW, error=True)
            await self._started()
            if may is not None:
                if getattr(self._inner, "_needs_reset", False):
                    await self._inner.call(RESET_TOOL, {})
                lock = getattr(self._inner, "_lock", None)
                if getattr(self._inner, "_needs_reset", False) or lock is not None and lock.locked() or not may():
                    return _result(NOT_SENT, error=True)
            try:
                return await self._inner.call(name, arguments, **allowed)
            except Exception as error:
                if await self._ended_soon():
                    raise AgentFailed(Message("failed.driverEnded")) from error
                raise

    async def _started(self) -> None:
        if self._is_gone() and not self._closed:
            await self._replaced()
        if self._closed:
            raise RuntimeError("Computer Use connection is closed.")
        try:
            await self._inner.start()
        except Exception as error:
            if self._lost and not self._closed:
                raise AgentFailed(Message("failed.driverNotRestarted")) from error
            raise
        self._lost = False

    async def _ended_soon(self) -> bool:
        for _ in range(int(NOTICE_S / 0.01)):
            if self._is_gone():
                break
            await asyncio.sleep(0.01)
        return self._is_gone()

    async def _replaced(self) -> None:
        """The next connection takes the place of the one that ended, not started yet. A caller that stops waiting leaves
        the work to go on: the next caller waits for the same."""
        if self._replacing is None or self._replacing.done():
            self._replacing = asyncio.create_task(self._replace())
        await asyncio.shield(self._replacing)

    async def _replace(self) -> None:
        if self._closed or not self._is_gone():
            return
        old = self._inner
        self._lost = self._lost or old.info is not None
        logger.warning("The computer-use driver's server ended; the next call starts another")
        if not await self._quiet(old):
            raise AgentFailed(Message("failed.driverLeftBehind"))
        if not self._closed:
            self._take(type(old)(self.config, stderr=old.stderr))

    async def _quiet(self, old: Any) -> bool:
        """Close the connection whose server ended, and say whether its worker is known to be gone."""
        old._stop.set()
        closed, _ = await asyncio.wait({old._task}, timeout=CLOSE_S)
        if not closed:
            return False
        failure = None if old._task.cancelled() else old._task.exception()
        if failure is not None:
            logger.warning("The ended driver connection did not close cleanly", exc_info=failure)
        return await driver_leftovers.gone(self._mark, clean=failure is None and not old._task.cancelled())

    @asynccontextmanager
    async def activity_turn(self) -> AsyncIterator[Any]:
        """The library's own turn, ended on the connection it was last used on."""
        existing = self._turn.get()
        if existing is not None:
            yield existing
            return
        from computer_use_agent.connection import HostActivityTurn

        turn = HostActivityTurn(self._turn)
        try:
            yield turn
        finally:
            turn.ended = True  # tasks started in it still hold it
            if turn.session is not None:
                ending = asyncio.create_task(self._inner._end_turn(turn))
                self._ending.add(ending)
                ending.add_done_callback(self._ending.discard)
                await asyncio.shield(ending)

    async def cancel_current(self) -> None:
        await self._inner.cancel_current()

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._replacing is not None:
            await asyncio.gather(self._replacing, return_exceptions=True)
        gone = self._is_gone() and self._inner._task is not None
        if not gone:
            await self._inner.close()
        elif not await self._quiet(self._inner):
            self._inner._task.cancel()
            logger.warning("The ended driver's worker could not be made sure to be gone")


def _result(text: str, error: bool = False) -> Any:
    from mcp.types import CallToolResult, TextContent

    return CallToolResult(isError=error, content=[TextContent(type="text", text=text)])
