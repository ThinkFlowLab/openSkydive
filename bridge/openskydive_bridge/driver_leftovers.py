"""Whether a driver whose server ended has left anything running that could still act.

The server starts a worker that runs the model's code. When the server ends by itself, Windows ends the worker with it (a
job that the server holds). On macOS and Linux the worker is a process group of its own. It is told that its server is gone
and takes no more SDK actions, but code that is busy, or that acts through another program, goes on. So it is looked for
by the mark that the server got in its environment and handed on. An app that the driver opened has the mark too and is
left alone: only the driver's own processes, and what shares their group, are ended, as the driver's own reset does.
"""

import asyncio
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

MARK = "OPENSKYDIVE_DRIVER_MARK"
LEAVES_S = 0.5  # how long the worker has to end by itself, which it does at once when idle
KILLED_S = 2.0  # how long one that was killed may take to be gone


async def gone(mark: str, clean: bool) -> bool:
    """Ends what the server with this mark left. False when that cannot be told: no other driver may start then.
    ``clean``: the server's process was seen to end."""
    if sys.platform == "win32":
        return clean
    return await asyncio.to_thread(_gone, mark)


def _gone(mark: str) -> bool:
    # Its environment has to be found as the worker's would be: else none found would say nothing.
    probe = subprocess.Popen([sys.executable, "-I", "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE,
                             env={**os.environ, MARK: mark}, start_new_session=True)
    try:
        groups: set[int] = set()
        began = time.monotonic()
        while (waited := time.monotonic() - began) < LEAVES_S + KILLED_S:
            marked = _marked(mark)
            if marked.pop(probe.pid, None) is None:
                return False
            groups |= {group for group, words in marked.values() if _drivers(words)}
            left = {group for group, _ in marked.values()} & groups
            if not left:
                return True
            if waited >= LEAVES_S:
                for group in left:
                    try:
                        os.killpg(group, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
            time.sleep(0.05)
        return False
    except (OSError, subprocess.SubprocessError):
        return False
    finally:
        probe.communicate()


def _drivers(words: list[str]) -> bool:
    return any(word.split(".")[0] == "computer_use_mcp" or word.endswith("driver_exec.py") for word in words)


def _marked(mark: str) -> dict[int, tuple[int, list[str]]]:
    """The group and the command of each process of this user with the mark in its environment."""
    wanted = f"{MARK}={mark}"
    if sys.platform == "darwin":
        with_environment = _ps("-E", "-o", "pid=,pgid=,command=")
        commands = {int(pid): command.split() for pid, command in _ps("-o", "pid=,command=", parts=2)}
        return {int(pid): (int(group), commands.get(int(pid), [])) for pid, group, text in with_environment
                if wanted in text.split()}
    found = {}
    for process in Path("/proc").iterdir():
        if process.name.isdigit():
            try:
                if wanted.encode() in (process / "environ").read_bytes().split(b"\0"):
                    words = (process / "cmdline").read_bytes().decode(errors="replace").split("\0")
                    found[int(process.name)] = os.getpgid(int(process.name)), words
            except OSError:  # another user's, or gone meanwhile
                continue
    return found


def _ps(*asked: str, parts: int = 3) -> list[list[str]]:
    said = subprocess.run(["/bin/ps", "-ww", "-U", str(os.getuid()), *asked], capture_output=True, text=True,
                          errors="replace", timeout=5, check=True).stdout
    return [line.split(None, parts - 1) for line in said.splitlines() if len(line.split(None, parts - 1)) == parts]
