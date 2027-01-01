"""A sentence that the ear wrote down and then called nothing for, with no reply (the user's decision, 2027-01-01): the app
carries it out itself. The task's own model says what kind of thing it is (lost_words.py), and from there it goes the
way of the ear's own call. The 17 cases of the case list, with a made-up ear and a made-up model."""
import asyncio

import pytest

from openskydive_bridge import live_voice, lost_words
from openskydive_bridge.arbiter import user_input
from openskydive_bridge.fake_agent import STEP_ASKED
from openskydive_bridge.live_port import ONE_HEARING

from .test_live_voice import SLOW, App, FakeBackend, LiveEvent, Steerable, call, ear

NEW, CHANGE = "打开记事本，写上四五六", "改成五百六十六"
DONE = LiveEvent("turn_done")


class Brain(Steerable):
    """``says``: its answer to each question about a sentence; ``gate``: it answers only once this is set."""

    def __init__(self, says="unclear", steps=30, step_delay=SLOW):
        super().__init__([("Reading", "app.read()")] * steps, step_delay=step_delay)
        self.says, self.asked, self.gate = says, [], None

    async def judge(self, question):
        if "The sentence:" not in question:
            return '{"step": "no"}' if STEP_ASKED in question else "never"
        self.asked.append(question)
        if self.gate is not None:
            await self.gate.wait()
        if isinstance(self.says, Exception):
            raise self.says
        return self.says


def holder(app):
    return app.session._arbiter.holder if app.session._arbiter.paused else None


def asked_to_start(app):
    return [e.fields["text"] for e in app.of("voice_request") if e.fields["submit"]]


async def missed(app, heard, *before):
    """The ear hears the sentence and ends its reply with no call and no sound."""
    await app.speak(heard)
    await app.backend.says(*before, DONE)
    for task in app.overlay_tasks:
        await task


async def running(says="unclear", **more):
    brain = Brain(says, **more)
    app = App(brain)
    await app.voice_on()
    await app.start()
    return app, brain


async def held_question(app, brain, heard):
    """The sentence was missed, and the model has not answered yet: the end of the reply still waits."""
    brain.gate = asyncio.Event()
    await app.speak(heard)
    ending = asyncio.create_task(app.backend.says(DONE))
    for _ in range(1000):
        if brain.asked:
            return ending
        await asyncio.sleep(0)
    raise AssertionError("the model was not asked")


# --- 1 to 5: each kind while a task runs ----------------------------------------------------------------------------
async def test_1_a_new_request_waits_its_turn_and_the_task_goes_on():
    app, brain = await running("request")
    await missed(app, NEW)
    assert app.of("voice_queue")[-1].fields["count"] == 1
    assert holder(app) is None and not app.of("voice_alert") and not brain.steered
    await app.session.close()


async def test_2_a_change_is_made_and_the_task_goes_on():
    app, brain = await running("change")
    await missed(app, CHANGE)
    assert len(brain.steered) == 1 and brain.steered[0].endswith(CHANGE)
    assert holder(app) is None and not app.of("voice_alert")
    await app.session.close()


@pytest.mark.parametrize("says", ["stop", "pause"])
async def test_3_a_stop_or_a_wait_holds_the_task(says):
    app, brain = await running(says)
    await missed(app, "我来写后面的部分")
    assert holder(app) == "voice" and app.session._running()
    assert app.of("voice_intent")[-1].fields["intent"] == "pause" and app.of("voice_intent")[-1].fields["done"]
    await app.session.close()


async def test_3_a_holding_word_holds_the_task_by_the_rule_of_this_computer():
    app, brain = await running("unrelated")
    await missed(app, "等一下")
    assert not brain.asked and holder(app) == "voice"
    await app.session.close()


async def test_3_what_ends_a_paused_task_ends_it_and_a_wait_does_not():
    for says, ends in (("stop", True), ("pause", False)):
        app, brain = await running("pause")
        await missed(app, "我来写后面的部分")
        brain.says = says
        await missed(app, "结束任务吧，不画了")
        assert app.session._running() is not ends
        await app.session.close()


