"""Desktop appearance commands with simulated consent and no Apple events."""

import asyncio
import threading
import subprocess
from collections.abc import Callable
from unittest.mock import Mock

import pytest

from openskydive_bridge import mac_automation as mac
from openskydive_bridge import local_agent
from openskydive_bridge.agent_port import Authorize, OnEvent
from openskydive_bridge.authorizer import Authorizer
from openskydive_bridge.computer_appearance import appearance_control
from openskydive_bridge.hands_off import HandsOff
from openskydive_bridge.protocol import Command
from tests.test_instant import RecordingPlanner
from tests.test_local_answers import Told, _wait_for

pytestmark = pytest.mark.asyncio


def trial(monkeypatch: pytest.MonkeyPatch, consent: mac.Consent, mode: str) -> tuple[Told, list[str]]:
    told = Told(mode=mode)
    calls: list[str] = []
    monkeypatch.setattr(mac, "theme_permission", lambda allowed: calls.append("check") or consent)
    monkeypatch.setattr(mac, "permission", lambda name, ask: calls.append("prompt" if ask else "probe") or mac.Consent.GRANTED)
    monkeypatch.setattr(mac, "change_theme", lambda dark, allowed: allowed() and calls.append(str(dark)) is None)
    told.session.use_appearance(appearance_control("darwin", {}))
    return told, calls


@pytest.mark.parametrize("mode", ["act", "dry", "guide"])
async def test_mac_appearance_without_the_planner(monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    told, calls = trial(monkeypatch, mac.Consent.GRANTED, mode)
    await told.says("dark mode on", "关闭深色模式")
    assert not told.planner.queries
    assert calls == (["check", "True", "check", "False"] if mode == "act" else [])


@pytest.mark.parametrize("words", ["dark mode on", "打开深色模式"])
@pytest.mark.parametrize("allow", [True, False])
async def test_the_explanation_precedes_the_mac_prompt(monkeypatch: pytest.MonkeyPatch, words: str, allow: bool) -> None:
    told, calls = trial(monkeypatch, mac.Consent.PROMPT, "act")
    await told.session.handle(Command("start", {"task": "t", "text": words, "mode": "act"}))
    question = await _wait_for(told._events, "confirm", "done", "failed")
    assert question.type == "confirm" and "System Events" in question.fields["question"]
    assert calls == ["check"]
    await told.session.handle(Command("answer", {"id": question.fields["id"], "allow": allow}))
    await _wait_for(told._events, "done")
    assert calls == (["check", "prompt", "True"] if allow else ["check"])
    assert not told.planner.queries
    await told.session.close()


@pytest.mark.parametrize("consent", [mac.Consent.DENIED, mac.Consent.UNAVAILABLE, mac.Consent.NOT_RUNNING])
async def test_mac_permission_failure_hands_off_once(monkeypatch: pytest.MonkeyPatch, consent: mac.Consent) -> None:
    told, calls = trial(monkeypatch, consent, "act")
    await told.says("dark mode on")
    assert calls == ["check"] and len(told.planner.queries) == 1
    assert "System Events" in told.said[0]


async def test_mac_denial_after_the_prompt_hands_off_once(monkeypatch: pytest.MonkeyPatch) -> None:
    told, calls = trial(monkeypatch, mac.Consent.PROMPT, "act")
    monkeypatch.setattr(mac, "permission", lambda name, ask: calls.append("prompt") or mac.Consent.DENIED)
    await told.session.handle(Command("start", {"task": "t", "text": "打开深色模式", "mode": "act"}))
    question = await _wait_for(told._events, "confirm", "done")
    assert question.type == "confirm"
    await told.session.handle(Command("answer", {"id": question.fields["id"], "allow": True}))
    await _wait_for(told._events, "done")
    assert calls == ["check", "prompt"] and len(told.planner.queries) == 1
    await told.session.close()


@pytest.mark.parametrize("consent", [mac.Consent.DENIED, mac.Consent.GRANTED])
async def test_private_mode_during_preflight_cancels_both_paths(monkeypatch: pytest.MonkeyPatch, consent: mac.Consent) -> None:
    told, calls = trial(monkeypatch, consent, "act")
    started, release = threading.Event(), threading.Event()

    def check(allowed: Callable[[], bool]) -> mac.Consent:
        started.set()
        assert release.wait(5)
        return consent

    monkeypatch.setattr(mac, "theme_permission", check)
    try:
        await told.session.handle(Command("start", {"task": "t", "text": "dark mode on", "mode": "act"}))
        assert await asyncio.to_thread(started.wait, 2)
        for value in (True, False):
            change = Command("private_mode", {"on": value})
            told.session.arrived(change)
            await told.session.handle(change)
        release.set()
        await _wait_for(told._events, "done", "failed")
        assert not calls and not told.planner.queries
    finally:
        release.set()
        await told.session.close()


@pytest.mark.parametrize("background", [True, False])
async def test_handoff_respects_the_background_setting(monkeypatch: pytest.MonkeyPatch, background: bool) -> None:
    told, calls = trial(monkeypatch, mac.Consent.DENIED, "act")
    monkeypatch.setattr(Authorizer, "bring_forward_with", lambda self, show: calls.append("foreground"))
    await told.session.handle(Command("start", {"task": "t", "text": "dark mode on", "mode": "act", "background": background}))
    await _wait_for(told._events, "done")
    assert calls == (["check"] if background else ["check", "foreground"])
    assert len(told.planner.queries) == 1
    await told.session.close()


async def test_permission_lost_before_sending_the_script_hands_off_once(monkeypatch: pytest.MonkeyPatch) -> None:
    told = Told()
    monkeypatch.setattr(mac, "theme_permission", lambda allowed: mac.Consent.GRANTED)
    monkeypatch.setattr(mac, "permission", lambda name, ask: mac.Consent.DENIED)
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: pytest.fail("ran a script"))
    told.session.use_appearance(appearance_control("darwin", {}))
    await told.says("dark mode on")
    assert len(told.planner.queries) == 1


