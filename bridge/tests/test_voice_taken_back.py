"""A request taken back in the next sentence ("算了", "取消", "never mind") does not run when the voice model understands
that sentence so; the same words over a running task pause it."""
import asyncio

import pytest

from openskydive_bridge.arbiter import user_input
from openskydive_bridge.live_asr_chat import API_BASE_VARIABLE, CHAT_MODEL_VARIABLE, AsrChatLive
from openskydive_bridge.live_voice import NOTHING_RUNS_ZH, START_WAIT_S
from openskydive_bridge.voice_decide import CANCEL_QUEUED, DEFAULT, NOTHING, PAUSE, State, decide

from .test_live_asr_chat import ScriptedAsr, _chat_response, _intent, _mock_transport
from .test_live_voice import SLOW, App, EveryApp, FakeAgent, LiveEvent, Steerable, _Clock, ear
from .test_live_voice_answer import asking
from .test_local_words import FakeSpotter
from .test_voice_decide import said

ASKED = "打开计算器算一下三加五"
DONE = LiveEvent("turn_done")


def idle_app(**more):
    return App(Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW), **more)


def requests(app):
    return [e.fields["text"] for e in app.of("voice_request")]


def holder(app):
    return app.session._arbiter.holder


async def ask(app, words=ASKED):
    await app.speak(words)
    await app.backend.says(ear("request", words), DONE)


async def ask_then_speak_on(app, words=ASKED):
    """The usual timing: the next sentence begins before the reply to the request has come."""
    await app.speak(words)
    await app.live.speech_start()
    await app.live.audio(b"\0" * 3200)
    await app.backend.says(ear("request", words), DONE)
    assert not requests(app)


async def end_with(app, heard, *calls):
    await app.live.speech_end()
    await app.backend.says(*([LiveEvent("heard", text=heard)] if heard else []), *calls, DONE)


async def begins(app, words=ASKED):
    await app.send("start", task="t1", text=words, mode="act")
    assert app.session._running()


# --- a request that waits for the sentence being said -------------------------------------------------------------
@pytest.mark.parametrize("words, kind", [("算了，不用了", "cancel_queued"), ("取消", "stop"), ("never mind", "cancel_queued"),
                                         ("先放着", "pause")])
async def test_a_request_taken_back_in_the_next_sentence_never_starts(words, kind):
    app = idle_app()
    await app.voice_on()
    await ask_then_speak_on(app)
    await end_with(app, words, ear(kind, words))
    assert not requests(app) and not app.live._deferred
    told = [e.fields for e in app.of("voice_intent") if e.fields["note"].startswith("not started")]
    assert [(e["text"], e["done"]) for e in told] == [(ASKED, False)]
    await app.session.close()


@pytest.mark.parametrize("calls", [[ear("unclear", "算了")], [ear("cancel_queued", "好的")]])
async def test_a_sentence_the_model_calls_unclear_starts_the_request_paused_and_says_so(calls):
    app = idle_app()
    await app.voice_on()
    await ask_then_speak_on(app)
    await end_with(app, "算了", *calls)
    assert requests(app) == [ASKED]
    alerts = [e.fields["text"] for e in app.of("voice_alert")]
    assert len(alerts) == 1 and "任务先暂停" in alerts[0]
    await begins(app)
    assert holder(app) == "voice"
    await app.speak("继续")
    await app.backend.says(ear("resume", "继续"), DONE)
    assert not app.session._arbiter.paused
    await app.session.close()


@pytest.mark.parametrize("words, calls", [
    ("嗯", [ear("ack", "嗯")]), ("谢谢", [ear("ack", "好的")]), ("谢谢", []), ("嗯", []), ("thanks", [ear("chat", "thanks")]),
    ("妈，我马上来", [ear("chat", "妈，我马上来")]), ("好的", [ear("answer", "好的", answer="allow")]),
    ("现在几点？", [ear("question", "现在几点？")]), ("现在几点？", []), ("继续", [ear("resume", "继续")])])
@pytest.mark.parametrize("answers", [False, True])
async def test_anything_else_after_a_request_lets_it_start(words, calls, answers):
    app = idle_app()
    await app.voice_on(voice_answers=answers)
    app.live.answers = answers
    await ask_then_speak_on(app)
    await end_with(app, words, *calls)
    await begins(app)
    assert requests(app) == [ASKED] and not app.session._arbiter.paused
    await app.session.close()


