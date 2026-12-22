"""A paused task needs a clear, complete request to resume (#288)."""

import asyncio

import pytest

from openskydive_bridge.live_voice import RESUME, control_of

from .test_live_voice import App, FakeBackend, LiveEvent, call
from .test_local_words import FakeSpotter, spoken
from .test_voice_undelivered import holder


@pytest.mark.parametrize("words", [
    "禁止继续", "暂缓继续", "取消继续操作", "继续，算了", "继续，先核对", "如何继续", "继续会怎样",
    "他说继续", "“继续”", "等我说继续", "核对账号再继续", "把金额改成两千再继续", "往下滚动", "恢复默认设置",
    "继续执行其他任务", "继续完成转账", "继续0001", "接着把金额改成500", "Continue 5", "Continue, then stop",
    "You mustn't continue.", "Why would you resume", "The button says resume.", "Open my resume.",
    "Continue only after approval.", "Go ahead after I confirm.", "Resume tomorrow.", "Continue?",
])
def test_mentioning_resume_does_not_authorize_it(words):
    assert control_of(words, voice_paused=True) != RESUME


@pytest.mark.parametrize("words", [
    "请继续", "继续执行", "可以继续了", "没问题继续", "确认好了，继续", "恢复执行", "接着做",
    "先继续", "快继续", "请继续往下做", "继续执行当前任务", "继续刚才的任务", "继续下去",
    "Alright, go ahead.", "Continue the current task.", "Please proceed.", "Go ahead.", "Keep going.", "続けてください", "계속해 주세요",
])
def test_clear_requests_to_resume_still_work(words):
    assert control_of(words, voice_paused=True) == RESUME
    assert control_of(words, voice_paused=False) != RESUME


class CommittedBackend(FakeBackend):
    transcribes_committed_audio_only = True


async def paused_app():
    app = App(spotter=FakeSpotter("暂停"), backend=CommittedBackend)
    await app.voice_on()
    await app.start()
    await spoken(app)
    assert holder(app) == "voice"
    return app


@pytest.mark.parametrize("local,pieces,change", [
    ("禁止继续", 2, None), ("", 2, None), ("禁止继续", 105, None),  # local, cloud, both (long audio)
    ("禁止继续", 2, "missed"), ("禁止继续，改成500", 2, "truncated"),
])
async def test_prohibition_holds_until_a_fresh_resume_without_clearing_a_missed_change(local, pieces, change):
    app = await paused_app()
    try:
        if change == "missed":
            app.live._spotter = FakeSpotter("把金额改成两千元")
            await spoken(app)
            await app.backend.says(LiveEvent("turn_done"))
        app.live._spotter = FakeSpotter(local)
        await spoken(app, pieces=pieces)
        if app.live._pending:
            await app.backend.says(LiveEvent("heard", text="禁止繼續。"), LiveEvent("turn_done"))
        assert holder(app) == "voice" and not app.of("resumed")
        app.live._spotter = FakeSpotter("继续")
        await spoken(app)
        assert holder(app) == ("voice" if change else None)
        assert len(app.of("resumed")) == (0 if change else 1)
    finally:
        await app.session.close()


@pytest.mark.parametrize("already_paused", [False, True])
@pytest.mark.parametrize("cloud_pause", [False, True])
async def test_prohibition_does_not_hide_a_pending_correction(already_paused, cloud_pause):
    app = App(spotter=FakeSpotter("暂停"), backend=CommittedBackend)
    try:
        await app.voice_on()
        await app.start()
        if already_paused:
            await spoken(app)
        app.live._spotter = FakeSpotter("把金额改成两千元")
        await spoken(app)
        assert holder(app) == ("voice" if already_paused else "voice_soft")
        app.live._spotter = FakeSpotter("禁止继续")
        await spoken(app, pieces=105 if cloud_pause else 2)
        await app.backend.says(LiveEvent("heard", text="把金额改成两千元"), LiveEvent("turn_done"))
        if cloud_pause:
            await app.backend.says(LiveEvent("heard", text="禁止继续"), call("pause"), LiveEvent("turn_done"))
        elif app.live._pending:
            await app.backend.says(LiveEvent("heard", text="禁止继续"), LiveEvent("turn_done"))
        app.live._spotter = FakeSpotter("继续")
        await spoken(app)
        assert holder(app) == "voice" and not app.of("resumed")
    finally:
        await app.session.close()


