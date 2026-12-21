"""P0, a customer's requirement (2026-12-21): a change said mid-task that is not delivered leaves the task paused. It
never goes on with the old plan. A sentence said while a task runs lets the hold go only when what it said was
handled: a change taken, a request queued, a control applied, a card answered, or nothing but a backchannel."""
import asyncio

import pytest



from .test_live_voice import SLOW, App, FakeAgent, LiveEvent, Steerable, call

UNDELIVERED = "没听清，任务已暂停，请再说一遍"


class Refusing(Steerable):
    def steer(self, text):
        self.steered.append(text)
        return False


def running(agent=None):
    return App(agent or Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW))


def holder(app):
    return app.session._arbiter.holder if app.session._arbiter.paused else None


async def said_while_running(app, heard, *calls):
    await app.voice_on()
    await app.start()
    await app.speak(heard)
    assert holder(app) == "voice_soft"
    await app.backend.says(*calls, LiveEvent("turn_done"))
    await asyncio.sleep(0.02)


def paused_and_told(app):
    assert holder(app) == "voice", holder(app)
    alerts = [e.fields["text"] for e in app.of("voice_alert")]
    assert alerts and (UNDELIVERED in alerts[-1] or alerts[-1].startswith("Didn't catch that: paused"))


# --- (a) a change the task did not take -----------------------------------------------------------------------
async def test_a_change_the_task_did_not_take_leaves_it_paused():
    app = running(Refusing([("Reading", "app.read()")] * 30, step_delay=SLOW))
    await said_while_running(app, "改成发给李四", call("steer", text="改成发给李四"))
    paused_and_told(app)
    await app.session.close()


# --- (b) a change or request whose words were not caught -------------------------------------------------------
@pytest.mark.parametrize("heard", ["", "发", "听一下"])  # nothing heard; too short; sounds like a hold
@pytest.mark.parametrize("intent", ["steer", "start_task"])
async def test_a_change_with_no_words_caught_leaves_the_task_paused(heard, intent):
    app = running()
    await said_while_running(app, heard, call(intent, text="改成发给李四"))
    if heard == "听一下":  # taken for "停一下": paused as asked, which the panel shows
        assert holder(app) == "voice"
    else:
        paused_and_told(app)
    await app.session.close()


# --- what lets go -----------------------------------------------------------------------------------------------
async def test_a_backchannel_lets_the_task_go_on():
    app = running()
    await said_while_running(app, "嗯")
    assert holder(app) is None
    await app.session.close()


async def test_a_taken_change_lets_the_task_go_on():
    app = running()
    await said_while_running(app, "改成发给李四", call("steer", text="改成发给李四"))
    assert app.session.agent.steered if hasattr(app.session, "agent") else True
    assert holder(app) is None and not app.of("voice_alert")
    await app.session.close()


async def test_a_queued_request_lets_the_task_go_on():
    app = running()
    await said_while_running(app, "然后打开备忘录新建一个笔记", call("start_task", text="新建笔记"))
    assert app.of("voice_queue")[-1].fields["count"] == 1
    assert holder(app) is None and not app.of("voice_alert")
    await app.session.close()


# --- (c) the ear made no call (it took the sentence for chat): only a backchannel or a short noise lets go ----------
@pytest.mark.parametrize("heard", ["改成发给李四", "能帮我打开微信吗？", "把它删掉吧", "那个红色的", "send it to Bob instead",
                                   "现在做到哪了？", "how far along are you?"])
async def test_a_sentence_the_ear_made_no_call_for_leaves_the_task_paused(heard):
    # A question still gets the ear's answer; the user says 继续 (the user's rule: no keyword lists, 2026-12-21).
    app = running()
    await said_while_running(app, heard)
    if heard == "把它删掉吧":  # vague: held already, the ear asked which one
        assert holder(app) == "voice"
    else:
        paused_and_told(app)
    await app.session.close()


async def test_a_long_sentence_with_no_words_heard_leaves_the_task_paused():
    # Like turn 18 of the v8.1 test: 1.5 s of speech and no transcript is a lost command, not a cough.
    from .test_live_voice import _Clock
    app = running()
    clock = app.live._clock = _Clock()
    await app.voice_on()
    await app.start()
    await app.live.speech_start()
    await app.live.audio(b"\0" * 3200)
    clock.now += 1.5
    await app.live.speech_end()
    await app.backend.says(LiveEvent("turn_done"))
    await asyncio.sleep(0.02)
    paused_and_told(app)
    await app.session.close()