async def test_an_uncertain_script_result_never_hands_off(monkeypatch: pytest.MonkeyPatch) -> None:
    told = Told()
    monkeypatch.setattr(mac, "permission", lambda name, ask: mac.Consent.GRANTED)
    monkeypatch.setattr(subprocess, "run", Mock(return_value=subprocess.CompletedProcess([], 0, stdout="unknown")))
    told.session.use_appearance(appearance_control("darwin", {}))
    await told.says("dark mode on")
    assert "failed" in told.kinds and not told.planner.queries


class WaitingPlanner(RecordingPlanner):
    def __init__(self) -> None:
        super().__init__()
        self.started, self.release = asyncio.Event(), asyncio.Event()
        self.steered: list[str] = []
        self.changes: list[str] = []

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        self.started.set()
        await self.release.wait()
        return "Kept light mode."

    def steer(self, text: str) -> bool:
        self.steered.append(text)
        return True

    def hold_changed(self, event: str, by: str) -> None:
        self.changes.append(event)


async def test_the_planner_receives_changes_after_handoff(monkeypatch: pytest.MonkeyPatch) -> None:
    told, calls = trial(monkeypatch, mac.Consent.DENIED, "act")
    planner = WaitingPlanner()
    told.session._agent = planner
    try:
        await told.session.handle(Command("start", {"task": "t", "text": "dark mode on", "mode": "act"}))
        await asyncio.wait_for(planner.started.wait(), 2)
        for action in ("pause", "resume"):
            await told.session.handle(Command(action, {"task": "t"}))
        await told.session.handle(Command("follow_up", {"task": "t", "text": "Leave it alone", "steer": True}))
        assert (await _wait_for(told._events, "steer")).fields["state"] == "taken"
        assert len(planner.steered) == 1 and "Leave it alone" in planner.steered[0]
        assert len(planner.changes) == 2 and calls == ["check"]
        assert told.session._instant_agent.aloud("Kept light mode.", "") == "Kept light mode."
    finally:
        planner.release.set()
        await told.session.close()


async def test_desktop_permission_epoch_counts_interruptions_and_gates_pending_input(monkeypatch: pytest.MonkeyPatch) -> None:
    told, calls = trial(monkeypatch, mac.Consent.PROMPT, "act")
    planner = WaitingPlanner()
    told.session._agent = planner
    try:
        await told.session.handle(Command("start", {"task": "t", "text": "dark mode on", "mode": "act"}))
        await _wait_for(told._events, "confirm")
        assert told.session._desktop_epoch() == 0
        await told.session.handle(Command("follow_up", {"task": "t", "text": "Leave it alone", "steer": True}))
        assert (await _wait_for(told._events, "steer")).fields["state"] == "not_taken"
        await told.session.handle(Command("pause", {"task": "t"}))
        assert told.session._desktop_epoch() is None
        await told.session.handle(Command("resume", {"task": "t"}))
        assert told.session._desktop_epoch() == 1
        await told.session.handle(Command("private_mode", {"on": True}))
        assert told.session._desktop_epoch() is None
        await told.session.handle(Command("private_mode", {"on": False}))
        assert told.session._desktop_epoch() == 2
        assert not planner.steered and not planner.changes and calls == ["check"]
    finally:
        planner.release.set()
        await told.session.close()