@pytest.mark.parametrize("told", [[LiveEvent("progress", text="no_speech")], []])
async def test_a_noise_after_a_request_lets_it_start(told):
    app = idle_app()
    await app.voice_on()
    await ask_then_speak_on(app)
    await end_with(app, "", *told)
    await begins(app)
    assert not app.session._arbiter.paused and not app.of("voice_alert")
    await app.session.close()


@pytest.mark.parametrize("kind, begun", [("stop", False), ("unclear", True), ("cancel_queued", True)])
async def test_words_taken_back_and_then_spoken_over_still_count(kind, begun):
    app = idle_app()
    await app.voice_on()
    await ask_then_speak_on(app)
    await app.live.speech_end()
    await app.live.speech_start()
    await app.live.audio(b"\0" * 3200)
    await app.backend.says(LiveEvent("heard", text="算了"))
    app.live._pending[0].heard[:] = ["算了"]
    await app.backend.says(ear(kind, "算了"), DONE)
    app.live._turn.heard.clear()
    await end_with(app, "嗯", ear("ack", "嗯"))
    assert bool(requests(app)) is begun
    if begun:
        await begins(app)
        assert holder(app) == "voice"
    await app.session.close()


async def test_the_apps_own_words_coming_back_hold_nothing():
    app = idle_app()
    await app.voice_on()
    await ask_then_speak_on(app)
    app.live._app_said, app.live._turn.near_playback = {1: "好的，马上打开"}, True
    await end_with(app, "马上打开", ear("unclear", "马上打开"))
    await begins(app)
    assert not app.session._arbiter.paused
    await app.session.close()


async def test_the_cancel_drops_every_request_that_waits():
    app = idle_app()
    await app.voice_on()
    await app.speak(ASKED)
    await app.speak("然后打开备忘录")
    await app.live.speech_start()
    await app.live.audio(b"\0" * 3200)
    app.live._pending[0].heard[:], app.live._pending[1].heard[:] = [ASKED], ["然后打开备忘录"]
    await app.backend.says(ear("request", ASKED), DONE, ear("request", "然后打开备忘录"), DONE)
    assert app.live._deferred and app.live._queued
    await end_with(app, "算了", ear("cancel_queued", "算了"))
    assert not requests(app) and not app.live._queued and app.of("voice_queue")[-1].fields["count"] == 0
    await app.session.close()


async def test_the_cancel_drops_what_waits_behind_a_request_on_its_way_and_not_that_one():
    app = idle_app()
    await app.voice_on()
    await ask(app)
    await ask(app, "然后打开备忘录")
    assert app.live._queued and not app.live._deferred
    await app.speak("算了")
    await app.backend.says(ear("cancel_queued", "算了"), DONE)
    assert not app.live._queued
    await begins(app)
    assert not app.session._arbiter.paused
    await app.session.close()


# --- with the holding words of a sentence that may be a request ("Stop the timer") ---------------------------------------
def alerts(app):
    return [e.fields["text"] for e in app.of("voice_alert")]


@pytest.mark.parametrize("waits", ["for the sentence", "for its task"])
async def test_a_stop_that_drops_or_holds_a_request_does_not_say_that_nothing_runs(waits):
    app = idle_app()
    await app.voice_on()
    if waits == "for the sentence":
        await ask_then_speak_on(app)
    else:
        await ask(app)
        await app.live.speech_start()
        await app.live.audio(b"\0" * 3200)
    await end_with(app, "取消", ear("stop", "取消"))
    assert not alerts(app)
    await app.session.close()


async def test_a_stop_with_nothing_there_says_so():
    app = idle_app()
    await app.voice_on()
    await app.speak("取消")
    await app.backend.says(ear("stop", "取消"), DONE)
    assert alerts(app) == [NOTHING_RUNS_ZH]
    await app.session.close()


