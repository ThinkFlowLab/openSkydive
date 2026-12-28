"""Verify one launch in a fresh hosted login."""

import os
import sys

import pytest

from openskydive_bridge import app_hide, app_switch, foreground
from openskydive_bridge.computer_media import settled
from openskydive_bridge.open_first import only_answer
from openskydive_bridge.real_desktop import ComputerUseDesktop
from tests.live_desktop import hosted
from tests.live_windows_places import Driver, Folders, first_request
from tests.live_windows_switch import active_app
from tests.test_local_answers import Told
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
    answer = await agent.run(act(words), "c", lambda kind, data: None, first_request(asked, words))
    active = settled(lambda: in_front(app))
    if sent:
        print("First look", marks, "foreground", active, "driver category", category(agent.given))
    assert (len(sent), len(asked)) == (0, 1)
    assert answer.startswith(only_answer(app, words)), answer
    assert active
    print("Verified foreground app and zero planner calls for", words)


async def handoffs(system: str, language: str, app: str) -> list[str]:
    requests = []
    if system in {"win32", "linux"}:
        requests.append(("hide " if language == "en" else "隐藏") + app)
    if system == "linux":
        requests.append(("close " if language == "en" else "关闭") + app)
    for words in requests:
        trial = Told()
        trial.session.use_hide(app_hide.for_platform(system))
        await trial.says(words)
        assert len(trial.planner.queries) == 1 and trial.planner.queries[0].endswith(words)
        assert not trial.desktop.calls and "confirm" not in trial.kinds
    return requests


@pytest.mark.asyncio
async def test_open_app() -> None:
    if not hosted(os.environ):
        raise RuntimeError("requires a manual hosted login")
    app, words = request(sys.platform, os.environ["DESKTOP_LANGUAGE"])
    desktop = ComputerUseDesktop()
    try:
        await desktop.prepare()
        await verify(desktop._connected(), app, words)
        for handed in await handoffs(sys.platform, os.environ["DESKTOP_LANGUAGE"], app):
            print("Verified one planner handoff for", handed)
    finally:
        await desktop.close()