@pytest.mark.parametrize("consent", [mac.Consent.GRANTED, mac.Consent.DENIED])
@pytest.mark.parametrize("interrupt", ["resume", "private", "stop"])
async def test_input_at_the_native_dialog_requires_resume(monkeypatch: pytest.MonkeyPatch, consent: mac.Consent, interrupt: str) -> None:
    told, calls = trial(monkeypatch, mac.Consent.PROMPT, "act")
    started, release = threading.Event(), threading.Event()
    paused = asyncio.Event()
    admit = told.session._arbiter.admit

    async def wait_for_resume() -> None:
        if told.session._arbiter.paused:
            paused.set()
        await admit()

    monkeypatch.setattr(told.session._arbiter, "admit", wait_for_resume)
    now = [100.0]
    hands = HandsOff(lambda: 0.0 if now[0] == 104 else 100.0, lambda: now[0])
    monkeypatch.setattr(told.session, "_hands_off", hands)

    def answer(name: str, ask: bool) -> mac.Consent:
        started.set()
        assert release.wait(5)
        return consent

    monkeypatch.setattr(mac, "permission", answer)
    try:
        await told.session.handle(Command("private_mode", {"on": True}))
        await told.session.handle(Command("private_mode", {"on": False}))
        await told.session.handle(Command("start", {"task": "t", "text": "dark mode on", "mode": "act"}))
        question = await _wait_for(told._events, "confirm")
        await told.session.handle(Command("answer", {"id": question.fields["id"], "allow": True}))
        assert await asyncio.to_thread(started.wait, 2)
        now[0] = 104.0
        await _wait_for(told._events, "paused")
        now[0] = 106.0
        release.set()
        await asyncio.wait_for(paused.wait(), timeout=2)
        assert calls == ["check"] and not told.planner.queries
        if interrupt == "private":
            for value in (True, False):
                change = Command("private_mode", {"on": value})
                told.session.arrived(change)
                await told.session.handle(change)
        await told.session.handle(Command("stop" if interrupt == "stop" else "resume", {"task": "t"}))
        if interrupt != "stop":
            await _wait_for(told._events, "done")
        assert calls == (["check", "True"] if interrupt == "resume" and consent is mac.Consent.GRANTED else ["check"])
        assert len(told.planner.queries) == int(interrupt == "resume" and consent is mac.Consent.DENIED)
    finally:
        release.set()
        await told.session.close()


async def test_an_explicit_pause_during_the_native_dialog_cancels_the_change(monkeypatch: pytest.MonkeyPatch) -> None:
    told, calls = trial(monkeypatch, mac.Consent.PROMPT, "act")
    started, release = threading.Event(), threading.Event()

    def answer(name: str, ask: bool) -> mac.Consent:
        started.set()
        assert release.wait(5)
        return mac.Consent.GRANTED

    monkeypatch.setattr(mac, "permission", answer)
    try:
        await told.session.handle(Command("start", {"task": "t", "text": "dark mode on", "mode": "act"}))
        question = await _wait_for(told._events, "confirm")
        await told.session.handle(Command("answer", {"id": question.fields["id"], "allow": True}))
        assert await asyncio.to_thread(started.wait, 2)
        await told.session.handle(Command("pause", {"task": "t"}))
        release.set()
        await _wait_for(told._events, "done")
        assert not told.planner.queries and calls == ["check"]
    finally:
        release.set()
        await told.session.close()


