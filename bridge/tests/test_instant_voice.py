"""What cloud voice says at the end of an instant command: nothing when it worked, as the person sees that."""

import asyncio
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from openskydive_bridge import code_loop, driver_patches, session as session_mod
from openskydive_bridge.driver import Driving
from openskydive_bridge.instant import ABORT_PREFIX, MARKER_SENT, MARKER_VERIFIED, Target
from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import LiveVoice
from openskydive_bridge.messages import Message
from openskydive_bridge.run import Run
from openskydive_bridge.scope import EveryApp
from openskydive_bridge.session import Session

from .test_instant import FailIfCalledPlanner, FakeDesktop, RecordingPlanner
from .test_live_voice import App, call
from .test_live_voice_sound import Says, said, until
from .test_scroll_commands import Browser, Desktop
from .test_sound import FakeSound

NOT_SENT = "the key was not sent\nEffect: none"
CHROME = Target("Google Chrome", window=101, title="Docs")


@pytest.fixture(autouse=True)
def _a_mac(monkeypatch):
    monkeypatch.setattr(session_mod, "PLATFORM", "darwin")
    monkeypatch.setattr(driver_patches, "offers_real_keys", lambda: True)


class Commands(App):
    """The overlay with cloud voice on, and a browser in front that the instant commands find."""

    def __init__(self, desktop, planner, confirm_all, windows):
        super().__init__(backend=Says)
        fronts = iter(windows)

        def voice(hands, emit):
            def connect():
                self.backends.append(Says())
                return self.backends[-1]

            return LiveVoice(connect, hands, emit, lambda event, **fields: None, cap_usd_per_hour=5.0, idle_close_s=60.0)

        self.session = Session(planner, self._told, confirm_all=confirm_all, driving=Driving(desktop, lambda _: None), scope=EveryApp(),
                               instant=True, instant_target=lambda: next(fronts, CHROME), live_voice=voice)

    def _told(self, event):
        self.events.append(event)
        if event.type == "keys" and event.fields.get("active") is True:
            asyncio.create_task(self.send("keys_ready", task=event.fields["task"]))


async def begun(desktop, planner=None, *, words="next tab", mode="act", confirm_all=False, windows=()):
    app = Commands(desktop, planner or FailIfCalledPlanner(), confirm_all, windows)
    await app.voice_on()
    await app.live._connect()
    await app.send("start", task="t1", text=words, mode=mode)
    return app


async def aloud(app, end):
    """What was said, once the task is over."""
    await until(lambda: app.of(end))
    await asyncio.sleep(0.03)
    words = said(app)
    await app.session.close()
    return words


@pytest.mark.parametrize("reply", (MARKER_VERIFIED, MARKER_SENT))
@pytest.mark.parametrize("words", ("next tab", "放大"))
async def test_a_command_that_worked_is_not_said(reply, words):
    app = await begun(FakeDesktop(reply_text=reply), words=words)
    assert await aloud(app, "done") == []


async def test_a_turn_of_the_wheel_is_not_said():
    browser = Browser()
    browser.windows[0].title = CHROME.title
    app = await begun(Desktop(browser), words="scroll down")
    assert await aloud(app, "done") == [] and len(browser.scrolled) == 1


async def test_a_command_that_failed_is_said():
    app = await begun(FakeDesktop(is_error=True, error_text="driver exited"))
    words = await aloud(app, "failed")
    assert len(words) == 1 and app.of("failed")[0].fields["reason"] in words[0]


async def test_a_command_whose_driver_never_answered_is_said():
    class Gone(FakeDesktop):
        async def call(self, title, code, *, real_keys=None, front_keys=False):
            raise RuntimeError("driver exited")

    app = await begun(Gone())
    words = await aloud(app, "failed")
    assert len(words) == 1 and app.of("failed")[0].fields["reason"] in words[0]


async def test_a_command_that_may_have_run_is_said(monkeypatch):
    monkeypatch.setattr(code_loop, "INPUT_CALL_LIMIT", 0.05)
    app = await begun(FakeDesktop(call_delay=2.0))
    words = await aloud(app, "failed")
    assert len(words) == 1 and "This command may or may not have run: Switch to next tab." in words[0]


@pytest.mark.parametrize("desktop, windows, reason", (
    (FakeDesktop(reply_text=f"{ABORT_PREFIX}ambiguous"), (), "done.ambiguous"),
    (FakeDesktop(), (CHROME, Target("Google Chrome", window=102, title="News")), "done.windowChanged"),
), ids=("in the driver", "before it was sent"))
async def test_a_command_that_was_refused_is_said(desktop, windows, reason):
    app = await begun(desktop, windows=windows)
    words = await aloud(app, "done")
    assert len(words) == 1 and Message(reason) in words[0]


async def test_a_command_that_asks_first_is_asked_aloud():
    app = await begun(FakeDesktop(), confirm_all=True)
    words = await aloud(app, "confirm")
    assert len(words) == 1 and app.of("confirm")[0].fields["question"] in words[0]


