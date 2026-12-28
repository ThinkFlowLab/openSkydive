"""The computer-use helper behind the Desktop port, for tasks another agent drives.

Nothing here can run without the computer-use library, so it is kept to wiring.
"""

import asyncio
import os
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Mapping

from . import driver_patches
from .driver_connection import kept
from .driver_options import background_input
from .driver_warm import CONNECT_ONLY, CONNECT_TITLE
from .openjiuwen_shapes import AgentFailed
from .real_agent import ASK_FIRST, FRONT_KEYS, GATED_TOOL, NOT_INSTALLED, RESET_TOOL


def _library():
    try:
        from computer_use_agent import AgentConfig
        from computer_use_agent.connection import McpConnection
    except ModuleNotFoundError as error:
        raise AgentFailed(NOT_INSTALLED) from error
    return AgentConfig, McpConnection


def _imported() -> None:
    from . import jiuwen_agent  # noqa: F401 - ``_connected`` needs it

    _library()


class ComputerUseDesktop:
    """Starts the helper on first use and keeps it for the life of the bridge.

    # ponytail: its own helper process beside RealAgent's; share one if both run in a session and memory matters.
    """

    _env: Mapping[str, str] = {}  # more for the driver's process

    def __init__(self) -> None:
        self._connection = None
        self._turn = None
        self._closed = False

    @asynccontextmanager
    async def turn(self) -> AsyncIterator[None]:
        await self._driver_checked()
        async with self._connected().activity_turn() as turn:
            self._turn = turn
            try:
                yield
            finally:
                self._turn = None

    async def call(self, title: str, code: str, *, real_keys: str | None = None,
                   front_keys: bool | dict[str, str] = False, ask_first: list[str] | None = None) -> Mapping[str, Any]:
        await self._driver_checked()
        connection = self._connected()
        allowed = {} if real_keys is None else {"real_keys": real_keys}  # a driver without patch 0063 takes no such word
        arguments: dict[str, Any] = {"title": title, "code": code}
        if front_keys and driver_patches.offers_front_keys():
            arguments[FRONT_KEYS] = front_keys
        if ask_first is not None:
            arguments[ASK_FIRST] = ask_first
        calling = connection.call(GATED_TOOL, arguments, **allowed)
        result = await (self._turn.run(calling) if self._turn is not None else calling)
        return result.model_dump(mode="json", by_alias=True, exclude_none=True)

    async def prepare(self) -> Mapping[str, Any]:
        """Start the helper and connect it to the native driver, ahead of the first call (driver_warm.py's
        ``CONNECT_ONLY``: it reads nothing on screen and acts on nothing). What is slow to import is so in a thread."""
        if self._connection is None:
            await asyncio.to_thread(_imported)
        return await self.call(CONNECT_TITLE, CONNECT_ONLY)

    async def reset(self) -> Any:
        """Kill the worker running the code of a call that was cancelled (code_loop.py): the driver is not told."""
        if self._connection is None and driver_patches.driver_python() is not None:
            return None
        return await self._connected().call(RESET_TOOL, {})

    async def close(self) -> None:
        self._closed = True
        connection, self._connection = self._connection, None
        if connection is not None:
            await connection.close()

    async def _driver_checked(self) -> None:
        if self._connection is None and driver_patches.driver_python() is not None:
            _library()
            await asyncio.to_thread(driver_patches.require)

    def _connected(self):
        if self._closed:
            raise RuntimeError("Computer Use connection is closed.")
        if self._connection is None:
            from .jiuwen_agent import with_driver_env

            agent_config, mcp_connection = _library()
            driver_patches.require()
            config = driver_patches.with_driver_python(agent_config(allow_global_input=not background_input()))
            # Which mode the caller is in is not known here, so no other application is named (0, whatever the
            # environment says).
            env = {**driver_patches.NO_SAVED_METHODS_ENV, **driver_patches.opened_apps_env(False),
                   driver_patches.UNREAD_PARENT: "1", **self._env}
            self._connection = kept(mcp_connection(with_driver_env(config, env).mcp_config()))
        return self._connection


class UnloggedDesktop(ComputerUseDesktop):
    """Its driver keeps no log file of what it reads: a log folder that is no folder turns that off."""

    _env = {"COMPUTER_USE_LOG_DIR": os.devnull}
