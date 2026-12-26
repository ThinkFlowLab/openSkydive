"""A paused task needs a clear, complete request to resume (#288)."""

import asyncio
from types import SimpleNamespace

import pytest



from openskydive_bridge.live_port import ONE_HEARING
from openskydive_bridge.live_voice import (QUIET_PAUSED_EN, LiveVoice, RESUME, SAY_AGAIN, STOPPED_AFTER, TOO_QUIET_EN,
                                           UNDELIVERED_EN)
from openskydive_bridge.arbiter import user_input

from .test_live_voice import App, FakeBackend, LiveEvent, call
from .test_local_words import FakeSpotter, spoken
from .test_voice_undelivered import holder


def ear(kind, evidence, **more):
    return LiveEvent("call", call_id="c1", name="intent", args={"kind": kind, "evidence": evidence, **more})


class CommittedBackend(FakeBackend):
    transcribes_committed_audio_only = True


APP_SAYS = "Task paused. Say continue or press Resume."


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


CONTINUE = ("CONTINUE", ear("resume", "continue"))
CHANGE = "use the second row of the table"


async def takes_changes(words):
    return True


async def sentence(app, local, *events):
    app.live._spotter = FakeSpotter(local)
    await spoken(app)
    await app.backend.says(*events, LiveEvent("turn_done"))


async def hands_paused_app():
    app = App(spotter=FakeSpotter(""), backend=CommittedBackend)
    await app.voice_on()
    await app.start()
    assert app.session._arbiter.signal(user_input("Paused: you used the mouse or keyboard"))
    return app


@pytest.mark.parametrize("paused_by", [paused_app, hands_paused_app])
@pytest.mark.parametrize("calls", [(ear("change", CHANGE),), ()])
@pytest.mark.parametrize("transcript", [(), (LiveEvent("heard", text="Continue."),)])
async def test_a_change_lost_in_any_pause_voice_can_undo_keeps_the_old_plan_from_going_on(paused_by, calls, transcript):
    app = await paused_by()
    try:
        await sentence(app, CHANGE.upper(), *calls)
        await sentence(app, "CONTINUE", *transcript, ear("resume", "continue"))
        assert holder(app) is not None and not app.of("resumed")
        app.live._hands.steer = takes_changes
        await sentence(app, CHANGE.upper(), LiveEvent("heard", text=CHANGE), ear("change", CHANGE))
        await sentence(app, *CONTINUE)
        assert holder(app) is None  # the change was said again and taken
    finally:
        await app.session.close()


async def test_a_change_lost_as_the_mouse_moves_keeps_the_old_plan_from_going_on():
    app = App(spotter=FakeSpotter(CHANGE.upper()), backend=CommittedBackend)
    await app.voice_on()
    await app.start()
    try:
        await app.live.speech_start()
        await app.live.audio(b"\1" * 640)
        assert app.session._arbiter.signal(user_input("Paused: you used the mouse or keyboard"))
        await app.live.speech_end()
        await app.backend.says(ear("change", CHANGE), LiveEvent("turn_done"))
        await sentence(app, *CONTINUE)
        assert holder(app) == "user_input" and not app.of("resumed")
    finally:
        await app.session.close()


@pytest.mark.parametrize("words, lost", [("hmm", False), ("uh one two three", False), (CHANGE, True)])
async def test_a_sentence_without_a_call_in_a_mouse_pause_is_a_loss_unless_it_is_short(words, lost):
    app = await hands_paused_app()
    try:
        await sentence(app, words.upper(), LiveEvent("heard", text=words))
        await sentence(app, *CONTINUE)
        assert (holder(app) == "user_input") is lost
    finally:
        await app.session.close()


async def test_a_mouse_pause_with_nothing_lost_goes_on():
    app = await hands_paused_app()
    try:
        await sentence(app, "CONTINU", ear("resume", "continue"))  # refused, and no loss
        await sentence(app, *CONTINUE)
        assert holder(app) is None
    finally:
        await app.session.close()


