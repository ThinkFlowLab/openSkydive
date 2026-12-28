"""A step that waits when the app disconnects does nothing."""

from dataclasses import replace

import pytest

from openskydive_bridge.agent_port import OnEvent
from openskydive_bridge.authorizer import INTERRUPTED, Authorizer
from openskydive_bridge.instant import Target
from openskydive_bridge.protocol import Command
from tests.test_scroll_commands import CHROME, Browser, Conversation, Desktop, _wait_for


@pytest.mark.parametrize("ended", [False, True])
@pytest.mark.parametrize("words", ["zoom in", "new tab", "scroll down"])
async def test_a_browser_command_needs_the_app_connected(monkeypatch: pytest.MonkeyPatch, words: str, ended: bool) -> None:
    def window() -> Target:
        if ended and said.session._running():
            said.session.input_ended()
        return CHROME

    browser = Browser()
    said = Conversation(monkeypatch, "darwin", Desktop(browser), instant_target=window)
    await said.session.handle(Command("start", {"task": "t", "text": words, "mode": "act"}))
    await _wait_for(said.events, "done", "failed", "stopped")
    assert bool(browser.pressed or browser.scrolled) is not ended
    assert not said.planner.queries
    await said.session.close()


@pytest.mark.parametrize("words", ["zoom in", "tab 3", "scroll down", "scroll up"])
async def test_a_disconnect_while_the_driver_gets_ready_sends_nothing(monkeypatch: pytest.MonkeyPatch, words: str) -> None:
    browser = Browser()
    said = Conversation(monkeypatch, "darwin", Desktop(browser))
    dispatch = Authorizer.before_dispatch

    def leave(authorize: Authorizer, *, cancelled: bool = False) -> str | None:
        said.session.input_ended()
        return dispatch(authorize, cancelled=cancelled)

    monkeypatch.setattr(Authorizer, "before_dispatch", leave)
    await said.session.handle(Command("start", {"task": "t", "text": words, "mode": "act"}))
    await _wait_for(said.events, "done", "failed", "stopped")
    assert not browser.pressed and not browser.scrolled and not said.planner.queries
    await said.session.close()


@pytest.mark.parametrize("ended, note", [(False, None), (True, INTERRUPTED)])
async def test_a_step_of_the_model_needs_the_app_connected_too(monkeypatch: pytest.MonkeyPatch, ended: bool, note: str | None) -> None:
    said = Conversation(monkeypatch, "darwin", Desktop(Browser()))
    notes: list[str | None] = []

    async def run(query: str, conversation_id: str, on_event: OnEvent, authorize: Authorizer) -> str:
        assert await authorize("Click Save", "app.click(at=(1, 1))") is None
        if ended:
            said.session.input_ended()
        notes.append(authorize.before_dispatch())
        return "done"

    monkeypatch.setattr(said.planner, "run", run)
    await said.say("save my work")
    assert notes == [note]
    await said.session.close()


@pytest.mark.parametrize("ended", [False, True])
async def test_a_missing_window_does_not_go_to_the_model_after_a_disconnect(monkeypatch: pytest.MonkeyPatch, ended: bool) -> None:
    browser = Browser()

    def window() -> Target | None:
        if not said.session._running():
            return CHROME
        if ended:
            said.session.input_ended()
        return replace(CHROME, small_window=7)

    said = Conversation(monkeypatch, "darwin", Desktop(browser), instant_target=window)
    await said.session.handle(Command("start", {"task": "t", "text": "zoom in", "mode": "act"}))
    await _wait_for(said.events, "done", "failed", "stopped")
    assert not browser.pressed and len(said.planner.queries) == int(not ended)
    await said.session.close()
