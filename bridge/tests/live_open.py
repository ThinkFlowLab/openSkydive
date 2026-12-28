"""Verify one launch in a fresh hosted login."""

import os
import sys
import time
from unittest.mock import patch

import pytest

from openskydive_bridge import app_switch, foreground
from openskydive_bridge.computer_media import settled
from openskydive_bridge.open_first import only_answer
from openskydive_bridge.real_desktop import ComputerUseDesktop
from tests.live_desktop import hosted
from tests.live_windows_places import Driver, Folders, first_request
from tests.live_windows_switch import active_app
from tests.test_open_first import act, agent_with


def request(system: str, language: str) -> tuple[str, str]:
    name = {"darwin": "Calculator", "linux": "Mousepad", "win32": "Notepad"}[system]
    return name, {"en": "open ", "zh": "打开"}[language] + name


def in_front(app: str) -> bool:
    if sys.platform == "win32":
        view = foreground.app_shower(sys.platform)
        assert isinstance(view, foreground.WindowsShow)
        return active_app(view, app)
    if sys.platform == "darwin":
        target = app_switch.lookup(app)
        return target is not None and foreground.MacForeground().front() == target.pid
    window = app_switch._linux_window(app.casefold())
    return window is not None and window.original == (window.target.window, window.target.pid)


def category(given: tuple[dict, dict] | None) -> str:
    if given is None:
        return "no reply"
    reply = given[1]["content"].partition("\n(openSkydive made this call")[0].casefold()
    reasons = ("no foreground", "timeout", "accessibility", "no window", "not running", "not found",
               "unavailable", "stale", "permission", "could not", "behind", "did not finish")
    return next((reason for reason in reasons if reason in reply), "unknown")


async def verify(connection: Driver, app: str, words: str) -> None:
    assert not in_front(app)
    sent, asked = [], []
    agent = agent_with(Folders(connection), sent)
    marks = []
    agent._mark = lambda event, **fields: marks.append(fields) if event == "first_look" else None
    start = time.monotonic()
    original = app_switch._linux_window
    def observed(name: str) -> app_switch.LinuxSwitch | None:
        match = original(name)
        display = app_switch.x11.open_display()
        if display:
            try:
                print("Focus probe", time.monotonic() - start, "lookup", match, "active", display.cardinals(display.root, "_NET_ACTIVE_WINDOW"), "windows", display.cardinals(display.root, "_NET_CLIENT_LIST"))
            finally:
                display.close()
        return match
    with patch.object(app_switch, "_linux_window", observed):
        answer = await agent.run(act(words), "c", lambda kind, data: None, first_request(asked, words))
        print("Ended at", time.monotonic() - start)
        active = settled(lambda: in_front(app))
    if sent:
        print("First look", marks, "foreground", active, "driver category", category(agent.given))
    assert (len(sent), len(asked)) == (0, 1)
    assert answer.startswith(only_answer(app, words)), answer
    assert active
    print("Verified foreground app and zero planner calls for", words)


@pytest.mark.asyncio
async def test_open_app() -> None:
    if not hosted(os.environ):
        raise RuntimeError("requires a manual hosted login")
    app, words = request(sys.platform, os.environ["DESKTOP_LANGUAGE"])
    desktop = ComputerUseDesktop()
    try:
        await desktop.prepare()
        await verify(desktop._connected(), app, words)
    finally:
        await desktop.close()
