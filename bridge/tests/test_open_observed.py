import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from openskydive_bridge import app_switch, open_first, real_agent
from openskydive_bridge.arbiter import Arbiter, pause_button, resume_button
from openskydive_bridge.authorizer import Authorizer
from openskydive_bridge.confirmation import Confirmations
from openskydive_bridge.gate import Gate
from openskydive_bridge.run import Run
from openskydive_bridge.scope import EveryApp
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
@pytest.mark.parametrize("system,app,words", [("darwin", "Mousepad", "open Mousepad"), ("darwin", "Calculator", "打开Calculator")])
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
    monkeypatch.setattr(real_agent.sys, "platform", "darwin")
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
    monkeypatch.setattr(real_agent.sys, "platform", "darwin")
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
    monkeypatch.setattr(real_agent.sys, "platform", "darwin")
    agent = agent_with(Toolkit(), [])
    monkeypatch.setattr(real_agent, "time", SimpleNamespace(monotonic=lambda: 30.0))
    check = AsyncMock(return_value=SimpleNamespace(ok=True, text="True"))
    monkeypatch.setattr(agent, "_bridge_look", check)
    agent._authorize = authorizing([])
    preparation = real_agent._Preparing(remaining)
    assert await agent._verified_launch("Mousepad", preparation) == (remaining > 0)
    assert check.await_count == int(remaining > 0)


@pytest.mark.asyncio
async def test_verified_open_requires_a_fresh_read_on_the_next_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(real_agent.sys, "platform", "darwin")
    toolkit = Toolkit(read="ComputerUseError: missing window", closed="'Mousepad' 0 window(s)", ok=False)
    sent = []
    agent = agent_with(toolkit, sent)
    monkeypatch.setattr(agent, "_bridge_look", AsyncMock(return_value=SimpleNamespace(ok=True, text="True")))
    for words in ("open Mousepad", "type Hello"):
        await agent.run(act(words), "c", lambda kind, data: None, authorizing([], words=words))
    assert len(sent) == 1
    assert agent.given[1]["content"] == (
        "(openSkydive opened Mousepad at the user's request. That task ended. "
        "Read the current Mousepad window before acting on it.)"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["active", "unknown", "wrong pid", "other window", "private", "wayland", "revoked", "restored", "no focus", "during", "late"])
async def test_x11_confirms_identity_without_a_driver_foreground_flag(monkeypatch: pytest.MonkeyPatch, change: str) -> None:
    monkeypatch.setattr(real_agent.sys, "platform", "linux")
    monkeypatch.setattr(app_switch.x11, "session_problem", lambda: "wayland" if change == "wayland" else None)
    words = "open Mousepad"
    toolkit = Toolkit(read="ComputerUseError: missing window", closed="'Mousepad' 0 window(s)", ok=False)
    sent, asked, checked = [], [], []
    agent = agent_with(toolkit, sent)
    check = authorizing(asked, words=words)

    permissions = []

    async def allowed(code: str) -> str | None:
        if code != open_first.foreground_code("Mousepad"):
            return None
        permissions.append(code)
        if change == "during" and len(permissions) == 2:
            return "denied"
        if change == "late" and len(permissions) == 3:
            return "denied"
        if change == "restored" and len(permissions) == 1:
            return "denied"
        return "denied" if change == "private" or (change == "revoked" and checked) else None

    check.may_look = allowed
    target = app_switch.LinuxTarget(10, 4, "mousepad", ("mousepad", "Mousepad"))

    def lookup(name: str) -> app_switch.LinuxSwitch | None:
        checked.append(name)
        front = {"wrong pid": (10, 6), "other window": (7, 4)}.get(change, (10, 4))
        return None if change == "unknown" else app_switch.LinuxSwitch(name, target, front)

    monkeypatch.setattr(app_switch, "first_focus", lambda: change != "no focus")
    monkeypatch.setattr(app_switch, "_linux_window", lookup)
    answer = await agent.run(act(words), "c", lambda kind, data: None, check)
    assert len(asked) == len(toolkit.calls) == 1
    assert checked == ([] if change in ("private", "wayland", "restored", "no focus", "during") else ["mousepad"])
    assert len(sent) == int(change != "active")
    if change == "active":
        assert answer.startswith(open_first.only_answer("Mousepad", words))


@pytest.mark.asyncio
@pytest.mark.parametrize("opening,hint", [("Calculator", "given"), (None, "typed")])
async def test_only_a_typed_launch_can_request_verification(monkeypatch: pytest.MonkeyPatch, opening: str | None, hint: str) -> None:
    agent = agent_with(Toolkit(), [])
    verify = AsyncMock(return_value=True)
    monkeypatch.setattr(agent, "_verified_launch", verify)
    assert not await agent._opened_after_read(False, "Error", opening, hint, real_agent._Preparing(1))
    verify.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("immediate", [False, True])
async def test_pause_invalidates_an_inflight_confirmation(monkeypatch: pytest.MonkeyPatch, immediate: bool) -> None:
    monkeypatch.setattr(real_agent.sys, "platform", "darwin")
    run, confirmations = Run("t1", lambda event: None), Confirmations()
    arbiter = Arbiter(lambda: confirmations.waiting)
    arbiter.begin(run.say)
    check = Authorizer(run, Gate("act", EveryApp()), confirmations, arbiter,
                       on_refused=lambda title, code: None, acts_on_apps=True)
    check.asked_for = "open Mousepad"
    toolkit = Toolkit(read="ComputerUseError: missing window", closed="'Mousepad' 0 window(s)", ok=False)
    sent = []
    agent = agent_with(toolkit, sent)
    paused = asyncio.Event()

    async def verify(code: str) -> SimpleNamespace:
        arbiter.signal(pause_button("Paused"))
        if immediate:
            arbiter.signal(resume_button())
        paused.set()
        return SimpleNamespace(ok=True, text="True")

    monkeypatch.setattr(agent, "_bridge_look", verify)
    task = asyncio.create_task(agent.run(act(check.asked_for), "c", lambda kind, data: None, check))
    await asyncio.wait_for(paused.wait(), 2)
    if not immediate:
        assert not sent and not task.done()
        arbiter.signal(resume_button())
    answer = await asyncio.wait_for(task, 2)
    assert len(sent) == 1 and len(toolkit.calls) == 1
    assert "Opened Mousepad" not in answer