@pytest.mark.parametrize("not_the_users", ["echo", "faint"])
@pytest.mark.parametrize("paused_by", [paused_app, hands_paused_app])
@pytest.mark.parametrize("called", [True, False])
async def test_the_apps_echo_or_a_faint_sentence_is_no_lost_change(not_the_users, paused_by, called):
    app = await paused_by()
    try:
        said = "I opened the second row"
        if not_the_users == "echo":
            app.live._app_said = {1: "OK. I opened the second row."}
        app.live._spotter = FakeSpotter(said.upper())
        await spoken(app)
        app.live._pending[0].faint = not_the_users == "faint"
        app.live._pending[0].near_playback = not_the_users == "echo"
        await app.backend.says(LiveEvent("heard", text=said), *([ear("change", said)] if called else []),
                               LiveEvent("turn_done"))
        await sentence(app, "CONTINUE", LiveEvent("heard", text="Continue."), ear("resume", "Continue."))
        assert holder(app) is None
    finally:
        await app.session.close()


@pytest.mark.parametrize(("local", "heard", "quote", "numbers"), [
    ("改成九十九减四十二", "改成99-42", "改成99-42", None),
    ("改成九十九减四十二", "改成99-24", "改成99-24", {"check": "hearings", "why": "digits", "at": 1, "counts": (2, 2)}),
    ("改成九十九减四十二点五", "改成99-42.5", "改成99-425", {"check": "quote", "why": "digits", "at": 1, "counts": (2, 2)}),
])
async def test_a_hyphen_heard_as_minus_goes_on_and_a_wrong_number_is_logged_without_it(local, heard, quote, numbers):
    async def takes(words):
        return True
    app = await paused_app()
    app.live._hands.steer = takes
    try:
        await sentence(app, local, LiveEvent("heard", text=heard), ear("change", quote))
        intent = [f for e, f in app.marks if e == "live_intent"][-1]
        assert intent["done"] is (numbers is None)
        assert intent.get("numbers") == numbers and intent.get("why") == (None if numbers is None else "read_back" if numbers["check"] == "hearings" else "numbers_conflict")
        assert not any(said in str(intent) for said in ("99", "42", "24"))
    finally:
        await app.session.close()


@pytest.mark.parametrize("why", ["not taken", "numbers"])
async def test_a_lost_change_is_told_once(why):
    app = await paused_app()
    try:
        if why == "not taken":
            async def refuses(words):
                return False
            app.live._hands.steer = refuses
        before = len(app.of("voice_alert"))
        local = "CHANGE IT TO FIVE HUNDRED" if why == "not taken" else "CHANGE IT TO NINE HUNDRED"
        await sentence(app, local, LiveEvent("heard", text="change it to 500"), ear("change", "change it to 500"))
        alerts = [e.fields["text"] for e in app.of("voice_alert")[before:]]
        assert len(alerts) == 1 and ("Is that right?" in alerts[0]) is (why == "numbers")
        await sentence(app, *CONTINUE)
        assert holder(app) == "voice"
    finally:
        await app.session.close()


async def test_a_change_misheard_as_continue_is_not_forgotten():
    app = await paused_app()
    try:
        await sentence(app, "DON'T CONTINUE USE THE SECOND ROW", ear("resume", "continue"))
        await sentence(app, *CONTINUE)
        assert holder(app) == "voice" and not app.of("resumed")
    finally:
        await app.session.close()


async def test_a_lost_change_spoken_over_is_not_forgotten():
    app = await paused_app()
    try:
        app.live._spotter = FakeSpotter(CHANGE.upper())
        await spoken(app)
        app.live._spotter = FakeSpotter("CONTINUE")
        await spoken(app)
        await app.backend.says(ear("change", CHANGE), LiveEvent("turn_done"))
        await app.backend.says(ear("resume", "continue"), LiveEvent("turn_done"))
        await sentence(app, *CONTINUE)
        assert holder(app) == "voice" and not app.of("resumed")
    finally:
        await app.session.close()