async def test_4_a_go_on_goes_on_after_a_pause():
    app, brain = await running()
    await app.speak("等一下")
    await app.backend.says(ear("pause", "等一下"), DONE)
    assert holder(app) == "voice"
    brain.says = "resume"
    await missed(app, "好了，接着画吧")
    assert holder(app) is None and "The task is paused." in brain.asked[-1]
    await app.session.close()


async def test_4_a_go_on_after_a_lost_sentence_still_waits():
    app, brain = await running("unclear")
    await missed(app, CHANGE)
    brain.says = "resume"
    await missed(app, "好了，接着画吧")
    assert holder(app) == "voice"
    await app.session.close()


@pytest.mark.parametrize("heard", ["嗯，好的，谢谢", "师傅，麻烦前面路口停一下"])  # 5: an ack, 6: said to someone else
async def test_5_and_6_what_asks_for_nothing_lets_the_task_go_on(heard):
    app, brain = await running("unrelated")
    await missed(app, heard)
    assert holder(app) is None and not app.of("voice_alert")
    await app.session.close()


# --- 7: the ear did answer ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("before", [[ear("chat", NEW)], [ear("question", NEW)], [ear("unclear", NEW)],
                                    [LiveEvent("audio", data=b"\0" * 4800)], [LiveEvent("said", text="好的")]])
async def test_7_a_sentence_the_ear_called_or_answered_is_not_asked_about(before):
    app, brain = await running("request")
    await missed(app, NEW, *before)
    assert not brain.asked and holder(app) == "voice"
    await app.session.close()


# --- 8: no task -----------------------------------------------------------------------------------------------------
async def test_8_a_request_with_no_task_starts():
    app = App(Brain("request"))
    await app.voice_on()
    await missed(app, NEW)
    assert asked_to_start(app) == [NEW] and not app.of("voice_alert")
    await app.session.close()


async def test_8_with_no_task_what_is_taken_for_talk_is_still_told():
    # Nothing waits for it, so nothing is gained by silence, and a request taken for talk would be lost unseen.
    app = App(Brain("unrelated"))
    await app.voice_on()
    await missed(app, NEW)
    assert not asked_to_start(app) and app.of("voice_alert")
    await app.session.close()


# --- 9: a question is open ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("when", ["before", "meanwhile"])
async def test_9_nothing_is_asked_or_done_while_a_question_is_open(when):
    app, brain = await running("request")
    hands = app.live._hands
    asking = [when == "before"]
    hands.asking = lambda: asking[0]
    if when == "before":
        await missed(app, "好的，可以")
        assert not brain.asked
    else:
        ending = await held_question(app, brain, "好的，可以")
        asking[0] = True
        brain.gate.set()
        await ending
    assert not app.of("voice_answer") and not app.of("voice_queue") and holder(app) is not None
    await app.session.close()


def test_9_the_answer_can_never_be_a_yes():
    kinds = lost_words.kinds(["x"], paused=True, waiting=["y"])
    assert [lost_words.kind(word, kinds) for word in ("answer", "allow", "yes", "question", "unclear", "never", "", "request change")] == [None] * 8


# --- 10 to 12: something happens before the model answers -----------------------------------------------------------
async def test_10_a_newer_sentence_voids_it_at_once():
    app, brain = await running("change")
    ending = await held_question(app, brain, CHANGE)
    await app.live.speech_start()
    await asyncio.wait_for(ending, 0.5)  # not the whole wait: the new sentence is what counts
    brain.gate.set()
    await asyncio.sleep(0.01)
    assert not brain.steered and holder(app) is not None
    await app.session.close()


async def test_11_the_task_is_held_until_the_answer():
    app, brain = await running("request")
    ending = await held_question(app, brain, NEW)
    assert holder(app) == "voice_soft"
    brain.gate.set()
    await ending
    assert holder(app) is None
    await app.session.close()


