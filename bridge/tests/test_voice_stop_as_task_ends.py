"""A task ends while the user is speaking and a request is queued behind it: the request waits for that sentence, which
may be a stop or drop it."""
import asyncio

import pytest

from openskydive_bridge.arbiter import user_input

from .test_live_voice import App, FakeBackend, LiveEvent, ear
from .test_local_words import FakeSpotter
from .test_voice_queue_order import OneByOne, until

NEXT = "然后把这些文件都删掉"
DONE = LiveEvent("turn_done")


async def speaking(heard="", spotter=None, before_end=None):
    """A task ends by itself while the user says ``heard``; ``NEXT`` is queued behind it."""
    agent = OneByOne()
    app = App(agent, spotter=spotter)
    await app.voice_on()
    await app.send("start", task="t1", text="打开计算器", mode="act")
    await until(lambda: len(agent.ends) == 1)
    app.live._queued.append(NEXT)
    if before_end is not None:
        await before_end(app)
    await app.live.speech_start()
    await app.live.audio(b"\0" * 3200)
    agent.ends[0].set()
    await until(lambda: not app.session._running())
    await asyncio.sleep(0.02)
    if heard:
        await app.backend.says(LiveEvent("heard", text=heard))
    return app


def requests(app):
    return [e.fields["text"] for e in app.of("voice_request")]


async def begins(app):
    await app.send("start", task="t2", text=NEXT, mode="act")
    assert app.session._running()


def alerts(app):
    return [e.fields["text"] for e in app.of("voice_alert")]


@pytest.mark.parametrize("heard, kind", [("停", "pause"), ("取消", "stop"), ("别弄了", "stop")])
async def test_a_stop_said_as_a_task_ends_holds_the_next_one(heard, kind):
    app = await speaking(heard)
    assert not requests(app)  # it waits for the sentence
    await app.live.speech_end()
    await app.backend.says(ear(kind, heard), DONE)
    assert requests(app) == [NEXT] and not alerts(app)  # said once it begins held (#1158)
    await begins(app)
    assert app.session._arbiter.holder == "voice" and "下一个任务先暂停" in alerts(app)[-1]
    await app.speak("继续")
    await app.backend.says(ear("resume", "继续"), DONE)
    assert not app.session._arbiter.paused
    await app.session.close()


@pytest.mark.parametrize("kind", ["pause", "stop", "cancel_queued"])
async def test_a_stop_beside_an_ack_in_one_sentence_holds_the_next_one_too(kind):
    words = "好的，那个先别做了"
    app = await speaking(words)
    await app.live.speech_end()
    await app.backend.says(ear("ack", "好的"), ear(kind, "那个先别做了"), DONE)
    assert requests(app) == [NEXT] and not alerts(app)
    await begins(app)
    assert app.session._arbiter.holder == "voice" and "下一个任务先暂停" in alerts(app)[-1]
    await app.session.close()


async def test_a_stop_keeps_what_is_queued_behind_the_next_one():
    app = await speaking("停")
    app.live._queued.append("最后打开日历")
    await app.live.speech_end()
    await app.backend.says(ear("pause", "停"), DONE)
    assert requests(app) == [NEXT] and app.live._queued == ["最后打开日历"]
    await app.session.close()


async def test_a_stop_for_a_task_that_ended_with_nothing_queued_holds_nothing_asked_for_later():
    agent = OneByOne()
    app = App(agent)
    await app.voice_on()
    await app.send("start", task="t1", text="打开计算器", mode="act")
    await until(lambda: len(agent.ends) == 1)
    await app.live.speech_start()
    await app.live.audio(b"\0" * 3200)
    agent.ends[0].set()
    await until(lambda: not app.session._running())
    await app.backend.says(LiveEvent("heard", text="停"))
    await app.live.speech_end()
    await app.backend.says(ear("pause", "停"), DONE)
    await app.speak(NEXT)
    await app.backend.says(ear("request", NEXT), DONE)
    await begins(app)
    assert requests(app) == [NEXT] and not app.session._arbiter.paused
    await app.session.close()


async def test_a_stop_heard_on_this_computer_needs_no_model():
    app = await speaking(spotter=FakeSpotter("停"))
    await app.live.speech_end()
    assert requests(app) == [NEXT] and not alerts(app)
    told = app.of("voice_intent")[-1].fields
    assert (told["intent"], told["done"]) == ("pause", True)
    assert ("speech_end",) not in app.backend.sent
    await begins(app)
    assert app.session._arbiter.holder == "voice" and "下一个任务先暂停" in alerts(app)[-1]
    await app.session.close()


async def test_a_cancel_said_as_a_task_ends_drops_the_next_one():
    app = await speaking("那个不要了")
    await app.live.speech_end()
    await app.backend.says(ear("cancel_queued", "那个不要了"), DONE)
    assert not requests(app) and app.of("voice_queue")[-1].fields["count"] == 0
    await app.session.close()


