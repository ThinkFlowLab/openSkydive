"""A task that the user asked for by voice begins while they are saying something more: it takes no step until that sentence is
decided, and a stop in it holds the task."""
import asyncio

import pytest

from openskydive_bridge.live_voice import WORD_PAUSED_EN, WORD_PAUSED_ZH

from .test_live_voice import SLOW, App, LiveEvent, Steerable, ear

ASKED = "打开计算器算一下三加五"
DONE = LiveEvent("turn_done")


class Here:
    """This computer's recognizer: the test says what it hears."""

    words = ""

    def begin(self):
        pass

    def accept(self, _pcm):
        return self.words

    def finish(self):
        return self.words


async def listening():
    here = Here()
    app = App(Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW), spotter=here)
    app.here = here
    await app.voice_on()
    return app


async def asked():
    app = await listening()
    app.here.words = ASKED
    await app.speak()
    await app.backend.says(LiveEvent("heard", text=ASKED), ear("request", ASKED), DONE)
    assert len(app.of("voice_request")) == 1
    return app


async def begins_to_say(app, words):
    app.here.words = words
    await app.live.speech_start()
    await app.live.audio(b"\1" * 640)


async def begins(app, words=ASKED):
    await app.send("start", task="t1", text=words, mode="act")
    assert app.session._running()


async def ends(app, words, *calls):
    await app.live.speech_end()
    if app.live._pending:
        await app.backend.says(LiveEvent("heard", text=words), *calls, DONE)


def holder(app):
    return app.session._arbiter.holder if app.session._arbiter.paused else None


@pytest.mark.parametrize("words, calls", [
    ("停", ()), ("等一下", ()), ("Stop the timer", ()), ("你先别做这个了", (ear("pause", "你先别做这个了"),)),
    ("算了吧不用做了", (ear("cancel_queued", "算了吧不用做了"),)), ("取消这个好不好", (ear("stop", "取消这个好不好"),))])
async def test_a_stop_being_said_as_the_task_begins_holds_it(words, calls):
    app = await asked()
    await begins_to_say(app, words)
    await begins(app)
    assert holder(app) == "voice_soft"  # no step while the user speaks
    await ends(app, words, *calls)
    assert holder(app) == "voice"
    await app.session.close()


@pytest.mark.parametrize("words, calls", [("谢谢你啊朋友", (ear("ack", "谢谢你啊朋友"),)), ("今天天气真好", (ear("chat", "今天天气真好"),)),
                                          ("谢谢你啊朋友", ()), ("呃那个这个怎么说", (ear("unclear", "呃那个这个怎么说"),))])
async def test_anything_else_being_said_lets_it_go_on(words, calls):
    app = await asked()
    await begins_to_say(app, words)
    await begins(app)
    await ends(app, words, *calls)
    assert holder(app) is None
    await app.session.close()


async def test_a_sentence_that_gets_no_answer_holds_the_task_and_says_so():
    app = await asked()
    app.live._reply_timeout_s = 0.02
    await begins_to_say(app, "你先别做这个了")
    await begins(app)
    await app.live.speech_end()
    async with asyncio.timeout(3):
        while holder(app) != "voice":
            await asyncio.sleep(0.005)
    assert "没听清" in app.of("voice_alert")[-1].fields["text"]
    await app.session.close()


async def test_a_change_said_as_the_task_begins_is_not_dropped_in_silence():
    app = await asked()
    words = "不对改成四加六"
    await begins_to_say(app, words)
    await begins(app)
    await ends(app, words, ear("change", words))
    assert app.session._agent.steered or app.of("voice_alert")
    await app.session.close()


async def test_a_click_taken_back_as_the_task_begins_lets_it_go_on():
    app = await asked()
    await begins_to_say(app, "")
    await begins(app)
    await app.live.speech_cancel()
    assert holder(app) is None
    await app.session.close()