@pytest.mark.parametrize("words", ["禁止继续？", "禁止继续500", "禁止继续，先改账号"])
def test_only_a_standalone_prohibition_is_a_pause(words):
    assert control_of(words, voice_paused=True) is None


@pytest.mark.parametrize("local,cloud", [
    ("不要继续", "继续"), ("可以继续吗", "继续"), ("先改金额再继续", "继续"),
    ("Never resume", "Resume"), ("RESUM?", "Resume"), ("NEVER RESUM", "Resume"),
])
async def test_a_shortened_transcript_cannot_overrule_local_words(local, cloud):
    app = await paused_app()
    try:
        app.live._spotter = FakeSpotter(local)
        await spoken(app)
        await app.backend.says(LiveEvent("heard", text=cloud), call("resume"), LiveEvent("turn_done"))
        assert holder(app) == "voice" and not app.of("resumed")
        # A late tool call must not replace the conflict with an unrelated mouse or keyboard warning.
        notices = [e for e in app.of("voice_intent") if e.fields["intent"] == RESUME]
        assert len(notices) == 1 and not notices[0].fields["done"]
        assert ("tool_result", "resume", "not done") in app.backend.sent
    finally:
        await app.session.close()


@pytest.mark.parametrize("reply_during_speech", [False, True])
async def test_a_late_first_half_cannot_turn_a_split_prohibition_into_resume(reply_during_speech):
    app = await paused_app()
    try:
        app.live._spotter = FakeSpotter("不要")
        await spoken(app)
        app.live._spotter = FakeSpotter("继续")
        await app.live.speech_start()
        await app.live.audio(b"\1" * 640)
        reply = (LiveEvent("heard", text="不要"), LiveEvent("turn_done"))
        if reply_during_speech:
            await app.backend.says(*reply)
        await app.live.speech_end()
        if not reply_during_speech:
            await app.backend.says(*reply)
        assert holder(app) == "voice" and not app.of("resumed")
    finally:
        await app.session.close()


@pytest.mark.parametrize("local,cloud", [("CONTINU", "Continue."), ("RESUM", "Resume.")])
async def test_an_english_command_missing_the_last_letter_needs_confirmation(local, cloud):
    app = await paused_app()
    try:
        app.live._spotter = FakeSpotter(local)
        await spoken(app)
        assert holder(app) == "voice"
        await app.backend.says(LiveEvent("heard", text=cloud), call("resume"), LiveEvent("turn_done"))
        assert holder(app) is None and len(app.of("resumed")) == 1
    finally:
        await app.session.close()


async def test_an_unanswered_fragment_keeps_its_timeout_after_a_local_resume():
    app = await paused_app()
    try:
        app.live._reply_timeout_s = .05
        app.live._spotter = FakeSpotter("不要")
        await spoken(app)
        app.live._spotter = FakeSpotter("继续")
        await spoken(app)
        async with asyncio.timeout(1):
            while not app.backend.closed:
                await asyncio.sleep(.01)
        assert not app.live._pending and holder(app) == "voice" and not app.of("resumed")
        await spoken(app)
        assert holder(app) == "voice"
        await app.send("resume", task="t1")
        assert holder(app) is None
    finally:
        await app.session.close()


async def test_after_a_delayed_acknowledgement_a_new_resume_works():
    app = await paused_app()
    try:
        app.live._spotter = FakeSpotter("嗯嗯")
        await spoken(app)
        app.live._spotter = FakeSpotter("继续")
        await spoken(app)
        assert holder(app) == "voice"
        await app.backend.says(LiveEvent("heard", text="嗯嗯"), LiveEvent("turn_done"))
        await spoken(app)
        assert holder(app) is None and len(app.of("resumed")) == 1
    finally:
        await app.session.close()


async def test_a_short_fragment_waiting_for_a_connection_is_not_noise():
    app = await paused_app()
    opening = asyncio.Event()
    try:
        app.live._connecting = asyncio.create_task(opening.wait())
        app.live._spotter = FakeSpotter("不要")
        await spoken(app)
        assert not app.live._pending
        app.live._spotter = FakeSpotter("继续")
        await spoken(app)
        assert holder(app) == "voice" and not app.of("resumed")
    finally:
        opening.set()
        await app.session.close()