@pytest.mark.parametrize("calls", [[ear("unclear", "呃那个")]])
async def test_words_that_were_not_understood_hold_the_next_one(calls):
    app = await speaking("呃那个")
    await app.live.speech_end()
    await app.backend.says(*calls, DONE)
    await begins(app)
    assert app.session._arbiter.holder == "voice" and "没听清" in alerts(app)[-1]
    await app.session.close()


@pytest.mark.parametrize("heard, calls", [("嗯", [ear("ack", "嗯")]), ("", [LiveEvent("progress", text="no_speech")]),
                                          ("谢谢", []), ("谢谢", [ear("chat", "谢谢")])])
async def test_an_ack_or_a_noise_lets_the_next_one_start(heard, calls):
    app = await speaking(heard)
    await app.live.speech_end()
    await app.backend.says(*calls, DONE)
    assert requests(app) == [NEXT]
    await begins(app)
    assert not app.session._arbiter.paused and not alerts(app)
    await app.session.close()


async def test_a_click_taken_back_lets_the_next_one_start():
    app = await speaking(spotter=FakeSpotter(""))
    await app.live.speech_cancel()
    assert requests(app) == [NEXT]
    await begins(app)
    assert not app.session._arbiter.paused
    await app.session.close()


async def test_another_request_goes_behind_the_next_one():
    app = await speaking("再打开日历")
    await app.live.speech_end()
    await app.backend.says(ear("request", "再打开日历"), DONE)
    assert requests(app) == [NEXT] and "再打开日历" in app.live._queued[0]
    await app.session.close()


async def test_a_model_that_never_answers_holds_the_next_one():
    app = await speaking("停下来吧好吗")
    app.live._reply_timeout_s = 0.02
    await app.live.speech_end()
    await until(lambda: requests(app) == [NEXT])
    await begins(app)
    assert app.session._arbiter.holder == "voice"
    await app.session.close()


async def test_the_task_that_was_paused_as_it_ended_leaves_the_next_one_paused():
    async def pause(app):
        await app.speak("停")
        await app.backend.says(ear("pause", "停"), DONE)

    agent = OneByOne()
    app = App(agent)
    await app.voice_on()
    await app.send("start", task="t1", text="打开计算器", mode="act")
    await until(lambda: len(agent.ends) == 1)
    app.live._queued.append(NEXT)
    await pause(app)
    agent.ends[0].set()  # its last answer was on its way already
    await until(lambda: requests(app) == [NEXT])
    await begins(app)
    assert app.session._arbiter.holder == "voice" and "下一个任务先暂停" in alerts(app)[-1]
    await app.session.close()


@pytest.mark.parametrize("by, held", [("button", True), ("mouse", False)])
async def test_only_a_pause_the_user_asked_for_leaves_the_next_one_paused(by, held):
    agent = OneByOne()
    app = App(agent)
    await app.voice_on()
    await app.send("start", task="t1", text="打开计算器", mode="act")
    await until(lambda: len(agent.ends) == 1)
    app.live._queued.append(NEXT)
    if by == "button":
        await app.send("pause", task="t1")
    else:
        assert app.session._arbiter.signal(user_input("you moved the mouse"))
    agent.ends[0].set()
    await until(lambda: requests(app) == [NEXT])
    await begins(app)
    assert app.session._arbiter.paused is held
    await app.session.close()


@pytest.mark.parametrize("words", ["Stop the timer", "停"])
async def test_a_holding_word_in_a_request_holds_the_next_one_too(words):
    app = await speaking(spotter=FakeSpotter(words))
    await app.live.speech_end()
    assert requests(app) == [NEXT] and not alerts(app)
    await begins(app)
    assert app.session._arbiter.holder == "voice" and "下一个任务先暂停" in alerts(app)[-1]
    await app.session.close()


async def test_a_stop_said_once_the_held_task_runs_is_judged_by_itself():
    app = await speaking(spotter=FakeSpotter("停"))
    await app.live.speech_end()
    await begins(app)
    await app.send("resume", task="t2")
    await app.send("pause", task="t2")
    await app.live.speech_start()
    await app.live.audio(b"\0" * 3200)
    await app.live.speech_end()
    told = app.of("voice_intent")[-1].fields
    assert (told["intent"], told["done"]) == ("pause", False)  # the button's pause is not the voice's
    await app.session.close()


async def test_a_stop_holds_one_request_and_none_after_it():
    app = await speaking("停")
    await app.live.speech_end()
    await app.backend.says(ear("pause", "停"), DONE)
    await begins(app)
    await app.send("stop", task="t2")
    later = "再打开日历看看"
    await app.speak(later)
    await app.backend.says(ear("request", later), DONE)
    await app.send("start", task="t3", text=later, mode="act")
    assert requests(app) == [NEXT, later] and not app.session._arbiter.paused
    await app.session.close()


LATER = "再打开日历看看"


