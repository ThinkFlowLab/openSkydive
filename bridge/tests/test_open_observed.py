from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from openskydive_bridge import open_first, real_agent
from tests.test_close_window import ran
from tests.test_open_first import Toolkit, act, agent_with, authorizing


@pytest.mark.parametrize("change", ["active", "unknown", "behind", "different", "partial", "alias", "duplicate", "closed", "extra"])
def test_verify_the_exact_foreground_window(change: str) -> None:
    app = SimpleNamespace(display_name="Other" if change == "alias" else "Mousepad", id=7, is_running=change != "closed")
    row = SimpleNamespace(app_id=8 if change == "different" else 7,
                          app_is_foreground={"behind": False, "unknown": None}.get(change, True))
    catalogue = SimpleNamespace(windows=[row] * (2 if change == "extra" else 1), stop_reasons=["limit"] if change == "partial" else [])
    computer = SimpleNamespace(list_apps=lambda: [app] * (2 if change == "duplicate" else 1), list_windows=lambda app_name: catalogue)
    response = ran(open_first.foreground_code("Mousepad"), computer)
    assert (response["content"][0]["text"].strip() == "True") == (change == "active")


@pytest.mark.asyncio
@pytest.mark.parametrize("system,app,words", [("linux", "Mousepad", "open Mousepad"), ("darwin", "Calculator", "打开Calculator")])
@pytest.mark.parametrize("change", ["verified", "background", "error", "refused", "timeout", "ambiguous"])
async def test_a_failed_initial_read_is_not_a_second_launch(monkeypatch: pytest.MonkeyPatch, system: str, app: str, words: str, change: str) -> None:
    monkeypatch.setattr(real_agent.sys, "platform", system)
    toolkit = Toolkit(read="ComputerUseError: missing window", closed=f"'{app}' 0 window(s)", ok=False)
    sent, asked = [], []
    agent = agent_with(toolkit, sent)
    reply = SimpleNamespace(ok=change != "error", text={"ambiguous": "True\nFalse", "background": "False"}.get(change, "True\n"))
    check = AsyncMock(return_value="Stopped" if change == "refused" else reply)
    if change == "timeout":
        check.side_effect = TimeoutError
    monkeypatch.setattr(agent, "_bridge_look", check)
    answer = await agent.run(act(words), "c", lambda kind, data: None, authorizing(asked, words=words))
    assert len(asked) == len(toolkit.calls) == 1
    assert len(sent) == int(change != "verified")
    check.assert_awaited_once_with(open_first.foreground_code(app))
    if change == "verified":
        assert answer.startswith(open_first.only_answer(app, words))
    else:
        assert agent.given[1]["content"].startswith("ComputerUseError: missing window")


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["windows", "voice", "ordinary", "denied", "success", "expired"])
async def test_no_extra_check_outside_a_failed_typed_open(monkeypatch: pytest.MonkeyPatch, reason: str) -> None:
    monkeypatch.setattr(real_agent.sys, "platform", "win32" if reason == "windows" else "linux")
    hints = open_first.Hints()
    words = "open Mousepad"
    if reason == "voice":
        hints.remember(words, "Mousepad", True)
    toolkit = Toolkit(read='Window 4: "Mousepad".', closed="'Mousepad' 0 window(s)", ok=reason == "success")
    sent, asked = [], []
    agent = agent_with(toolkit, sent, hints=hints)
    if reason == "ordinary":
        words = "show Notes"
    if reason == "expired":
        monkeypatch.setattr(real_agent.code_loop, "PREPARE_LIMIT", 0)
    check = AsyncMock()
    monkeypatch.setattr(agent, "_bridge_look", check)
    refuse = "Stopped" if reason == "denied" else None
    await agent.run(act(words), "c", lambda kind, data: None, authorizing(asked, refuse=refuse, words=words))
    check.assert_not_awaited()
    assert len(sent) == int(reason != "success")


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["grant", "decline", "error"])
async def test_a_real_verification_checks_permission_for_the_read(monkeypatch: pytest.MonkeyPatch, change: str) -> None:
    monkeypatch.setattr(real_agent.sys, "platform", "linux")
    words = "open Mousepad"
    toolkit = Toolkit(read="ComputerUseError: missing window", closed="'Mousepad' 0 window(s)", ok=False)
    initial = toolkit.connection.call
    verified = []

    async def read(name: str, inputs: dict[str, str]) -> SimpleNamespace:
        if len(toolkit.listed) == 0:
            return await initial(name, inputs)
        verified.append(inputs["code"])
        return SimpleNamespace(isError=change == "error", content=[SimpleNamespace(type="text", text="True\n")])

    toolkit.connection.call = read
    sent = []
    agent = agent_with(toolkit, sent)
    check = authorizing([], words=words)
    code = open_first.foreground_code("Mousepad")

    async def allowed(script: str) -> str | None:
        return "Stopped" if change == "decline" and script == code else None

    check.may_look = allowed
    await agent.run(act(words), "c", lambda kind, data: None, check)
    assert verified == ([] if change == "decline" else [code])
    assert len(sent) == int(change != "grant")


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["cut", "budget", "place"])
async def test_verification_respects_the_original_deadline_and_request(monkeypatch: pytest.MonkeyPatch, reason: str) -> None:
    monkeypatch.setattr(real_agent.sys, "platform", "linux")
    agent = agent_with(Toolkit(), [])
    check = AsyncMock(return_value=SimpleNamespace(ok=True, text="True"))
    monkeypatch.setattr(agent, "_bridge_look", check)
    preparation = real_agent._Preparing(0 if reason == "budget" else 3)
    preparation.cut = reason == "cut"
    name = "place:downloads" if reason == "place" else "Mousepad"
    assert not await agent._verified_launch(name, preparation)
    check.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("remaining", [0.0, 0.5])
async def test_exact_cutoff_for_the_foreground_check(monkeypatch: pytest.MonkeyPatch, remaining: float) -> None:
    monkeypatch.setattr(real_agent.sys, "platform", "linux")
    agent = agent_with(Toolkit(), [])
    monkeypatch.setattr(real_agent, "time", SimpleNamespace(monotonic=lambda: 30.0))
    check = AsyncMock(return_value=SimpleNamespace(ok=True, text="True"))
    monkeypatch.setattr(agent, "_bridge_look", check)
    preparation = real_agent._Preparing(remaining)
    assert await agent._verified_launch("Mousepad", preparation) == (remaining > 0)
    assert check.await_count == int(remaining > 0)