async def test_a_held_request_that_has_not_begun_is_something_to_hold():
    app = idle_app()
    await app.voice_on()
    await ask_then_speak_on(app)
    await end_with(app, "呃那个", ear("unclear", "呃那个"))
    app.live._spotter = FakeSpotter("Stop the timer", "Stop the timer")
    await app.speak()
    assert app.of("voice_intent")[-1].fields["intent"] == "pause"  # a hold, as while a task runs: no new request
    await begins(app)
    assert holder(app) == "voice"
    await app.session.close()


async def test_an_unclear_sentence_with_a_holding_word_over_a_task_holds_no_later_request():
    words = "Wait for the thing over there to be done"
    app = idle_app(spotter=FakeSpotter(words, "wait for"))
    await app.voice_on()
    await app.start()
    await app.speak()
    await app.backend.says(LiveEvent("heard", text=words), ear("unclear", words), DONE)
    assert holder(app) == "voice" and app.live._unplaced is None
    await app.send("stop", task="t1")
    app.live._spotter = FakeSpotter(ASKED, ASKED)
    await ask(app)
    await begins(app)
    assert not app.session._arbiter.paused
    await app.session.close()


async def test_a_task_that_begins_forgets_what_was_said_before_it():
    app = idle_app()
    await app.voice_on()
    await ask_then_speak_on(app)
    await app.live.speech_end()
    await app.live.speech_start()
    await app.backend.says(ear("unclear", "呃那个"), DONE)  # spoken over: it would hold the request that waits
    app.live._lost_at = "q1", [app.live._turn]
    assert app.live._unplaced is not None
    await app.start()  # typed
    assert app.live._unplaced is None and app.live._lost_at == ("", [])
    await app.session.close()


# --- a request sent to the app whose task has not begun -------------------------------------------------------------
@pytest.mark.parametrize("kind, paused", [("cancel_queued", True), ("stop", True), ("unclear", True), ("chat", False)])
async def test_a_request_on_its_way_begins_paused_after_the_words(kind, paused):
    app = idle_app()
    await app.voice_on()
    await ask(app)
    await app.speak("算了")
    await app.backend.says(ear(kind, "算了"), DONE)
    await begins(app)
    assert (holder(app) == "voice") is paused
    await app.session.close()


@pytest.mark.parametrize("words, kind", [("算了", "cancel_queued"), ("取消", "stop"), ("先等等", "pause")])
async def test_a_task_that_begins_before_the_reply_to_the_words_is_paused(words, kind):
    app = idle_app()
    await app.voice_on()
    await ask(app)
    await app.speak(words)
    await begins(app)
    await app.backend.says(ear(kind, words), DONE)
    assert app.session._running() and holder(app) == "voice"
    told = app.of("voice_intent")[-1].fields
    assert told["intent"] == "pause" and told["done"]
    await app.speak("继续")
    await app.backend.says(ear("resume", "继续"), DONE)
    assert not app.session._arbiter.paused
    await app.session.close()


@pytest.mark.parametrize("words, kind", [("谢谢", "ack"), ("谢谢", "chat"), ("呃", "unclear")])
async def test_other_words_do_not_pause_a_task_that_begins_before_their_reply(words, kind):
    app = idle_app()
    await app.voice_on()
    await ask(app)
    await app.speak(words)
    await begins(app)
    await app.backend.says(ear(kind, words), DONE)
    assert not app.session._arbiter.paused
    await app.session.close()


async def test_another_agents_task_without_words_is_not_taken_for_the_request():
    app = idle_app()
    await app.voice_on()
    await app.speak("取消")
    app.session._conversations["t9"] = "c9"
    await app.session._begin("t9", "", app.session._agent)
    await app.backend.says(ear("stop", "取消"), DONE)
    assert app.session._running() and not app.session._arbiter.paused
    await app.session.close()


async def test_a_card_stays_open_after_a_cancel_and_its_step_does_not_run():
    app = App(FakeAgent([("Send the report", "app.click('Send')")]), scope=EveryApp())
    await app.voice_on()
    await app.start()
    async with asyncio.timeout(2):
        while not app.of("confirm"):
            await asyncio.sleep(0.01)
    await app.speak("算了")
    await app.backend.says(ear("cancel_queued", "算了"), DONE)
    assert app.session._confirmations.waiting and holder(app) == "voice"
    await app.speak("继续")
    await app.backend.says(ear("resume", "继续"), DONE)
    await app.send("answer", task="t1", id=app.of("confirm")[-1].fields["id"], allow=True)
    async with asyncio.timeout(2):
        while not app.of("done"):
            await asyncio.sleep(0.01)
    assert app.of("done")[-1].fields["steps"] == 0
    await app.session.close()