@pytest.mark.parametrize(("says", "starts"), [("request", True), ("stop", False)])
async def test_11_when_the_task_ended_meanwhile_a_request_starts_and_a_stop_does_nothing(says, starts):
    app, brain = await running(says, steps=1, step_delay=0.05)
    await asyncio.sleep(0.01)  # its last step is under way as the user speaks
    ending = await held_question(app, brain, NEW)
    await asyncio.sleep(0.15)
    assert not app.session._running()
    brain.gate.set()
    await ending
    assert bool(asked_to_start(app)) is starts
    await app.session.close()


async def test_12_resume_voids_it_and_the_task_goes_on():
    app, brain = await running("change")
    ending = await held_question(app, brain, CHANGE)
    await app.send("resume", task="t1")
    await asyncio.wait_for(ending, 0.5)
    assert holder(app) is None and not brain.steered
    await app.session.close()


async def test_12_stop_voids_it():
    app, brain = await running("request")
    ending = await held_question(app, brain, NEW)
    await app.send("stop", task="t1")
    await asyncio.wait_for(ending, 0.5)
    assert not asked_to_start(app) and not app.session._running()
    await app.session.close()


async def test_12_voice_off_voids_it():
    app, brain = await running("request")
    ending = await held_question(app, brain, NEW)
    await app.send("set_live_voice", on=False)
    await asyncio.wait_for(ending, 0.5)
    assert not app.of("voice_queue") and not asked_to_start(app)
    await app.session.close()


async def test_12_hands_on_the_desk_keep_their_pause():
    app, brain = await running("change")
    ending = await held_question(app, brain, CHANGE)
    app.session._arbiter.signal(user_input("Paused: you used the mouse or keyboard"))
    brain.gate.set()
    await ending
    assert holder(app) == "user_input"
    await app.session.close()


# --- 13: once only --------------------------------------------------------------------------------------------------
async def test_13_a_call_that_comes_late_does_nothing_more():
    app, brain = await running("request")
    await missed(app, NEW)
    await app.backend.says(call("start_task", text=NEW), ear("request", NEW), DONE)
    assert app.of("voice_queue")[-1].fields["count"] == 1 and len(brain.asked) == 1
    await app.session.close()


async def test_13_the_ear_gets_no_result_of_a_call_it_did_not_make():
    app, brain = await running("request")
    await missed(app, NEW)
    assert not [sent for sent in app.backend.sent if sent[0] in ("tool_result", "respond", "note")]
    await app.session.close()


# --- 14, 15: sentences that are not asked about ---------------------------------------------------------------------
async def test_14_no_words_are_not_asked_about():
    app, brain = await running("request")
    await missed(app, "")
    assert not brain.asked
    await app.session.close()


@pytest.mark.parametrize("flag", ["faint", "withheld", "cut_in", "no_speech"])
async def test_15_faint_or_cut_speech_is_not_asked_about(flag):
    app, brain = await running("request")
    await app.speak(NEW)
    setattr(app.live._turn, flag, True)
    await app.backend.says(DONE)
    assert not brain.asked and not app.of("voice_queue")
    await app.session.close()


async def test_15_words_that_this_computer_heard_and_the_ear_did_not_write_down_are_not_guessed():
    app, brain = await running("request")
    await app.speak("打开记事本")
    app.live._turn.local_words = "先不要打开记事本，把第二行改成五百六十六"
    await app.backend.says(DONE)
    assert not brain.asked and holder(app) == "voice"
    await app.session.close()


async def test_15_private_mode_sends_nothing():
    app, brain = await running("request")
    app.session._private = True
    await missed(app, NEW)
    assert not brain.asked
    await app.session.close()


