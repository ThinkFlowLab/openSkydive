"""The process that looks into File Explorer's folders and deletes in them (explorer_items.py), and the deletions in it."""

import asyncio
import json
import logging
import subprocess
import sys
import threading
from collections.abc import Awaitable, Callable
from pathlib import Path

from . import explorer_items

log = logging.getLogger(__name__)

LOOK_S = 10.0  # a folder on a network that is gone would keep it for a minute
STOP_S = 3.0  # how long a stop waits for the file under way
WATCH_S = 0.05


class Lost(Exception):
    """The process gave no answer: it ended, or it took too long and was ended."""


class DeleteWorker:
    """One process for one call of the tool. Its calls block: the bridge makes them in a thread."""

    def __init__(self) -> None:
        self._process = subprocess.Popen(
            [sys.executable, "-I", str(Path(__file__).with_name("explorer_items.py"))], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self._writing = threading.Lock()

    def ask(self, request: dict, limit: float | None = LOOK_S) -> dict:
        ending = threading.Timer(limit, self._process.kill) if limit is not None else None
        if ending is not None:
            ending.start()
        try:
            self.tell(json.dumps(request))
            answer = json.loads(self._process.stdout.readline())
        except (OSError, ValueError) as error:
            raise Lost from error
        finally:
            if ending is not None:
                ending.cancel()
        return answer

    def tell(self, line: str) -> None:
        with self._writing:
            self._process.stdin.write(line.encode() + b"\n")
            self._process.stdin.flush()

    def close(self) -> None:
        """No file is begun after this. One under way is finished, within ``STOP_S``."""
        try:
            self.tell("stop")
            self._process.stdin.close()
            self._process.wait(STOP_S)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            self._process.kill()
            self._process.wait()
        finally:
            self._process.stdout.close()


async def carried_out(worker: DeleteWorker, request: dict, word: Callable[[], str]) -> dict:
    """The answer to a request that takes long. ``word`` is "go", "hold" while the task is paused, or "stop"."""
    doing = asyncio.get_running_loop().run_in_executor(None, worker.ask, request, None)  # handed over now, not once the loop comes to it
    doing.add_done_callback(lambda done: done.cancelled() or done.exception())
    said = None  # the process may still hold, from a pause at the end of the request before
    try:
        while not doing.done():
            if (now := word()) != said:
                said = now
                worker.tell(now)
            await asyncio.wait({doing}, timeout=WATCH_S)
    except OSError as error:  # it ended by itself
        raise Lost from error
    return doing.result()


async def each_deleted(worker: DeleteWorker, items: list[dict], for_good: bool, word: Callable[[], str],
                       may_begin: Callable[[], Awaitable[bool]]) -> list[dict]:
    """Deletes these one after the other, and tells of each what came of it. None is begun unless each of them is still the item that
    was found.

    The process is given one at a time, right after ``may_begin``: that waits while the task is paused, and is False once it is not
    to go on. So none is begun after a pause, a stop or a new instruction was taken, however soon after."""
    if len(items) > 1 and (kept := (await carried_out(worker, {"do": "kept", "items": items, "for_good": for_good}, word))["each"]):
        return kept
    each: list[dict] = []
    for item in items:
        if not await may_begin():
            break
        try:
            each.append(await carried_out(worker, {"do": "delete", "item": item, "for_good": for_good}, word))
        except Lost:
            if len(items) == 1:
                raise
            each.append({"done": explorer_items.UNSURE})
        if not explorer_items.goes_on(each[-1]):
            break
    return each + [explorer_items.not_begun()] * (len(items) - len(each))
