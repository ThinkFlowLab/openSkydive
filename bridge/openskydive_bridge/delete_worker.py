"""The process that looks into File Explorer's folders and deletes in them (explorer_items.py), and one deletion in it."""

import asyncio
import json
import logging
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger(__name__)

LOOK_S = 10.0  # a folder on a network that is gone would keep it for a minute
STOP_S = 3.0  # how long a stop waits for the file under way
WATCH_S = 0.05


class Lost(Exception):
    """The process gave no answer: it ended, or it took too long and was ended."""


class DeleteWorker:
    """One process for one deletion. Its calls block: the bridge makes them in a thread."""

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
    """The deletion's result. ``word`` is "go", "hold" while the task is paused, or "stop"."""
    doing = asyncio.ensure_future(asyncio.to_thread(worker.ask, request, None))
    said = "go"
    try:
        while not doing.done():
            if (now := word()) != said:
                said = now
                worker.tell(now)
            await asyncio.wait({doing}, timeout=WATCH_S)
    except OSError as error:  # it ended by itself
        raise Lost from error
    except asyncio.CancelledError:  # the task was stopped: no other file is begun
        doing.add_done_callback(lambda done: done.cancelled() or done.exception())
        raise
    return doing.result()