async def test_a_change_given_up_for_a_pause_said_after_it_is_told_once():
    app = await paused_app()
    try:
        await spoken(app)
        await app.backend.says(LiveEvent("heard", text=CHANGE))
        await spoken(app)
        app.live._pending[1].heard.append("pause")
        before = len(app.of("voice_alert"))
        await app.backend.says(ear("change", CHANGE), LiveEvent("turn_done"))
        alerts = [e.fields["text"] for e in app.of("voice_alert")[before:]]
        assert len(alerts) == 1 and alerts[0].startswith(STOPPED_AFTER)
    finally:
        await app.session.close()


MOUSE = "Paused: you used the mouse or keyboard"
CLEAR_CONTINUE = ("CONTINUE", LiveEvent("heard", text="Continue."), ear("resume", "Continue."))


@pytest.mark.parametrize("paused_by", [paused_app, hands_paused_app])
async def test_the_resume_button_settles_a_lost_change_also_for_the_next_pause(paused_by):
    app = await paused_by()
    try:
        await sentence(app, CHANGE.upper(), ear("change", CHANGE))
        await app.send("resume", task="t1")
        assert holder(app) is None and app.session._arbiter.signal(user_input(MOUSE))
        await sentence(app, *CLEAR_CONTINUE)
        assert holder(app) is None
    finally:
        await app.session.close()


async def test_a_resume_button_that_does_nothing_settles_nothing():
    app = await paused_app()
    try:
        await sentence(app, CHANGE.upper(), ear("change", CHANGE))
        app.session._arbiter._stopped = True
        await app.send("resume", task="t1")
        app.session._arbiter._stopped = False
        await sentence(app, *CLEAR_CONTINUE)
        assert holder(app) == "voice"
    finally:
        await app.session.close()


@pytest.mark.parametrize("paused_by", [paused_app, hands_paused_app])
@pytest.mark.parametrize("transcript", [(), (LiveEvent("heard", text=CHANGE),)])
@pytest.mark.parametrize("over, call", [("okay thanks", "ack"), ("continue", "resume")])
async def test_a_change_with_no_call_that_was_spoken_over_is_not_forgotten(paused_by, transcript, over, call):
    app = await paused_by()
    try:
        app.live._spotter = FakeSpotter(CHANGE.upper())
        await spoken(app)
        app.live._spotter = FakeSpotter(over.upper())
        await spoken(app)
        await app.backend.says(*transcript, LiveEvent("turn_done"))
        await app.backend.says(LiveEvent("heard", text=over), ear(call, over), LiveEvent("turn_done"))
        await sentence(app, *CLEAR_CONTINUE)
        assert holder(app) is not None and not app.of("resumed")
    finally:
        await app.session.close()


async def running_and_changed():
    app = App(spotter=FakeSpotter(CHANGE.upper()), backend=CommittedBackend)
    await app.voice_on()
    await app.start()
    await spoken(app)
    return app


@pytest.mark.parametrize("calls", [(ear("change", CHANGE),), ()])
@pytest.mark.parametrize("decided_here", [True, False])
async def test_a_lost_change_followed_by_pause_is_told_and_not_forgotten(calls, decided_here):
    app = await running_and_changed()
    try:
        pause = "暂停" if decided_here else "please pause the task right now"
        app.live._spotter = FakeSpotter(pause.upper())
        await spoken(app)
        await app.backend.says(*calls, LiveEvent("turn_done"))
        if not decided_here:
            await app.backend.says(LiveEvent("heard", text=pause), ear("pause", "please pause"), LiveEvent("turn_done"))
        assert holder(app) == "voice" and app.of("voice_alert")
        await sentence(app, *CLEAR_CONTINUE)
        assert holder(app) == "voice" and not app.of("resumed")
    finally:
        await app.session.close()


@pytest.mark.parametrize("mouse_first", [True, False])
async def test_a_lost_change_followed_by_a_knock_is_not_forgotten_in_a_mouse_pause(mouse_first):
    app = await running_and_changed()
    try:
        if mouse_first:
            app.session._arbiter.signal(user_input(MOUSE))
        await app.live.speech_start()
        await app.backend.says(ear("change", CHANGE), LiveEvent("turn_done"))
        if not mouse_first:
            app.session._arbiter.signal(user_input(MOUSE))
        await app.live.speech_cancel()
        await sentence(app, *CLEAR_CONTINUE)
        assert holder(app) == "user_input" and not app.of("resumed")
    finally:
        await app.session.close()