async def dropped_by_the_button(app):
    await app.send("voice_queue_cancel")


async def typed_task(app):
    await app.send("start", task="t9", text="打开设置", mode="act")
    await app.send("stop", task="t9")


@pytest.mark.parametrize("paused_before", [True, False])
@pytest.mark.parametrize("meanwhile", [dropped_by_the_button, typed_task])
async def test_once_the_queued_request_is_gone_a_stop_holds_nothing_asked_for_later(meanwhile, paused_before):
    async def pause(app):
        await app.send("pause", task="t1")

    app = await speaking("停", before_end=pause if paused_before else None)
    await meanwhile(app)
    await app.live.speech_end()
    await app.backend.says(ear("pause", "停"), DONE)
    await app.speak(LATER)
    await app.backend.says(ear("request", LATER), DONE)
    await app.send("start", task="t3", text=LATER, mode="act")
    assert requests(app) == [LATER] and not app.session._arbiter.paused
    await app.session.close()


async def test_a_request_said_across_the_end_is_not_held_once_the_queued_one_was_dropped():
    async def pause(app):
        await app.send("pause", task="t1")

    app = await speaking(LATER, before_end=pause)
    await app.send("voice_queue_cancel")
    await app.live.speech_end()
    await app.backend.says(ear("request", LATER), DONE)
    (words,) = requests(app)
    await app.send("start", task="t3", text=words, mode="act")
    assert LATER in words and not app.session._arbiter.paused
    await app.session.close()


async def test_a_paused_task_that_ended_with_nothing_queued_holds_nothing_asked_for_later():
    agent = OneByOne()
    app = App(agent)
    await app.voice_on()
    await app.send("start", task="t1", text="打开计算器", mode="act")
    await until(lambda: len(agent.ends) == 1)
    await app.speak("停")
    await app.backend.says(ear("pause", "停"), DONE)
    agent.ends[0].set()
    await until(lambda: not app.session._running())
    await app.speak(NEXT)
    await app.backend.says(ear("request", NEXT), DONE)
    await begins(app)
    assert requests(app) == [NEXT] and not app.session._arbiter.paused and not alerts(app)
    await app.session.close()


class Opening(FakeBackend):
    """A voice model whose connection opens when the test lets it."""

    ready: asyncio.Event

    async def open(self, instructions, tools, on_event):
        await self.ready.wait()
        await super().open(instructions, tools, on_event)


async def said_while_connecting():
    """The sentence ends while the connection opens, and the task ends before it is open."""
    agent, Opening.ready = OneByOne(), asyncio.Event()
    app = App(agent, backend=Opening, spotter=FakeSpotter("别再往下做了行吗"))
    await app.voice_on()
    await app.send("start", task="t1", text="打开计算器", mode="act")
    await until(lambda: len(agent.ends) == 1)
    app.live._queued.append(NEXT)
    app.live._input = asyncio.create_task(asyncio.sleep(60))  # the microphone's reader: a connection opens beside it
    await app.live.speech_start()
    await app.live.audio(b"\0" * 3200)
    await app.live.speech_end()
    agent.ends[0].set()
    await until(lambda: not app.session._running())
    assert not requests(app)
    return app


async def test_a_stop_that_waits_for_the_connection_still_holds_the_next_one():
    app = await said_while_connecting()
    Opening.ready.set()
    await until(lambda: app.live._pending)
    await app.backend.says(LiveEvent("heard", text="别再往下做了行吗"), ear("stop", "别再往下做了行吗"), DONE)
    await begins(app)
    assert app.session._arbiter.holder == "voice"
    await app.session.close()


async def test_a_sentence_for_the_ended_task_is_not_sent_once_the_user_says_more():
    app = await said_while_connecting()
    await app.live.speech_start()
    Opening.ready.set()
    await asyncio.sleep(0.02)
    assert ("speech_end",) not in app.backend.sent
    await app.session.close()


async def test_a_paused_task_that_failed_drops_the_queue_and_holds_nothing_asked_for_later():
    agent = OneByOne()
    app = App(agent)
    await app.voice_on()
    await app.send("start", task="t1", text="FAILS-NOW", mode="act")
    await until(lambda: len(agent.ends) == 1)
    app.live._queued.append("最后打开日历")
    await app.speak("停")
    await app.backend.says(ear("pause", "停"), DONE)
    agent.ends[0].set()
    await until(lambda: not app.session._running())
    await app.speak(NEXT)
    await app.backend.says(ear("request", NEXT), DONE)
    await begins(app)
    assert requests(app) == [NEXT] and not app.session._arbiter.paused
    await app.session.close()


async def test_a_task_typed_meanwhile_is_not_held():
    app = await speaking("停")
    await app.send("start", task="t9", text="打开设置", mode="act")
    await app.live.speech_end()
    await app.backend.says(ear("pause", "停"), DONE)
    assert app.session._running() and not requests(app)
    await app.session.close()