# --- review of the P0 fix ---------------------------------------------------------------------------------------
async def test_an_undelivered_change_spoken_over_by_a_backchannel_still_leaves_the_task_paused():
    app = running(Refusing([("Reading", "app.read()")] * 30, step_delay=SLOW))
    await app.voice_on()
    await app.start()
    await app.speak("改成搜百度")
    await app.backend.says(call("steer", text="改成搜百度"))  # not taken
    await app.speak("嗯")  # said before the first reply ended
    await app.backend.says(LiveEvent("turn_done"))  # the first sentence's end, spoken over
    await app.backend.says(LiveEvent("turn_done"))  # the backchannel's
    await asyncio.sleep(0.02)
    paused_and_told(app)
    await app.session.close()


async def test_one_thing_done_does_not_deliver_another():
    # Review: "下一个不要了，改成搜百度": the cancel was done, the change was not taken; the task must not go on.
    from openskydive_bridge.live_voice import _Turn
    app = running()
    turn = _Turn(1, task_epoch=0)
    turn.intents, turn.done = ["cancel_next", "steer"], ["cancel_next"]
    assert not app.live._handled(turn)
    turn.done.append("steer")
    assert app.live._handled(turn)
    await app.session.close()


async def test_an_undelivered_change_said_with_a_card_open_keeps_the_task_paused_after_the_card():
    from .test_live_voice_answer import asking
    app = await asking(answers=False)
    await app.speak("别发，改成存草稿")
    await app.backend.says(call("steer", text="改成存草稿"), LiveEvent("turn_done"))
    await asyncio.sleep(0.02)
    assert app.session._arbiter.holder == "voice"  # outlasts the card: the old plan does not go on after Allow
    await app.session.close()


# --- should-fixes taken after the P0 review ---------------------------------------------------------------------
@pytest.mark.parametrize("said", ["no", "nope", "No!"])
async def test_a_no_said_during_a_task_is_an_objection_and_keeps_it_paused(said):
    app = running()
    await said_while_running(app, said)
    assert holder(app) == "voice"
    await app.session.close()


async def test_a_short_sentence_the_model_heard_with_no_transcript_keeps_the_task_paused():
    # Handed over (the model has its audio) and no words came back: a 0.8 s "换成百度" may be in it.
    from .test_live_voice import _Clock
    app = running()
    clock = app.live._clock = _Clock()
    await app.voice_on()
    await app.start()
    await app.live.speech_start()
    await app.live.audio(b"\0" * 3200)
    clock.now += 0.7
    await app.live.speech_end()
    assert not app.live._pending[-1].local
    await app.backend.says(LiveEvent("turn_done"))
    await asyncio.sleep(0.02)
    paused_and_told(app)
    await app.session.close()


async def test_only_a_short_noise_that_never_left_this_machine_lets_the_task_go_on():
    # The rule, on the sentence itself: no words, under NOISE_UNDER_S, and its audio never sent. Today a sentence stays
    # here only when it could not be handed over (no connection), so in practice a sentence with no words holds.
    from openskydive_bridge.live_voice import _Turn
    app = running()
    turn = _Turn(1, task_epoch=0, began=10.0)
    turn.ended, turn.local = 10.7, True
    assert app.live._handled(turn)  # kept here (``local``): a cough or a click
    turn.local = False
    assert not app.live._handled(turn)  # sent: its words may be what did not come back
    turn.local, turn.ended = True, 11.5
    assert not app.live._handled(turn)  # long: a lost command, not a cough
    await app.session.close()


# --- no words: released only on the ear's positive word that there was no speech -------------------------------
async def _no_words_sentence(app, *events):
    await app.voice_on()
    await app.start()
    await app.live.speech_start()
    await app.live.audio(b"\0" * 3200)
    await app.live.speech_end()
    await app.backend.says(*events, LiveEvent("turn_done"))
    await asyncio.sleep(0.02)


async def test_gemini_a_sentence_the_ear_found_no_speech_in_lets_the_task_go_on():
    # Gemini: no ACTIVITY_START for it, ended in its place with no reply (the ear's "no_speech").
    app = running()
    await _no_words_sentence(app, LiveEvent("progress", text="no_speech"))
    assert holder(app) is None and not app.of("voice_alert")
    await app.session.close()


async def test_gemini_a_sentence_whose_words_did_not_come_keeps_the_task_paused():
    app = running()
    await _no_words_sentence(app)  # only "no transcript arrived": the lost-command case (turn 18)
    paused_and_told(app)
    await app.session.close()


async def test_a_no_speech_word_does_not_release_a_sentence_with_words():
    app = running()
    await app.voice_on()
    await app.start()
    await app.speak("改成发给李四")
    await app.backend.says(LiveEvent("progress", text="no_speech"), LiveEvent("turn_done"))
    await asyncio.sleep(0.02)
    paused_and_told(app)
    await app.session.close()