@pytest.mark.parametrize("interrupt", ["stop", "timeout"])
async def test_no_late_launch_after_a_permission_probe(
        monkeypatch: pytest.MonkeyPatch, pass_time: Callable[[float], None], interrupt: str) -> None:
    told = Told()
    started, release, finished = threading.Event(), threading.Event(), threading.Event()
    launches = Mock()
    probe = mac.theme_permission

    def watched(allowed: Callable[[], bool]) -> mac.Consent:
        try:
            return probe(allowed)
        finally:
            finished.set()

    def delayed(name: str, ask: bool) -> mac.Consent:
        started.set()
        assert release.wait(5)
        return mac.Consent.NOT_RUNNING

    monkeypatch.setattr(mac, "permission", delayed)
    monkeypatch.setattr(mac, "theme_permission", watched)
    monkeypatch.setattr(subprocess, "run", launches)
    told.session.use_appearance(appearance_control("darwin", {}))
    try:
        await told.session.handle(Command("start", {"task": "t", "text": "dark mode on", "mode": "act"}))
        assert await asyncio.to_thread(started.wait, 2)
        if interrupt == "stop":
            await told.session.handle(Command("stop", {"task": "t"}))
            await _wait_for(told._events, "stopped")
        else:
            pass_time(local_agent.ANSWERS_WITHIN_S)
            await _wait_for(told._events, "done", "failed")
        release.set()
        assert await asyncio.to_thread(finished.wait, 2)
        launches.assert_not_called()
        assert len(told.planner.queries) == int(interrupt == "timeout")
    finally:
        release.set()
        await told.session.close()


async def test_an_active_permission_probe_can_launch_system_events_once(monkeypatch: pytest.MonkeyPatch) -> None:
    told = Told()
    checks = Mock(side_effect=[mac.Consent.NOT_RUNNING, mac.Consent.GRANTED, mac.Consent.GRANTED])
    commands = Mock(return_value=subprocess.CompletedProcess([], 0, stdout="true"))
    monkeypatch.setattr(mac, "permission", checks)
    monkeypatch.setattr(subprocess, "run", commands)
    told.session.use_appearance(appearance_control("darwin", {}))
    await told.says("dark mode on")
    assert [call.args[0][0] for call in commands.call_args_list] == ["/usr/bin/open", "/usr/bin/osascript"]
    assert not told.planner.queries and "done" in told.kinds


@pytest.mark.parametrize("interrupt", ["pause", "private", "stop"])
async def test_interrupt_after_explanation_before_native_prompt(monkeypatch: pytest.MonkeyPatch, interrupt: str) -> None:
    told, calls = trial(monkeypatch, mac.Consent.PROMPT, "act")
    queued, release = asyncio.Event(), asyncio.Event()
    run = asyncio.to_thread

    async def delayed(function: Callable[..., object], *args: object) -> object:
        queued.set()
        await release.wait()
        return await run(function, *args)

    try:
        await told.session.handle(Command("start", {"task": "t", "text": "dark mode on", "mode": "act"}))
        question = await _wait_for(told._events, "confirm")
        monkeypatch.setattr(asyncio, "to_thread", delayed)
        await told.session.handle(Command("answer", {"id": question.fields["id"], "allow": True}))
        await asyncio.wait_for(queued.wait(), 2)
        if interrupt == "private":
            for value in (True, False):
                change = Command("private_mode", {"on": value})
                told.session.arrived(change)
                await told.session.handle(change)
        else:
            await told.session.handle(Command(interrupt, {"task": "t"}))
            if interrupt == "pause":
                await told.session.handle(Command("resume", {"task": "t"}))
        release.set()
        await _wait_for(told._events, "done", "stopped", "failed")
        assert calls == ["check"] and not told.planner.queries
    finally:
        release.set()
        await told.session.close()


@pytest.mark.parametrize("consent", [mac.Consent.GRANTED, mac.Consent.DENIED])
@pytest.mark.parametrize("interrupt", ["pause", "private"])
async def test_theme_request_expires_before_the_worker_starts(monkeypatch: pytest.MonkeyPatch, consent: mac.Consent, interrupt: str) -> None:
    told, calls = trial(monkeypatch, consent, "act")
    try:
        await told.session.handle(Command("start", {"task": "t", "text": "dark mode on", "mode": "act"}))
        if interrupt == "private":
            for value in (True, False):
                change = Command("private_mode", {"on": value})
                told.session.arrived(change)
                await told.session.handle(change)
        else:
            for action in ("pause", "resume"):
                await told.session.handle(Command(action, {"task": "t"}))
        await _wait_for(told._events, "done", "failed")
        assert not calls and not told.planner.queries
    finally:
        await told.session.close()


async def test_privacy_change_while_finishing_a_previous_task(monkeypatch: pytest.MonkeyPatch) -> None:
    told, calls = trial(monkeypatch, mac.Consent.GRANTED, "act")
    make_way = told.session._make_way

    async def interrupt() -> None:
        await make_way()
        for value in (True, False):
            await told.session.handle(Command("private_mode", {"on": value}))

    monkeypatch.setattr(told.session, "_make_way", interrupt)
    await told.says("dark mode on")
    assert not calls and not told.planner.queries