@pytest.mark.parametrize("local, quote, goes_on", [
    ("YES PLEASE CONTINUE", "continue", True), ("好的继续", "继续", True), ("CAN TIN YOU", "continue", True),
    ("DON'T CONTINUE CLICK SAVE", "continue", False), ("不要继续点保存", "继续", False),
])
async def test_only_clearly_more_words_than_the_quoted_continue_are_kept_as_a_change(local, quote, goes_on):
    app = await paused_app()
    try:
        await sentence(app, local, ear("resume", quote))
        assert holder(app) == "voice"
        await sentence(app, *CLEAR_CONTINUE)
        assert (holder(app) is None) is goes_on
    finally:
        await app.session.close()


async def test_a_vague_change_with_no_words_is_told_once():
    app = await paused_app()
    try:
        before = len(app.of("voice_alert"))
        await sentence(app, "CLICK THE THING OVER THERE", ear("change", "click the thing", needs_which=True))
        assert [e.fields["text"] for e in app.of("voice_alert")[before:]] == [SAY_AGAIN]
        await sentence(app, *CLEAR_CONTINUE)
        assert holder(app) == "voice"
    finally:
        await app.session.close()


async def test_a_lost_english_sentence_with_no_transcript_is_told_in_english():
    app = await paused_app()
    try:
        await sentence(app, CHANGE.upper(), ear("change", CHANGE))
        assert app.of("voice_alert")[-1].fields["text"] == UNDELIVERED_EN
    finally:
        await app.session.close()


@pytest.mark.parametrize("paused_by", [paused_app, hands_paused_app])
@pytest.mark.parametrize("words, kind", [("what is the weather like today", "chat"),
                                         ("what are you doing now my friend", "question")])
@pytest.mark.parametrize("transcript", [True, False])
async def test_a_question_or_chat_in_a_pause_is_no_lost_change(paused_by, words, kind, transcript):
    app = await paused_by()
    try:
        before = len(app.of("voice_alert"))
        await sentence(app, words.upper(), *([LiveEvent("heard", text=words)] if transcript else []), ear(kind, words))
        assert len(app.of("voice_alert")) == before
        await sentence(app, *CLEAR_CONTINUE)
        assert holder(app) is None
    finally:
        await app.session.close()


async def test_a_change_lost_while_the_task_runs_pauses_it_and_the_panel_shows_the_pause():
    app = await running_and_changed()
    try:
        await app.backend.says(LiveEvent("heard", text=CHANGE), LiveEvent("turn_done"))
        shown = app.of("voice_intent")[-1].fields
        assert holder(app) == "voice"
        assert shown == {"intent": "pause", "text": "", "heard": CHANGE, "done": True, "note": UNDELIVERED_EN}
    finally:
        await app.session.close()


@pytest.mark.parametrize("paused_by, note", [(paused_app, QUIET_PAUSED_EN), (hands_paused_app, TOO_QUIET_EN)])
@pytest.mark.parametrize("heard", [True, False])
async def test_a_change_too_quiet_to_take_in_a_pause_is_told_once_and_blocks_no_continue(paused_by, note, heard):
    app = await paused_by()
    try:
        app.live._spotter = FakeSpotter(CHANGE.upper())
        await spoken(app)
        app.live._pending[0].faint = True
        before = len(app.of("voice_alert"))
        await app.backend.says(*([LiveEvent("heard", text=CHANGE)] if heard else []), ear("change", CHANGE),
                               LiveEvent("turn_done"))
        told = [e.fields["text"] for e in app.of("voice_alert")[before:]]
        assert len(told) == 1 and told[0].startswith(note if heard else QUIET_PAUSED_EN)
        await sentence(app, *CLEAR_CONTINUE)
        assert holder(app) is None
    finally:
        await app.session.close()


