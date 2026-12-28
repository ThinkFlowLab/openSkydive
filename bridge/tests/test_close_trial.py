from types import SimpleNamespace

import pytest

from tests import live_typed_close as trial
from tests.test_close_window import Desk, ran
from tests.test_typed_close import ready


@pytest.mark.asyncio
async def test_trial_refuses_a_personal_desktop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    with pytest.raises(RuntimeError, match="manual hosted"):
        await trial.test_close_app()


@pytest.mark.asyncio
@pytest.mark.parametrize("system,app", [("darwin", "Calculator"), ("win32", "Notepad")])
@pytest.mark.parametrize("language", ["en", "zh"])
@pytest.mark.parametrize("change", ["closed", "still_open", "different"])
async def test_only_the_named_prompt_gets_a_reply(monkeypatch: pytest.MonkeyPatch, system: str, app: str, language: str, change: str) -> None:
    desk = Desk(("one", app.lower() if system == "win32" else app, 7, 3), came=change)
    told = ready(monkeypatch, desk, system)
    words = trial.request(system, language)
    assert words == ("close " if language == "en" else "关闭") + app
    try:
        if change == "closed":
            await trial.confirm(told, app, words)
        else:
            with pytest.raises(AssertionError):
                await trial.confirm(told, "Other" if change == "different" else app, words)
        assert desk.closes == int(change != "different")
    finally:
        await told.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["closed", "still_open", "incomplete", "error"])
async def test_empty_list_proof_with_a_driver_notice(change: str) -> None:
    async def call(title: str, code: str) -> dict:
        catalogue = SimpleNamespace(windows=[1] if change == "still_open" else [],
                                    stop_reasons=["limit"] if change == "incomplete" else [])
        answer = ran(code, SimpleNamespace(list_windows=lambda app_name: catalogue))
        answer["content"][0]["text"] = "No visible windows observed for 'Notepad'.\n" + answer["content"][0]["text"]
        answer["isError"] = change == "error"
        return answer

    assert await trial.empty(SimpleNamespace(call=call), "Notepad") == (change == "closed")


@pytest.mark.asyncio
@pytest.mark.parametrize("language", ["en", "zh"])
async def test_similar_app_name_cannot_receive_confirmation(monkeypatch: pytest.MonkeyPatch, language: str) -> None:
    desk = Desk(("one", "Notepad", 7, 3))
    told = ready(monkeypatch, desk, "win32")
    monkeypatch.setattr("openskydive_bridge.session.question_for", lambda title: "Close the window of “Notepad++”?")
    try:
        with pytest.raises(AssertionError):
            await trial.confirm(told, "Notepad", trial.request("win32", language))
        assert desk.closes == 0
    finally:
        await told.session.close()
