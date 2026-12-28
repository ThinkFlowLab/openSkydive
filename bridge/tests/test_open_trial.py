from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from openskydive_bridge import session
from openskydive_bridge.agent_port import Authorize
from openskydive_bridge.open_first import UNFINISHED_NOTE, noted
from tests import live_open as trial


@pytest.mark.asyncio
async def test_personal_desktop_refuses_the_open_trial(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    with pytest.raises(RuntimeError, match="manual hosted"):
        await trial.test_open_app()


@pytest.mark.parametrize("system,app", [("linux", "Mousepad"), ("darwin", "Calculator"), ("win32", "Notepad")])
@pytest.mark.parametrize("language", ["en", "zh"])
def test_open_request(system: str, app: str, language: str) -> None:
    assert trial.request(system, language) == (app, ("open " if language == "en" else "打开") + app)


@pytest.mark.asyncio
@pytest.mark.parametrize("problem", ["planner", "behind", "already open", "wrong reply", "no permission", "ok"])
async def test_only_a_new_foreground_window_counts(monkeypatch: pytest.MonkeyPatch, problem: str) -> None:
    async def open_now(query: str, conversation_id: str, event: object, check: Authorize) -> str:
        if problem != "no permission":
            await check("Open Calculator", "open")
        return "Opened Notes." if problem == "wrong reply" else "Opened Calculator."

    run = AsyncMock(side_effect=open_now)

    def fake_agent(driver: object, sent: list[str]) -> SimpleNamespace:
        if problem == "planner":
            sent.append("open Calculator")
        return SimpleNamespace(run=run, given=None)

    states = iter([problem == "already open", problem != "behind"])
    monkeypatch.setattr(trial, "in_front", lambda app: next(states))
    monkeypatch.setattr(trial, "agent_with", fake_agent)
    monkeypatch.setattr(trial, "settled", lambda check: check())
    if problem == "ok":
        await trial.verify(object(), "Calculator", "open Calculator")
    else:
        with pytest.raises(AssertionError):
            await trial.verify(object(), "Calculator", "open Calculator")
    assert run.await_count == int(problem != "already open")


@pytest.mark.parametrize("reason", ["no foreground", "timeout", "accessibility", "unknown"])
def test_failed_read_exposes_only_fixed_diagnostics(reason: str) -> None:
    seen = SimpleNamespace(given=({}, {"content": "personal text " + reason}))
    result = trial.category(seen.given)
    assert result == reason
    assert "personal" not in result
    assert trial.category(None) == "no reply"


def test_launch_note_cannot_supply_the_error_category() -> None:
    text = "launch returned an error" + noted(UNFINISHED_NOTE, "Mousepad")
    assert trial.category(({}, {"content": text})) == "unknown"


@pytest.mark.asyncio
@pytest.mark.parametrize("language", ["en", "zh"])
@pytest.mark.parametrize("system", ["win32", "linux", "darwin"])
async def test_platform_handoffs(monkeypatch: pytest.MonkeyPatch, language: str, system: str) -> None:
    monkeypatch.setattr(session, "PLATFORM", system)
    app, _ = trial.request(system, language)
    words = await trial.handoffs(system, language, app)
    english = language == "en"
    hide = ("hide " if english else "隐藏") + app
    close = ("close " if english else "关闭") + app
    assert words == {"win32": [hide], "linux": [hide, close], "darwin": []}[system]
