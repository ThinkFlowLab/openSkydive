"""Asking to close an app, a window or a timer is a request, also where the voice model calls it a stop."""
import asyncio

import pytest

from openskydive_bridge.stop_meaning import END, OTHER, UNSURE

from .test_live_voice import SLOW, App, LiveEvent, Steerable, ear
from .test_voice_queue_order import until

DONE = LiveEvent("turn_done")
CLOSE = ["把计算器关掉", "关掉计算器", "把音乐停了", "Close the calculator.", "Quit Notepad."]
SETTLED = 0.05


class Judge:
    """The model that is asked what a sentence stops."""

    def __init__(self, verdict, wait=False):
        self.verdict, self.asked, self.go = verdict, [], asyncio.Event()
        if not wait:
            self.go.set()

    async def __call__(self, words):
        self.asked.append(words)
        await self.go.wait()
        if isinstance(self.verdict, Exception):
            raise self.verdict
        return self.verdict


async def app_with(judge, running=True):
    app = App(Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW), what_stops=judge)
    await app.voice_on()
    if running:
        await app.start()
    return app


async def says(app, words, *calls):
    await app.speak(words)
    await app.backend.says(*(calls or (ear("stop", words),)), DONE)
    await asyncio.sleep(SETTLED)


async def paused_first(app):
    await says(app, "停")
    assert holder(app) == "voice" and app.session._running()


def holder(app):
    return app.session._arbiter.holder


def requests(app):
    return [e.fields["text"] for e in app.of("voice_request")]


def alerts(app):
    return [e.fields["text"] for e in app.of("voice_alert")]


# --- nothing runs ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said", CLOSE)
async def test_with_nothing_to_stop_it_is_a_request_and_no_model_is_asked(said):
    judge = Judge(UNSURE)
    app = await app_with(judge, running=False)
    await says(app, said)
    assert requests(app) == [said] and not alerts(app) and not judge.asked
    await app.session.close()


@pytest.mark.parametrize("verdict, asked", [(OTHER, ["Stop the timer."]), (UNSURE, []), (END, [])])
async def test_a_short_sentence_with_a_holding_word_is_a_request_only_if_the_model_says_so(verdict, asked):
    app = await app_with(Judge(verdict), running=False)
    await says(app, "Stop the timer.")
    assert requests(app) == asked and len(alerts(app)) == (0 if asked else 1)
    await app.session.close()


@pytest.mark.parametrize("said", ["停", "Stop.", "取消", "停一下"])
async def test_a_stop_with_nothing_to_stop_starts_nothing(said):
    app = await app_with(Judge(END), running=False)
    await says(app, said)
    assert not requests(app) and "没有任务" in alerts(app)[0] or "No task" in alerts(app)[0]
    await app.session.close()


async def test_a_stop_while_a_request_is_on_its_way_stops_it():
    app = await app_with(Judge(OTHER), running=False)
    await says(app, "打开记事本", ear("request", "打开记事本"))
    await says(app, "把它关掉")
    assert requests(app) == ["打开记事本"]
    await app.start()
    await app.session.close()


# --- a task runs ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said", [*CLOSE, "停", "Stop.", "别做了", "把计算器关了，然后别做了"])
async def test_a_running_task_is_held_at_once_by_any_stop_and_nothing_lets_it_go_on(said):
    judge = Judge(OTHER)
    app = await app_with(judge)
    await app.speak(said)
    await app.backend.says(ear("stop", said))
    assert holder(app) == "voice"  # before the sentence is over
    await app.backend.says(DONE)
    await asyncio.sleep(SETTLED)
    assert holder(app) == "voice" and app.session._running() and not judge.asked and not app.live._queued
    await app.session.close()


# --- the task is paused already --------------------------------------------------------------------------------
@pytest.mark.parametrize("said", CLOSE)
async def test_a_paused_task_is_not_ended_and_the_request_is_queued(said):
    app = await app_with(Judge(OTHER))
    await paused_first(app)
    await says(app, said)
    assert app.session._running() and holder(app) == "voice" and app.live._queued == [said]
    await app.session.close()


@pytest.mark.parametrize("verdict", [UNSURE, TimeoutError()])
async def test_a_paused_task_stays_paused_when_the_model_is_not_sure_and_the_bar_says_how_to_end_it(verdict):
    app = await app_with(Judge(verdict))
    await paused_first(app)
    await says(app, "把计算器关掉")
    assert app.session._running() and holder(app) == "voice" and not app.live._queued
    assert "说“停”" in alerts(app)[-1]
    await says(app, "停")
    assert not app.session._running()
    await app.session.close()


@pytest.mark.parametrize("said", ["停", "Stop.", "取消", "退出吧", "别做了", "把计算器关了，然后别做了"])
async def test_a_paused_task_still_ends_on_a_stop(said):
    judge = Judge(END)
    app = await app_with(judge)
    await paused_first(app)
    await says(app, said)
    await until(lambda: not app.session._running())
    assert judge.asked == ([] if said in ("停", "Stop.", "取消") else [said])
    await app.session.close()


async def test_a_sentence_begun_meanwhile_keeps_a_paused_task_from_ending():
    judge = Judge(END, wait=True)
    app = await app_with(judge)
    await paused_first(app)
    await says(app, "退出吧")
    await app.live.speech_start()
    judge.go.set()
    await asyncio.sleep(SETTLED)
    assert app.session._running() and app.session._arbiter.paused
    await app.session.close()


@pytest.mark.parametrize("verdict", [END, OTHER])
@pytest.mark.parametrize("change", ["resume", "voice_off", "stop"])
async def test_an_answer_that_comes_after_a_change_does_nothing(verdict, change):
    judge = Judge(verdict, wait=True)
    app = await app_with(judge)
    await paused_first(app)
    await says(app, "退出吧")
    assert judge.asked == ["退出吧"]
    if change == "resume":
        await app.send("resume", task="t1")
        assert not app.session._arbiter.paused
    elif change == "stop":
        await app.send("stop", task="t1")
    else:
        await app.send("set_live_voice", on=False)
    judge.go.set()
    await asyncio.sleep(SETTLED)
    assert app.session._running() == (change != "stop")
    assert app.session._arbiter.paused == (change != "resume")  # a stopped one takes no step either
    assert not app.live._queued and not requests(app)
    await app.session.close()


async def test_a_task_paused_by_the_button_is_not_ended_and_stays_paused():
    app = await app_with(Judge(OTHER))
    await app.send("pause", task="t1")
    await says(app, "把计算器关掉")
    assert app.session._running() and holder(app) == "pause_button" and app.live._queued == ["把计算器关掉"]
    await app.session.close()
