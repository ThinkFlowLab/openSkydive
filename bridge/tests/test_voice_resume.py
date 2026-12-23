"""A paused task needs a clear, complete request to resume (#288)."""

import asyncio

import pytest



from openskydive_bridge.live_voice import RESUME, _Turn
from openskydive_bridge.live_port import STEER

from .test_live_voice import App, FakeBackend, LiveEvent, call
from .test_local_words import FakeSpotter, spoken
from .test_voice_undelivered import holder


def ear(kind, evidence, **more):
    return LiveEvent("call", call_id="c1", name="intent", args={"kind": kind, "evidence": evidence, **more})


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
            # RFC v2: the ear tells a prohibition from a go-on; it holds the task (no word rule here).
            await app.backend.says(LiveEvent("heard", text="禁止繼續。"), ear("pause", "禁止繼續"), LiveEvent("turn_done"))
        assert holder(app) == "voice" and not app.of("resumed")
        app.live._spotter = FakeSpotter("继续")
        await spoken(app)
        await app.backend.says(LiveEvent("heard", text="继续"), ear("resume", "继续"), LiveEvent("turn_done"))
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


@pytest.mark.parametrize("local,cloud", [
    ("不要继续", "继续"), ("可以继续吗", "继续"), ("先改金额再继续", "继续"),
    ("Never resume", "Resume"), ("RESUM?", "Resume"), ("NEVER RESUM", "Resume"),
])
async def test_a_shortened_transcript_cannot_overrule_local_words(local, cloud):
    app = await paused_app()
    try:
        app.live._spotter = FakeSpotter(local)
        await spoken(app)
        await app.backend.says(LiveEvent("heard", text=cloud), ear("resume", cloud), LiveEvent("turn_done"))
        assert holder(app) == "voice" and not app.of("resumed")
        # A late tool call must not replace the conflict with an unrelated mouse or keyboard warning.
        notices = [e for e in app.of("voice_intent") if e.fields["intent"] == RESUME]
        assert len(notices) == 1 and not notices[0].fields["done"]
        assert any(s[0] == "tool_result" and s[2].startswith("not done") for s in app.backend.sent)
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
        await app.backend.says(LiveEvent("heard", text=cloud), ear("resume", cloud), LiveEvent("turn_done"))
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
        await app.backend.says(LiveEvent("heard", text="嗯嗯"), ear("ack", "嗯嗯"), LiveEvent("turn_done"))
        await app.backend.says(LiveEvent("heard", text="继续"), ear("resume", "继续"), LiveEvent("turn_done"))
        assert holder(app) == "voice"  # begun over the undecided "嗯嗯": not on its own (#289)
        await spoken(app)
        await app.backend.says(LiveEvent("heard", text="继续"), ear("resume", "继续"), LiveEvent("turn_done"))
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


@pytest.mark.parametrize("local, resumes", [("CONTINUE", True), ("NEVER CONTINUE", False)])
async def test_continue_with_no_transcript_goes_on_only_when_this_computer_heard_the_same(local, resumes):
    app = await paused_app()
    try:
        app.live._spotter = FakeSpotter(local)
        await spoken(app)
        await app.backend.says(ear("resume", "continue"), LiveEvent("turn_done"))
        assert (holder(app) is None) is resumes and len(app.of("resumed")) == resumes
    finally:
        await app.session.close()


@pytest.mark.parametrize("transcript", [(), (LiveEvent("heard", text="Continue."),)])
async def test_continue_does_not_go_on_past_a_change_that_was_lost_while_paused(transcript):
    app = await paused_app()
    try:
        app.live._spotter = FakeSpotter("USE THE SECOND ROW OF THE TABLE")
        await spoken(app)
        await app.backend.says(ear("change", "use the second row of the table"), LiveEvent("turn_done"))
        app.live._spotter = FakeSpotter("CONTINUE")
        await spoken(app)
        await app.backend.says(*transcript, ear("resume", "continue"), LiveEvent("turn_done"))
        assert holder(app) == "voice" and not app.of("resumed")
    finally:
        await app.session.close()


async def test_a_refused_continue_does_not_block_the_next_one():
    app = await paused_app()
    try:
        app.live._spotter = FakeSpotter("CONTINU")
        await spoken(app)
        await app.backend.says(ear("resume", "continue"), LiveEvent("turn_done"))
        assert holder(app) == "voice"
        app.live._spotter = FakeSpotter("CONTINUE")
        await spoken(app)
        await app.backend.says(ear("resume", "continue"), LiveEvent("turn_done"))
        assert holder(app) is None
    finally:
        await app.session.close()


@pytest.mark.parametrize("turn, paused, lost", [
    ({}, True, True), ({"intents": [STEER]}, True, True), ({"intents": [RESUME]}, True, False),
    ({"intents": [STEER], "done": [STEER]}, True, False),
    ({}, False, False), ({"held": True}, True, False), ({"asked": True}, True, False), ({"handled": True}, True, False),
])
async def test_what_counts_as_words_lost_during_a_voice_pause(turn, paused, lost):
    app = await paused_app()
    try:
        if not paused:
            app.session._voice_hands().resume()
        assert app.live._lost_while_paused(_Turn(9, heard=["use the second row"], **turn)) is lost
    finally:
        await app.session.close()
