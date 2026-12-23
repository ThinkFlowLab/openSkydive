"""Requests said while a task runs start one after another, in the order said, each when the task before it ended by itself."""
import asyncio

from openskydive_bridge.live_voice import NOT_STARTED

from .test_live_voice import App, LiveEvent, ear

FIRST, SECOND = "然后打开备忘录", "最后打开日历"


class OneByOne:
    """An agent whose tasks each end when the test says so."""

    def __init__(self):
        self.asked = []
        self.ends = []

    async def run(self, query, conversation_id, heard, authorize):
        self.asked.append(query)
        self.ends.append(asyncio.Event())
        await self.ends[-1].wait()
        if "FAILS-NOW" in query:
            raise RuntimeError("the model failed")
        return "Done"


def queued(app):
    return app.of("voice_queue")[-1].fields


def dropped(app):
    return [e.fields["text"] for e in app.of("voice_intent") if e.fields["note"] == NOT_STARTED]


async def until(ready):
    async with asyncio.timeout(2):
        while not ready():
            await asyncio.sleep(0.005)


async def two_waiting(first_task="打开计算器"):
    agent = OneByOne()
    app = App(agent)
    await app.voice_on()
    await app.send("start", task="t1", text=first_task, mode="act")
    await until(lambda: len(agent.ends) == 1)
    for words in (FIRST, SECOND):
        await app.speak(words)
        await app.backend.says(ear("request", words), LiveEvent("turn_done"))
    assert queued(app) == {"text": FIRST, "count": 2}
    return app, agent


async def the_app_starts(app, agent, n):
    """The overlay submits the n-th voice request as a typed task."""
    await until(lambda: len(app.of("voice_request")) == n)
    await app.send("start", task=f"v{n}", text=app.of("voice_request")[-1].fields["text"], mode="act")
    await until(lambda: len(agent.ends) == n + 1)


async def test_two_queued_requests_run_one_after_another():
    app, agent = await two_waiting()
    agent.ends[0].set()
    await the_app_starts(app, agent, 1)
    assert queued(app) == {"text": SECOND, "count": 1} and not dropped(app)
    agent.ends[1].set()
    await the_app_starts(app, agent, 2)
    assert [FIRST in agent.asked[1], SECOND in agent.asked[2]] == [True, True]
    assert queued(app)["count"] == 0
    await app.session.close()


async def test_a_stop_of_the_first_queued_task_drops_the_second():
    app, agent = await two_waiting()
    agent.ends[0].set()
    await the_app_starts(app, agent, 1)
    await app.send("stop", task="v1")
    assert queued(app)["count"] == 0 and dropped(app) == [SECOND]
    await app.session.close()


async def test_a_task_typed_over_the_first_queued_task_drops_the_second():
    app, agent = await two_waiting()
    agent.ends[0].set()
    await the_app_starts(app, agent, 1)
    await app.send("start", task="t9", text="打开设置", mode="act")
    assert queued(app)["count"] == 0 and dropped(app) == [SECOND]
    await app.session.close()


async def test_a_failed_task_drops_both_once():
    app, agent = await two_waiting("FAILS-NOW")
    agent.ends[0].set()
    await until(lambda: queued(app)["count"] == 0)
    await app.send("start", task="t9", text="打开设置", mode="act")
    assert dropped(app) == [FIRST, SECOND] and not app.of("voice_request")
    await app.session.close()


async def test_stop_pressed_before_the_first_queued_task_begins_drops_the_second():
    app, agent = await two_waiting()
    agent.ends[0].set()
    await until(lambda: len(app.of("voice_request")) == 1)
    await app.send("stop", task="t1")
    assert queued(app)["count"] == 0 and dropped(app) == [SECOND]
    await app.session.close()


async def test_a_queue_behind_a_task_that_ends_as_it_begins_is_dropped():
    app, agent = await two_waiting()
    agent.ends[0].set()
    await until(lambda: len(app.of("voice_request")) == 1)
    app.live._hold_start = (FIRST, app.live._clock(), "stop")  # given up before it began
    await app.send("start", task="v1", text=FIRST, mode="act")
    assert not app.session._running() and queued(app)["count"] == 0 and dropped(app) == [SECOND]
    await app.session.close()
