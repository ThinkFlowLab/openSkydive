"""Verify a lock in a temporary logind session on a GitHub-hosted X display."""

import os
import subprocess
import sys
from contextlib import closing

import pytest

from openskydive_bridge import x11
from openskydive_bridge.computer_lock import lock_for
from openskydive_bridge.computer_media import settled
from openskydive_bridge.local_agent import ANSWERS_WITHIN_S
from openskydive_bridge.protocol import Command
from tests.live_desktop import hosted, prompts
from tests.test_instant import _wait_for
from tests.test_local_answers import Told

PLATFORM = sys.platform


def probe(*args: str) -> str:
    return subprocess.check_output(args, timeout=3, text=True).strip()


def hint() -> str:
    return probe("loginctl", "show-session", "self", "-p", "LockedHint", "--value")


def confirmed(display: x11.Display, parent: int) -> bool:
    child = subprocess.run(["pgrep", "-P", str(parent), "-x", "i3lock"], capture_output=True, timeout=2, check=False)
    return child.returncode == 0 and display.pointer_taken() is True and hint() == "yes"


async def request_lock(app: Told, words: str) -> None:
    try:
        await app.session.handle(Command("start", {"task": "t", "text": words, "mode": "act"}))
        ended = await _wait_for(app._events, "done", "failed", "incomplete", timeout=ANSWERS_WITHIN_S + 1)
        assert not app.planner.queries and ended.type == "done", ended.fields
    finally:
        await app.session.close()


@pytest.mark.asyncio
async def test_linux_lock() -> None:
    if PLATFORM != "linux" or not hosted(os.environ) or not os.getenv("XDG_SESSION_ID"):
        raise RuntimeError("requires a fresh hosted Linux session")
    assert probe("loginctl", "show-session", "self", "-p", "Id", "--value") == os.environ["XDG_SESSION_ID"]
    lock = lock_for(PLATFORM, os.environ)
    assert lock is not None
    screen = x11.open_display()
    assert screen is not None
    with closing(screen), subprocess.Popen(["xss-lock", "--", "i3lock", "-n"]) as locker:
        try:
            assert settled(lambda: "xss-lock" in probe("systemd-inhibit", "--list", "--no-pager"))
            assert hint() == "no" and screen.pointer_taken() is False
            app = Told()
            app.session.use_lock(lock)
            words = prompts(os.environ["DESKTOP_LANGUAGE"])[-1]
            await request_lock(app, words)
            assert settled(lambda: confirmed(screen, locker.pid))
            print("Verified logind lock, i3lock and pointer grab for", words)
        finally:
            locker.terminate()