async def test_words_said_in_a_task_that_ended_are_for_no_task():
    app = idle_app()
    await app.voice_on()
    await ask(app)
    await begins(app)
    await asyncio.sleep(0.01)  # the agent has begun: a run that ends is told to voice
    await app.speak("算了")
    await app.send("stop", task="t1")
    await app.backend.says(ear("cancel_queued", "算了"), DONE)
    assert ("tool_result", "intent", "ignored: said while another task ran") in app.backend.sent
    await app.session.close()


async def test_a_task_the_user_types_meanwhile_is_not_paused():
    app = idle_app()
    await app.voice_on()
    await ask(app)
    await app.speak("算了")
    await begins(app, "打开设置")
    await app.backend.says(ear("cancel_queued", "算了"), DONE)
    assert not app.session._arbiter.paused
    await app.session.close()


async def test_the_hold_is_for_that_request_only():
    app = idle_app()
    clock = app.live._clock = _Clock()
    await app.voice_on()
    await ask_then_speak_on(app)
    await end_with(app, "算了", ear("unclear", "算了"))
    clock.now += START_WAIT_S + 1  # the app never began it
    await app.speak("打开备忘录")
    await app.backend.says(ear("request", "打开备忘录"), DONE)
    await begins(app, "打开备忘录")
    assert not app.session._arbiter.paused
    await app.session.close()


async def test_words_with_no_request_waiting_hold_nothing_later():
    app = idle_app()
    await app.voice_on()
    await app.speak("今天天气真好")
    await app.backend.says(ear("chat", "今天天气真好"), DONE)
    await ask(app)
    await begins(app)
    assert not app.session._arbiter.paused
    await app.session.close()


async def test_words_spoken_over_before_voice_went_off_hold_nothing_in_the_next_session():
    app = idle_app()
    await app.voice_on()
    await ask_then_speak_on(app)
    await app.live.speech_end()
    await app.live.speech_start()
    await app.backend.says(ear("unclear", "算了"), DONE)
    await app.live.turn_off()
    await app.voice_on()
    await ask(app, "打开备忘录")
    await begins(app, "打开备忘录")
    assert not app.session._arbiter.paused
    await app.session.close()


# --- as the second call of one reply -------------------------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["cancel_queued", "stop", "pause"])
async def test_an_ack_and_a_take_back_in_one_reply_start_nothing(kind):
    app = idle_app()
    await app.voice_on()
    await ask_then_speak_on(app)
    await end_with(app, "好的，算了", ear("ack", "好的"), ear(kind, "算了"))
    assert not requests(app)
    await app.session.close()


@pytest.mark.parametrize("kind", ["cancel_queued", "stop"])
async def test_a_continue_and_a_take_back_in_one_reply_leave_the_task_paused(kind):
    app = idle_app()
    await app.voice_on()
    await app.start()
    await app.speak("等等")
    await app.backend.says(ear("pause", "等等"), DONE)
    await app.speak("继续，算了")
    await app.backend.says(ear("resume", "继续，算了"), ear(kind, "算了"), DONE)
    assert holder(app) == "voice"
    await app.session.close()


@pytest.mark.parametrize("kind", ["cancel_queued", "stop"])
async def test_a_yes_and_a_take_back_in_one_reply_allow_no_step(kind):
    app = await asking()
    await app.speak("可以，算了")
    await app.backend.says(ear("answer", "可以，算了", answer="allow"), ear(kind, "算了"), DONE)
    await asyncio.sleep(0.05)
    assert not app.of("voice_answer") and app.session._confirmations.waiting and holder(app) == "voice"
    await app.session.close()