@pytest.mark.parametrize("mode", ("dry", "guide"))
async def test_what_was_only_shown_is_said(mode):
    app = await begun(FakeDesktop(), mode=mode)
    words = await aloud(app, "done")
    assert len(words) == 1 and app.of("done")[0].fields["summary"] in words[0]


async def test_what_the_model_did_with_a_command_is_said():
    app = await begun(FakeDesktop(is_error=True, error_text=NOT_SENT), RecordingPlanner())
    words = await aloud(app, "done")
    assert len(words) == 1 and "Planner handled it." in words[0]


async def test_a_model_that_fails_with_a_command_says_as_little_as_with_any_task():
    class Fails(RecordingPlanner):
        async def run(self, query, conversation_id, on_event, authorize):
            raise RuntimeError("model down")

    app = await begun(FakeDesktop(is_error=True, error_text=NOT_SENT), Fails())
    assert await aloud(app, "failed") == []


async def test_a_command_that_worked_but_left_a_warning_is_said():
    class Unsure(FakeDesktop):
        async def call(self, title, code, *, real_keys=None, front_keys=False):
            worker = app.session._driving.worker
            worker.unconfirmed, worker._told_user = True, False
            return await super().call(title, code, real_keys=real_keys)

    app = await begun(Unsure(reply_text=MARKER_VERIFIED))
    words = await aloud(app, "done")
    assert len(words) == 1 and "press Stop" in words[0]


async def test_a_command_stopped_by_the_person_says_nothing():
    app = await begun(FakeDesktop(call_delay=1.0))
    await until(lambda: app.of("step"))
    await app.send("stop", task="t1")
    assert await aloud(app, "stopped") == []


async def test_a_command_stopped_because_the_microphone_failed_says_nothing():
    desktop = FakeDesktop(call_delay=1.0)
    app = await begun(desktop)
    await until(lambda: desktop.calls)
    await app.send("stop", task="t1", reason="The other agent left.")
    assert await aloud(app, "failed") == []


async def test_a_command_that_a_pause_cut_off_is_said_to_be_unsure():
    desktop = FakeDesktop(call_delay=5.0)
    app = await begun(desktop)
    await until(lambda: desktop.calls)
    await app.send("pause", task="t1")
    words = await aloud(app, "failed")
    assert len(words) == 1 and "This command may or may not have run: Switch to next tab." in words[0]


def test_a_failure_after_the_end_of_a_run_is_not_told():
    run = Run("t1", lambda event: None)
    run.stopped()
    run.incomplete(Message("failed.agentStopped"))
    assert run.failure == ""


@pytest.mark.parametrize("words", ["12 times 7", "what time is it?", "今天几号", "5 miles in km", "80的15%"])
async def test_a_local_answer_stays_out_of_cloud_speech(words: str) -> None:
    app = await begun(FakeDesktop(), words=words)
    assert await aloud(app, "done") == []
    assert app.of("done")[0].fields["summary"]


@pytest.mark.parametrize("worker_started", [False, True])
@pytest.mark.parametrize("decision", ["resume", "stop"])
@pytest.mark.parametrize("words,expected", [("what time is it?", "It is 00:01."), ("what day is it?", "Today is Sunday, 2026-12-27."),
                                             ("现在几点了？", "现在是 00:01。"), ("今天星期几", "今天是 2026 年 12 月 27 日，星期日。"),
                                             ("how many days until 26 December 2026?", "2026-12-26 has passed."),
                                             ("到2026年12月26日还有几天", "2026-12-26 已经过了。"),
                                             ("how many days until 26 December?", "364 days until 2027-12-26."),
                                             ("到12月26日还有几天", "距离 2027-12-26 还有 364 天。"),
                                             ("12 times 7", "84."), ("80的15%", "12。"), ("5 miles in km", "8.04672 km.")])
async def test_voice_pause_before_a_local_answer(monkeypatch, words: str, expected: str, decision: str, worker_started: bool) -> None:
    clock = Mock()
    clock.now.return_value = datetime(2026, 12, 26, 23, 58)
    monkeypatch.setattr(session_mod, "datetime", clock)
    app = Commands(FakeDesktop(), FailIfCalledPlanner(), False, ())
    try:
        await app.voice_on()
        await app.speak(words)
        await app.backend.says(call("start_task", text=words), LiveEvent("turn_done"))
        await app.speak("停")
        await app.backend.says(call("pause"), LiveEvent("turn_done"))
        await app.send("start", task="t1", text=words, mode="act")
        if worker_started:
            await asyncio.sleep(0)
        assert app.of("paused") and not app.of("done") and not said(app)
        clock.now.return_value = datetime(2026, 12, 27, 0, 1)
        await app.send(decision, task="t1")
        if decision == "resume":
            await until(lambda: app.of("done"))
            assert app.of("done")[0].fields["summary"] == expected
        else:
            assert app.of("stopped") and not app.of("done")
        assert not app.of("task_model") and not said(app)
    finally:
        await app.session.close()