async def test_faint_noise_in_a_mouse_pause_says_nothing():
    app = await hands_paused_app()
    try:
        app.live._spotter = FakeSpotter(CHANGE.upper())
        await spoken(app)
        app.live._pending[0].faint = True
        await app.backend.says(LiveEvent("turn_done"))
        assert not app.of("voice_alert")
    finally:
        await app.session.close()


async def running_app():
    app = App(spotter=FakeSpotter(""), backend=CommittedBackend)
    await app.voice_on()
    await app.start()
    return app


@pytest.mark.parametrize("make", [paused_app, hands_paused_app, running_app])
@pytest.mark.parametrize("not_the_users", ["echo", "faint"])
@pytest.mark.parametrize("events", [(ear("resume", "continue"),), (LiveEvent("heard", text="continue"), ear("resume", "continue")),
                                    (LiveEvent("heard", text="task paused say continue or press resume"),),
                                    (ear("change", "press resume"),)])
async def test_nothing_the_apps_echo_or_faint_speech_says_blocks_a_later_continue(make, not_the_users, events):
    app = await make()
    try:
        if not_the_users == "echo":
            app.live._app_said = {1: APP_SAYS}
        app.live._spotter = FakeSpotter("TASK PAUSED SAY CONTINUE OR PRESS RESUME")
        await spoken(app)
        app.live._pending[0].faint = not_the_users == "faint"
        app.live._pending[0].near_playback = not_the_users == "echo"
        await app.backend.says(*events, LiveEvent("turn_done"))
        await sentence(app, *CLEAR_CONTINUE)
        assert holder(app) is None
    finally:
        await app.session.close()


@pytest.mark.parametrize("make, local, transcript, goes_on", [
    (hands_paused_app, "CONTINUE", "", True), (hands_paused_app, "HMM", "hmm", True),
    (hands_paused_app, CHANGE.upper(), "", False), (hands_paused_app, CHANGE.upper(), CHANGE, False),
    (paused_app, CHANGE.upper(), CHANGE, False), (running_app, CHANGE.upper(), CHANGE, False),
])
async def test_a_sentence_that_got_no_reply_blocks_continue_only_when_it_may_be_a_change(make, local, transcript, goes_on):
    app = await make()
    try:
        app.live._reply_timeout_s = 0.02
        app.live._spotter = FakeSpotter(local)
        await spoken(app)
        if transcript:
            await app.backend.says(LiveEvent("heard", text=transcript))
        async with asyncio.timeout(3):
            while app.live._pending or app.live._turn is not None:
                await asyncio.sleep(0.01)
        await sentence(app, *CLEAR_CONTINUE)
        assert (holder(app) is None) is goes_on
    finally:
        await app.session.close()


@pytest.mark.parametrize("faint", [True, False])
async def test_a_knock_in_a_mouse_pause_adds_no_second_pause_to_the_panel(faint):
    app = await running_and_changed()
    try:
        app.live._pending[0].faint = faint
        await app.live.speech_start()
        await app.backend.says(ear("change", CHANGE), LiveEvent("turn_done"))
        app.session._arbiter.signal(user_input(MOUSE))
        await app.live.speech_cancel()
        assert not [e for e in app.of("voice_intent") if e.fields["intent"] == "pause"]
        await sentence(app, *CLEAR_CONTINUE)
        assert (holder(app) is None) is faint
    finally:
        await app.session.close()


@pytest.mark.parametrize("make", [paused_app, hands_paused_app, running_app])
@pytest.mark.parametrize("local, cloud, app_says", [
    ("DON'T CONTINUE USE THE SECOND ROW OF THE TABLE", "continue", APP_SAYS),
    ("CONTINUE", "don't continue, use the second row of the table", APP_SAYS),
    ("禁止继续，改成500", "继续", "任务已暂停，要继续吗"),
    ("继续", "继续，改成500", "任务已暂停，要继续吗"),
])
@pytest.mark.parametrize("kind", ["resume", None])
async def test_a_change_cut_short_to_the_apps_own_words_is_not_taken_for_its_echo(make, local, cloud, app_says, kind):
    app = await make()
    try:
        app.live._app_said = {1: app_says}
        app.live._spotter = FakeSpotter(local)
        await spoken(app)
        app.live._pending[0].near_playback = True
        quote = "继续" if "继续" in cloud else "continue"
        await app.backend.says(LiveEvent("heard", text=cloud), *([ear(kind, quote)] if kind else []), LiveEvent("turn_done"))
        assert app.of("voice_alert")
        await sentence(app, *CLEAR_CONTINUE)
        assert holder(app) is not None
    finally:
        await app.session.close()