# --- over a running task ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("heard, quote", [("算了", "算了"), ("never mind", "never mind"), ("", "算了")])
async def test_the_words_over_a_running_task_with_nothing_queued_pause_it(heard, quote):
    app = idle_app()
    await app.voice_on()
    await app.start()
    await app.speak(heard)
    await app.backend.says(ear("cancel_queued", quote), DONE)
    assert app.session._running() and holder(app) == "voice"
    told = app.of("voice_intent")[-1].fields
    assert told["intent"] == "pause" and told["done"] and told["note"].startswith("Paused.")
    await app.speak("继续")
    await app.backend.says(ear("resume", "继续"), DONE)
    assert app.session._running() and not app.session._arbiter.paused
    await app.session.close()


async def test_a_part_of_a_sentence_drops_no_queued_request():
    app = idle_app()
    await app.voice_on()
    await app.start()
    await ask(app, "然后打开备忘录")
    await app.speak("取消闹钟")
    await app.backend.says(ear("cancel_queued", "取消"), DONE)
    assert app.live._queued == ["然后打开备忘录"] and holder(app) == "voice"
    await app.session.close()


@pytest.mark.parametrize("by", ["button", "hands"])
async def test_a_pause_that_is_not_voices_stays_as_it_is(by):
    app = idle_app()
    await app.voice_on()
    await app.start()
    if by == "button":
        await app.send("pause", task="t1")
    else:
        app.session._arbiter.signal(user_input("Paused: you used the mouse or keyboard"))
    held_by, told = holder(app), len(app.of("voice_intent"))
    await app.speak("算了")
    await app.backend.says(ear("cancel_queued", "算了"), DONE)
    assert holder(app) == held_by and len(app.of("voice_intent")) == told  # no "say continue" that would do nothing
    await app.session.close()


async def test_a_cancel_the_user_did_not_say_keeps_the_queue_and_pauses_the_task():
    app = idle_app()
    await app.voice_on()
    await app.start()
    await ask(app, "然后打开备忘录")
    await app.speak("改成发给李四")
    await app.backend.says(ear("cancel_queued", "那个不要了"), DONE)
    assert app.live._queued == ["然后打开备忘录"] and holder(app) == "voice"
    assert app.of("voice_alert")
    await app.session.close()


@pytest.mark.parametrize("state, action", [
    ({"running": True}, PAUSE), ({"running": True, "voice_paused": True, "paused_at_start": True}, PAUSE),
    ({"running": True, "queued": True}, CANCEL_QUEUED), ({"starting": True}, CANCEL_QUEUED), ({}, NOTHING),
    ({"starting": True, "echo": True}, NOTHING), ({"running": True, "echo": True}, DEFAULT)])
def test_the_table_for_a_cancel(state, action):
    assert decide(said("cancel_queued", "算了"), State(**state))[0] == action


@pytest.mark.parametrize("kind, state, action", [
    ("unclear", {"starting": True}, DEFAULT), ("unclear", {"queued": True}, DEFAULT), ("unclear", {}, NOTHING),
    ("chat", {"starting": True}, NOTHING), ("question", {"queued": True}, NOTHING), ("chat", {"running": True}, DEFAULT)])
def test_the_table_for_words_that_ask_for_nothing(kind, state, action):
    assert decide(said(kind, "呃那个"), State(**state))[0] == action


# --- Local ASR + Chat: the same rule, through its own requests --------------------------------------------------------
@pytest.mark.parametrize("kind, sent", [("cancel_queued", 0), ("unclear", 1)])
async def test_with_local_asr_and_chat_a_request_taken_back_does_not_run(kind, sent):
    replies = [_chat_response(calls=[_intent("request", ASKED)]), _chat_response(calls=[_intent(kind, "算了")])]
    app = idle_app(backend=lambda: AsrChatLive({API_BASE_VARIABLE: "http://127.0.0.1:8000/v1", CHAT_MODEL_VARIABLE: "local-vlm"},
                                               asr_factory=lambda: ScriptedAsr([ASKED, "算了"]),
                                               transport=_mock_transport(replies, [], delay_s=0.05)))
    await app.voice_on()
    await app.speak()
    await app.live.speech_start()
    await app.live.audio(b"\0" * 3200)
    async with asyncio.timeout(2):
        while not app.live._deferred:
            await asyncio.sleep(0.01)
        await app.live.speech_end()
        while app.live._turn is not None:
            await asyncio.sleep(0.01)
    assert len(requests(app)) == sent
    if sent:
        await begins(app)
        assert holder(app) == "voice"
    await app.session.close()