# --- 16, 17: no reply, and a sentence spoken over -------------------------------------------------------------------
async def test_16_with_no_reply_at_all_the_words_may_not_be_whole_and_nothing_runs():
    brain = Brain("request")
    app = App(brain, reply_timeout_s=0.02)
    await app.voice_on()
    await app.start()
    await app.speak(NEW)
    await asyncio.sleep(0.2)
    assert not brain.asked and holder(app) == "voice"
    await app.session.close()


async def test_17_a_sentence_spoken_over_is_not_asked_about():
    app, brain = await running("request")
    await app.speak(NEW)
    await app.live.speech_start()
    await app.backend.says(DONE)
    assert not brain.asked and holder(app) is not None
    await app.session.close()


# --- what cannot be dealt with is told, as before -------------------------------------------------------------------
@pytest.mark.parametrize("says", ["unclear", "never", "", "I think it is a request", RuntimeError("no model")])
async def test_an_unclear_or_failed_answer_keeps_the_task_paused_and_says_so(says):
    app, brain = await running(says)
    await missed(app, NEW)
    assert holder(app) == "voice" and app.of("voice_alert") and not app.of("voice_queue")
    await app.session.close()


async def test_a_slow_answer_is_not_waited_for(monkeypatch):
    monkeypatch.setattr(live_voice.lost_words, "WAIT_S", 0.02)
    app, brain = await running("request")
    brain.gate = asyncio.Event()
    await missed(app, NEW)
    assert holder(app) == "voice" and app.of("voice_alert") and not app.of("voice_queue")
    await app.session.close()


async def test_the_wait_is_not_taken_for_a_lost_connection(monkeypatch):
    brain = Brain("request")
    app = App(brain, reply_timeout_s=0.05)
    await app.voice_on()
    await app.start()
    brain.gate = asyncio.Event()
    await app.speak(NEW)
    await asyncio.sleep(0.03)
    ending = asyncio.create_task(app.backend.says(DONE))
    await asyncio.sleep(0.06)
    assert not app.backend.closed
    brain.gate.set()
    await ending
    assert app.of("voice_queue")[-1].fields["count"] == 1
    await app.session.close()


async def test_a_number_to_read_back_is_asked_about_on_the_bar_and_not_by_the_ear():
    class Speaks(FakeBackend):
        async def respond(self, call_id, name, result):
            self.sent.append(("respond", name, result))

    app = App(Brain("request"), backend=Speaks)
    await app.voice_on()
    await app.live.speech_start()
    await app.live.audio(b"\0" * 3200)
    await app.backend.says(LiveEvent("heard", text="给 13800138000 发短信说我到了", reason=ONE_HEARING))
    await app.live.speech_end()
    await app.backend.says(DONE)
    assert not asked_to_start(app) and app.of("voice_alert")
    assert not [sent for sent in app.backend.sent if sent[0] == "respond"]
    await app.session.close()


@pytest.mark.parametrize("task", [False, True])
async def test_what_only_points_at_something_is_asked_about_and_does_not_run(task):
    app = App(Brain("which"))
    await app.voice_on()
    if task:
        await app.start()
    await missed(app, "点一下那个按钮")
    assert not app.of("voice_queue") and not asked_to_start(app) and "哪" in str(app.of("voice_alert")[-1].fields["text"])
    assert holder(app) == ("voice" if task else None)
    await app.session.close()


async def test_the_log_has_the_kind_and_the_wait_and_no_words():
    app, brain = await running("request")
    await missed(app, NEW)
    ((_, mark),) = [m for m in app.marks if m[0] == "live_asked_brain"]
    assert mark["kind"] == "request" and mark["ms"] >= 0 and NEW not in repr(app.marks)
    await app.session.close()


def test_the_question_has_no_password_in_it():
    from openskydive_bridge.session import _lost_question
    asked, _ = _lost_question("密码是 Tr0ub4dor&3，登录邮箱", ["用密码 Hunter2xyz 登录"], False, [])
    assert "Tr0ub4dor" not in asked and "Hunter2xyz" not in asked