@pytest.mark.parametrize("make", [paused_app, running_app])
@pytest.mark.parametrize("faint", [True, False])
async def test_continue_is_no_yes_to_a_number_read_back_however_faint_the_request_was(make, faint):
    app = await make()
    try:
        app.live.sound, app.live._hands.steer = True, takes_changes
        words = "change the amount to 48250"
        app.live._spotter = FakeSpotter(words.upper())
        await spoken(app)
        app.live._pending[0].faint = faint
        await app.backend.says(LiveEvent("heard", text=words, reason=ONE_HEARING), ear("change", words),
                               LiveEvent("turn_done"), LiveEvent("turn_done"))
        await sentence(app, *CLEAR_CONTINUE)
        assert holder(app) == "voice"
    finally:
        await app.session.close()


@pytest.mark.parametrize("cloud, local, short", [("继续", "请你继续", True), ("继续", "请你继续吧", False), ("请你继续吧", "", False)])
def test_a_sentence_is_as_long_as_the_longer_of_its_two_hearings(cloud, local, short):
    assert LiveVoice._a_word_or_two(SimpleNamespace(heard=[cloud], local_words=local)) is short


@pytest.mark.parametrize("make", [paused_app, hands_paused_app])
@pytest.mark.parametrize("words, quote", [("Yes, you can continue now.", "continue"), ("继续执行任务", "继续"),
                                          ("好的，请你继续吧", "继续")])
async def test_a_longer_continue_quoted_in_part_does_not_block_the_next_one(make, words, quote):
    app = await make()
    try:
        await sentence(app, words.upper(), LiveEvent("heard", text=words), ear("resume", quote))
        assert holder(app) is not None
        await sentence(app, *CLEAR_CONTINUE)
        assert holder(app) is None
    finally:
        await app.session.close()


@pytest.mark.parametrize("make", [paused_app, hands_paused_app])
@pytest.mark.parametrize("local, cloud, app_says", [
    ("位置", "体を", "请告诉我名字或位置"),  # Windows, 2026-12-22
    ("RENDER JAN TING", "任务已暂停，说继续", "任务已暂停，说继续"),
])
@pytest.mark.parametrize("kind", ["request", "change", None])
async def test_an_echo_that_one_hearing_got_wrong_blocks_nothing_and_is_not_told_as_lost(make, local, cloud, app_says, kind):
    app = await make()
    try:
        app.live._app_said = {1: app_says}
        app.live._spotter = FakeSpotter(local)
        await spoken(app)
        app.live._pending[0].near_playback = True
        before = len(app.of("voice_alert"))
        await app.backend.says(LiveEvent("heard", text=cloud), *([ear(kind, cloud)] if kind else []), LiveEvent("turn_done"))
        assert not [e for e in app.of("voice_alert")[before:] if "暂停" in str(e.fields["text"])]
        await sentence(app, *CLEAR_CONTINUE)
        assert holder(app) is None
    finally:
        await app.session.close()


@pytest.mark.parametrize("make", [paused_app, hands_paused_app])
@pytest.mark.parametrize("over_the_app", [True, False])
@pytest.mark.parametrize("local, cloud, quote", [
    ("继续", "继续，改成500", "继续"), ("继续", "改成5，继续", "继续"), ("CONTINUE", "use row 2, continue", "continue"),
    ("CONTINUE", "don't continue, use the second row", "continue"),
    ("DON'T CONTINUE USE THE SECOND ROW", "continue", "continue"),
])
async def test_a_change_that_one_hearing_cut_to_continue_must_be_said_again(make, over_the_app, local, cloud, quote):
    app = await make()
    try:
        app.live._app_said = {1: f"{APP_SAYS} 任务已暂停，说继续"} if over_the_app else {}
        app.live._spotter = FakeSpotter(local)
        await spoken(app)
        app.live._pending[0].near_playback = over_the_app
        await app.backend.says(LiveEvent("heard", text=cloud), ear("resume", quote), LiveEvent("turn_done"))
        await sentence(app, *CLEAR_CONTINUE)
        assert holder(app) is not None
    finally:
        await app.session.close()


