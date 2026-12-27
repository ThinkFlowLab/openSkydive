"""Asking to close an app, a window or a timer is a request, also where the voice model calls it a stop."""
import asyncio

import pytest


from .test_live_voice import SLOW, App, LiveEvent, Steerable, ear
from .test_voice_queue_order import until
from .test_voice_quiet_and_late import microphone_sentence

DONE = LiveEvent("turn_done")
CLOSE = ["把计算器关掉", "关掉计算器", "把音乐停了", "Close the calculator.", "Quit Notepad."]
SETTLED = 0.05


async def app_with(running=True):
    app = App(Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW))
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
async def test_with_nothing_to_stop_it_is_a_request(said):
    app = await app_with(running=False)
    await says(app, said)
    assert requests(app) == [said] and not alerts(app)
    await app.session.close()


@pytest.mark.parametrize("said", ["停", "Stop.", "取消", "停一下"])
async def test_a_stop_with_nothing_to_stop_starts_nothing(said):
    app = await app_with(running=False)
    await says(app, said)
    assert not requests(app) and "没有任务" in alerts(app)[0] or "No task" in alerts(app)[0]
    await app.session.close()


async def test_a_stop_while_a_request_is_on_its_way_stops_it():
    app = await app_with(running=False)
    await says(app, "打开记事本", ear("request", "打开记事本"))
    await says(app, "把它关掉")
    assert requests(app) == ["打开记事本"]
    await app.start()
    await app.session.close()


DOUBTFUL = ["faint", "misquoted", "cut_off", "short"]


async def says_in_doubt(app, words, doubt):
    """A stop that would start nothing if the voice model had called it a request."""
    if doubt == "faint":
        await microphone_sentence(app, words)
    else:
        await app.speak(words)
    app.live._turn.short_over_reply = doubt == "short"  # too short, over the app's voice
    call = {"faint": ear("stop", words), "short": ear("stop", words),
            "misquoted": ear("stop", "打开浏览器"), "cut_off": ear("stop", words, complete=False)}
    await app.backend.says(call[doubt], DONE)
    await asyncio.sleep(SETTLED)


@pytest.mark.parametrize("doubt", DOUBTFUL)
@pytest.mark.parametrize("said", ["停止音乐", "把计算器关掉"])
async def test_with_nothing_to_stop_words_that_could_start_no_task_start_none(said, doubt):
    app = await app_with(running=False)
    await says_in_doubt(app, said, doubt)
    assert not requests(app) and not app.live._queued and alerts(app)
    await app.session.close()


# --- a task runs ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said", [*CLOSE, "停", "Stop.", "别做了", "把计算器关了，然后别做了"])
async def test_a_running_task_is_held_at_once_by_any_stop_and_nothing_lets_it_go_on(said):
    app = await app_with()
    await app.speak(said)
    await app.backend.says(ear("stop", said))
    assert holder(app) == "voice"  # before the sentence is over
    await app.backend.says(DONE)
    await asyncio.sleep(SETTLED)
    assert holder(app) == "voice" and app.session._running() and not app.live._queued
    await app.session.close()


# --- the task is paused already --------------------------------------------------------------------------------
@pytest.mark.parametrize("doubt", DOUBTFUL)
@pytest.mark.parametrize("said", ["关掉计算器", "把计算器关掉"])
async def test_while_a_task_is_paused_words_that_could_start_no_task_queue_none(said, doubt):
    app = await app_with()
    await paused_first(app)
    told = len(alerts(app))
    await says_in_doubt(app, said, doubt)
    assert app.session._running() and holder(app) == "voice" and not app.live._queued
    assert len(alerts(app)) > told  # it says what holds
    await app.session.close()


async def test_a_faint_stop_still_ends_a_paused_task():
    app = await app_with()
    await paused_first(app)
    await says_in_doubt(app, "别做了", "faint")
    await until(lambda: not app.session._running())
    await app.session.close()


@pytest.mark.parametrize("said", ["停", "Stop.", "取消", "退出吧", "别做了", "把计算器关了，然后别做了",
                                  "Quit what you're doing.", "关掉任务"])
async def test_a_paused_task_still_ends_on_a_stop(said):
    app = await app_with()
    await paused_first(app)
    await says(app, said)
    await until(lambda: not app.session._running())
    await app.session.close()


async def test_a_task_paused_by_the_button_is_not_ended_and_stays_paused():
    app = await app_with()
    await app.send("pause", task="t1")
    await says(app, "把计算器关掉")
    assert app.session._running() and holder(app) == "pause_button" and not app.live._queued
    assert "说“停”" in alerts(app)[-1]
    await app.session.close()
