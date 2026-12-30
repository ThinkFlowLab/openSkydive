"""Rapid speech and the visible reason for a blocked resume."""

import asyncio

import pytest

from openskydive_bridge.arbiter import pause_button
from .test_live_voice import App, LiveEvent, Steerable, call, ear


async def test_same_request_in_flight_is_not_queued_again():
    app = App()
    try:
        await app.voice_on()
        for _ in range(2):
            await app.speak("请打开计算器")
            await app.backend.says(call("start_task", text="打开计算器"), LiveEvent("turn_done"))
        assert len(app.of("voice_request")) == 1
        assert not app.of("voice_queue")
    finally:
        await app.session.close()


async def test_manual_pause_explains_how_to_continue():
    app = App()
    try:
        await app.voice_on()
        await app.start()
        assert app.session._arbiter.signal(pause_button("Paused"))
        await app.speak("继续")
        await app.backend.says(ear("resume", "继续"), LiveEvent("turn_done"))
        assert app.session._arbiter.holder == "pause_button"
        assert "手动" in app.of("voice_alert")[-1].fields["text"]
    finally:
        await app.session.close()


async def test_progress_during_action_keeps_one_controller(monkeypatch):
    monkeypatch.setattr("openskydive_bridge.session.PLATFORM", "darwin")
    agent = Steerable([("Private title", "app.read()"), ("Next", "app.write()")], step_delay=0.05)
    app = App(agent)
    try:
        await app.voice_on()
        await app.start()
        async with asyncio.timeout(2):
            while not app.of("step"):
                await asyncio.sleep(0)
        words = "How far along are you?"
        await app.speak(words)
        await app.backend.says(ear("question", words), LiveEvent("turn_done"))
        assert app.of("voice_alert")[-1].fields["text"] == "Running · Steps started: 1"
        assert not app.session._arbiter.paused
        assert not agent.steered and not app.of("voice_request") and not app.of("voice_queue")
        async with asyncio.timeout(2):
            while not app.of("done"):
                await asyncio.sleep(0.01)
        assert [e.fields["title"] for e in app.of("step")] == ["Private title", "Next"]
    finally:
        await app.session.close()


@pytest.mark.parametrize("holder", ["pause_button", "voice"])
async def test_progress_never_resumes_a_pause(monkeypatch, holder):
    monkeypatch.setattr("openskydive_bridge.session.PLATFORM", "darwin")
    app = App()
    try:
        await app.voice_on()
        await app.start()
        if holder == "pause_button":
            assert app.session._arbiter.signal(pause_button("Paused"))
        else:
            assert app.live._hands.pause()
        words = "现在做到哪一步了？"
        await app.speak(words)
        await app.backend.says(ear("question", words), LiveEvent("turn_done"))
        assert app.of("voice_alert")[-1].fields["text"].code == "voiceSaid.taskPaused"
        assert app.session._arbiter.holder == holder
        assert not app.of("resumed") and not app.of("voice_answer")
    finally:
        await app.session.close()


@pytest.mark.parametrize("case", ["mixed", "incomplete", "conflict", "windows", "cancel", "approval"])
async def test_progress_fails_closed(monkeypatch, case):
    monkeypatch.setattr("openskydive_bridge.session.PLATFORM", "win32" if case == "windows" else "darwin")
    app = App()
    try:
        await app.voice_on()
        await app.start()
        if case == "approval":
            monkeypatch.setattr(app.live._hands, "asking", lambda: True)
        words = "How far along are you?"
        await app.speak(words + (" Use Java instead" if case == "mixed" else ""))
        await app.backend.says(ear("question", words, complete=case != "incomplete"))
        if case == "cancel":
            await app.send("stop", task="t1")
            await app.start()
        elif case == "conflict":
            await app.backend.says(ear("stop", "stop"))
        await app.backend.says(LiveEvent("turn_done"))
        assert not any("Steps started" in e.fields["text"] for e in app.of("voice_alert"))
        assert not app.of("voice_answer") and not app.of("resumed")
        if case == "cancel":
            assert app.of("stopped") and app.live._hands.running() and not app.session._arbiter.paused
        elif case != "approval":
            assert app.session._arbiter.paused
    finally:
        await app.session.close()