@pytest.mark.parametrize("make", [paused_app, hands_paused_app])
@pytest.mark.parametrize("local, words", [
    ("OK PLEASE CONTINUE", "OK, please go ahead and continue."), ("好继续吧", "好的，那请你继续吧"), ("JI SHU", "请继续执行任务"),
])
async def test_a_polite_continue_that_this_computer_heard_in_part_leaves_no_pause_that_voice_cannot_end(make, local, words):
    app = await make()
    try:
        await sentence(app, local, LiveEvent("heard", text=words), ear("resume", words))
        await sentence(app, *CLEAR_CONTINUE)
        assert holder(app) is None
    finally:
        await app.session.close()


async def test_the_echo_of_a_number_written_in_words_is_not_lost():
    app = await paused_app()
    try:
        app.live._app_said = {1: "Send 500 dollars? Say yes."}
        app.live._spotter = FakeSpotter("SEND FIVE HUNDRED DOLLARS SAY YES")
        await spoken(app)
        app.live._pending[0].near_playback = True
        await app.backend.says(LiveEvent("heard", text="say yes"), LiveEvent("turn_done"))
        await sentence(app, *CLEAR_CONTINUE)
        assert holder(app) is None
    finally:
        await app.session.close()


@pytest.mark.parametrize("make", [paused_app, hands_paused_app, running_app])
@pytest.mark.parametrize("cloud, local, kind", [
    ("继续", "不要继续，改成第二行", None), ("continue", "DON'T CONTINUE USE THE SECOND ROW", None),
    ("继续", "不要继续，改成第二行", "resume"),
])
async def test_the_bar_quotes_the_whole_change_and_not_the_part_that_one_hearing_kept(make, cloud, local, kind):
    app = await make()
    try:
        before = len(app.of("voice_alert"))
        await sentence(app, local, LiveEvent("heard", text=cloud), *([ear(kind, cloud)] if kind else []))
        told = [str(e.fields["text"]) for e in app.of("voice_alert")[before:]]
        assert any(local in text for text in told) and not any(f"“{cloud}”" in text for text in told)
    finally:
        await app.session.close()


@pytest.mark.parametrize("make", [paused_app, hands_paused_app, running_app])
@pytest.mark.parametrize("cloud, noise", [("Nimm die zweite Zeile.", "NEAM DEE TSVY TAH TSY LEH NOW"),
                                          ("改成汇编", "GUY CHUNG HWAY BEE ANN OK")])
async def test_the_bar_quotes_the_transcript_and_not_longer_noise_from_this_computer(make, cloud, noise):
    app = await make()
    try:
        before = len(app.of("voice_alert"))
        await sentence(app, noise, LiveEvent("heard", text=cloud))
        told = [str(e.fields["text"]) for e in app.of("voice_alert")[before:]]
        assert any(cloud in text for text in told) and not any(noise in text for text in told)
    finally:
        await app.session.close()


async def test_the_box_gets_the_transcript_and_not_longer_noise_from_this_computer():
    app = App(spotter=FakeSpotter("OPEN SO FAR E AND FIND FLY TS TO ROW ME"))
    await app.voice_on()
    try:
        app.live._reply_timeout_s = 0.02
        await app.speak()
        await app.backend.says(LiveEvent("heard", text="Open Safari and find flights to Rome"))
        async with asyncio.timeout(3):
            while not app.of("voice_request"):
                await asyncio.sleep(0.005)
        assert [e.fields["text"] for e in app.of("voice_request")] == ["Open Safari and find flights to Rome"]
    finally:
        await app.session.close()
