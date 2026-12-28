"""Close one empty window in a disposable hosted login."""

import os
import subprocess
import sys

import pytest

from openskydive_bridge import app_switch, close_app, foreground
from openskydive_bridge.computer_media import settled
from openskydive_bridge.driver import Driving
from openskydive_bridge.protocol import Command
from openskydive_bridge.real_desktop import ComputerUseDesktop
from tests.live_desktop import hosted
from tests.live_windows_switch import active_app
from tests.test_local_answers import Told, _wait_for

APPS = {"darwin": "Calculator", "win32": "Notepad"}


def request(system: str, language: str) -> str:
    return {"en": "close ", "zh": "关闭"}[language] + APPS[system]


def launch(app: str) -> None:
    if sys.platform == "win32":
        view = foreground.app_shower(sys.platform)
        assert isinstance(view, foreground.WindowsShow) and view.named_window(app) is None
        os.startfile("notepad.exe")
        assert settled(lambda: active_app(view, app))
    else:
        assert app_switch.lookup(app) is None
        subprocess.run(["/usr/bin/open", "-a", app], check=True, timeout=5)
        front = foreground.MacForeground()
        assert settled(lambda: (target := app_switch.lookup(app)) is not None and front.front() == target.pid)


async def confirm(trial: Told, app: str, words: str) -> None:
    await trial.session.handle(Command("start", {"task": "t", "text": words, "mode": "act"}))
    prompt = await _wait_for(trial._events, "confirm", "failed", "done", timeout=12)
    assert prompt.type == "confirm" and f"“{app}”" in prompt.fields["question"]
    await trial.session.handle(Command("answer", {"id": prompt.fields["id"], "allow": True}))
    result = await _wait_for(trial._events, "done", "failed", "incomplete", timeout=12)
    assert result.type == "done" and app.casefold() in result.fields["summary"].casefold()
    assert sum(event.type == "confirm" for event in trial._events) == 1
    assert not trial.planner.queries


async def empty(desktop: ComputerUseDesktop, app: str) -> bool:
    code = f"""cat = computer.list_windows(app_name={app!r})
print({close_app.MARK!r}, 'closed' if not cat.windows and not cat.stop_reasons else 'unsure')"""
    return close_app.came_of(await desktop.call("Check the window list", code)) == close_app.CLOSED


@pytest.mark.asyncio
async def test_close_app() -> None:
    if not hosted(os.environ) or sys.platform not in APPS:
        raise RuntimeError("requires a manual hosted login")
    app = APPS[sys.platform]
    words = request(sys.platform, os.environ["DESKTOP_LANGUAGE"])
    trial = Told()
    desktop = ComputerUseDesktop()
    trial.session._driving = Driving(desktop, lambda _: None)
    try:
        await desktop.prepare()
        launch(app)
        query = close_app.find_code((close_app.plain(app),))
        before = close_app.found_in(await desktop.call(close_app.FIND_TITLE, query))
        assert before.what == close_app.ONE and before.app.casefold() == app.casefold()
        await confirm(trial, app, words)
        assert await empty(desktop, app)
        print("Verified one prompt, zero planner calls and no remaining window for", words)
    finally:
        await trial.session.close()
        await desktop.close()