@pytest.mark.parametrize("words, began, held", [("停", ASKED, "voice"), ("谢谢你啊朋友", ASKED, "voice_soft"),
                                                  ("停", "打开设置", None)])
async def test_a_holding_word_holds_the_new_task_as_soon_as_it_is_heard(words, began, held):
    app = await asked()
    await begins_to_say(app, words)
    await begins(app, began)
    await app.live.audio(b"\1" * 640)  # still speaking
    assert holder(app) == held
    await app.live.audio(b"\1" * 640)
    assert sum(name == "live_cut_at_once" for name, _ in app.marks) == (held == "voice")
    await app.session.close()


@pytest.mark.parametrize("words, stop, told", [
    ("打开计时器，然后把它停下来", "把它停下来", WORD_PAUSED_ZH), ("open the timer and then stop it", "stop it", WORD_PAUSED_EN)])
async def test_a_request_with_a_stop_in_the_same_sentence_begins_paused_and_the_bar_says_why(words, stop, told):
    app = await listening()
    app.here.words = words
    await app.speak()
    await app.backend.says(LiveEvent("heard", text=words), ear("request", words), ear("stop", stop), DONE)
    assert [e.fields["text"] for e in app.of("voice_alert")] == [told]
    await begins(app, words)
    assert holder(app) == "voice"
    await app.session.close()


async def test_a_stop_beside_an_ack_with_nothing_on_its_way_says_nothing_of_a_pause():
    app = await listening()
    words = "好的，那个先别做了"
    app.here.words = words
    await app.speak()
    await app.backend.says(LiveEvent("heard", text=words), ear("ack", "好的"), ear("stop", "那个先别做了"), DONE)
    assert not any(e.fields["text"] == WORD_PAUSED_ZH for e in app.of("voice_alert"))
    await app.session.close()


async def test_the_request_itself_does_not_hold_the_task_it_starts():
    app = await listening()
    app.here.words = ASKED
    await app.speak()
    await app.backend.says(LiveEvent("heard", text=ASKED), ear("request", ASKED))  # its reply has not ended yet
    await begins(app)
    assert holder(app) is None
    await app.session.close()


async def test_a_sentence_that_was_decided_already_does_not_hold_the_task():
    app = await asked()
    await begins_to_say(app, "谢谢你啊朋友")
    await app.live.speech_end()
    await app.backend.says(LiveEvent("heard", text="谢谢你啊朋友"), ear("ack", "谢谢你啊朋友"))
    await begins(app)
    assert holder(app) is None
    await app.session.close()


async def test_a_stop_with_nothing_to_stop_is_shown_as_not_done():
    app = await listening()
    await begins_to_say(app, "停")
    await app.live.speech_end()
    told = app.of("voice_intent")[-1].fields
    assert (told["intent"], told["done"], told["note"]) == ("pause", False, "nothing to pause")
    await app.session.close()


async def test_a_stop_that_was_spoken_over_still_holds_a_task_that_began_meanwhile():
    app = await asked()
    words = "取消这个好不好"
    await begins_to_say(app, words)
    await app.live.speech_end()
    await begins_to_say(app, "谢谢你啊朋友")
    await begins(app)
    await app.backend.says(LiveEvent("heard", text=words), ear("stop", words), DONE)
    assert holder(app) == "voice"
    await app.session.close()


async def test_a_task_the_user_typed_is_not_held():
    app = await asked()
    await begins_to_say(app, "停")
    await begins(app, "打开设置")
    assert holder(app) is None
    await app.session.close()


async def test_a_stop_said_before_the_request_holds_nothing_asked_for_after_it():
    app = await listening()
    await begins_to_say(app, "停")
    await app.live.speech_end()
    app.here.words = ASKED
    await app.speak()
    await app.backend.says(LiveEvent("heard", text=ASKED), ear("request", ASKED), DONE)
    await begins(app)
    assert holder(app) is None
    await app.session.close()