@pytest.mark.parametrize("decision", ["resume", "stop"])
@pytest.mark.parametrize("words", ["unmute", "取消静音"])
@pytest.mark.parametrize("mode", ["act", "guide", "dry"])
async def test_voice_pause_before_sound(words: str, decision: str, mode: str) -> None:
    app = Commands(FakeDesktop(), FailIfCalledPlanner(), False, ())
    output = FakeSound(50, True)
    app.session.use_output(lambda: output)
    try:
        await app.voice_on()
        await app.speak(words)
        await app.backend.says(call("start_task", text=words), LiveEvent("turn_done"))
        await app.speak("停")
        await app.backend.says(call("pause"), LiveEvent("turn_done"))
        await app.send("start", task="t1", text=words, mode=mode)
        await asyncio.sleep(0)
        assert app.of("paused") and not app.of("done") and not output.set and not said(app)
        await app.send(decision, task="t1")
        if decision == "resume":
            await until(lambda: app.of("done"))
            assert bool(output.set) == (mode == "act")
            if mode != "act":
                await until(lambda: said(app))
            else:
                assert not said(app)
        else:
            assert app.of("stopped") and not app.of("done") and not output.set and not said(app)
        assert not app.of("task_model")
    finally:
        await app.session.close()


@pytest.mark.parametrize("decision", ["stop", "resume"])
@pytest.mark.parametrize("mode", ["act", "guide", "dry"])
@pytest.mark.parametrize("words", ["lock the screen", "take a screenshot", "open example.com", "pause the music", "dark mode on", "make a folder named Travel in Downloads", "open Downloads folder"])
async def test_pause_other_local_commands(words: str, decision: str, mode: str) -> None:
    app = Commands(FakeDesktop(), FailIfCalledPlanner(), False, ())
    effect = Mock(return_value=Path("image.png") if words == "take a screenshot" else True)
    player = Mock()
    player.ask = effect
    app.session.use_media(player)
    app.session.use_browser(effect)
    app.session.use_appearance(effect)
    app.session.use_capture(effect)
    app.session.use_create_folder(effect)
    app.session.use_folders(effect)
    app.session.use_lock(effect)
    try:
        await app.voice_on()
        await app.speak(words)
        await app.backend.says(call("start_task", text=words), LiveEvent("turn_done"))
        await app.speak("停")
        await app.backend.says(call("pause"), LiveEvent("turn_done"))
        await app.send("start", task="t1", text=words, mode=mode)
        await asyncio.sleep(0)
        assert app.of("paused") and not app.of("done") and not effect.called and not said(app)
        await app.send(decision, task="t1")
        if decision == "resume":
            await until(lambda: app.of("done"))
            assert effect.call_count == int(mode == "act")
        else:
            assert app.of("stopped") and not app.of("done") and not effect.called and not said(app)
        assert not app.of("task_model")
    finally:
        await app.session.close()


@pytest.mark.parametrize("request_text", ["search GitHub for SkyDive", "用谷歌搜索 SkyDive"])
@pytest.mark.parametrize("mode", ["dry", "guide", "act"])
async def test_website_voice_only_reads_the_generic_preview(request_text: str, mode: str) -> None:
    app = Commands(FakeDesktop(), FailIfCalledPlanner(), False, ())
    opened: list[str] = []
    app.session.use_browser(lambda url: opened.append(url) is None)
    await app.voice_on()
    await app.live._connect()
    await app.send("start", task="t1", text=request_text, mode=mode)
    words = await aloud(app, "done")
    if mode == "act":
        assert opened and not words
    else:
        assert not opened and len(words) == 1
        assert app.of("done")[0].fields["summary"] in words[0] and "SkyDive" not in words[0]

@pytest.mark.parametrize("request_text", ["pause the music", "下一首", "dark mode on", "关闭深色模式", "take a screenshot", "截图", "lock the screen", "锁屏"])
@pytest.mark.parametrize("mode, success", [("guide", True), ("dry", True), ("act", True), ("act", False)])
async def test_device_voice_previews_and_failures(request_text: str, mode: str, success: bool) -> None:
    app = Commands(FakeDesktop(), FailIfCalledPlanner(), False, ())
    picture = request_text in ("take a screenshot", "截图")
    effect = Mock(return_value=Path("Screenshots/image.png") if picture and success else success)
    if picture and not success:
        effect.side_effect = OSError("no space")
    player = Mock()
    player.ask = effect
    app.session.use_media(player)
    app.session.use_appearance(effect)
    app.session.use_capture(effect)
    app.session.use_lock(effect)
    await app.voice_on()
    await app.live._connect()
    await app.send("start", task="t1", text=request_text, mode=mode)
    words = await aloud(app, "done" if success else "failed")
    assert effect.call_count == int(mode == "act")
    if mode == "act" and success:
        assert not words
    else:
        end = app.of("done")[0].fields["summary"] if success else app.of("failed")[0].fields["reason"]
        assert len(words) == 1 and end in words[0]
