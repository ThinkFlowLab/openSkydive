"""What the user said to a running task while the connection to the voice model opens or drops: the task never goes on with
the old plan without a word. Microphone frames go in as the app sends them; no network, model or sound."""

import asyncio
import base64

import pytest

from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import _Turn

from .test_live_voice import SLOW, App, FakeBackend, Steerable, ear

LOUD, QUIET = b"\x00\x20" * 320, bytes(640)  # 20 ms at 16 kHz
CHANGE, OTHER_CHANGE, HUM = "改成八乘七", "改成发给李四", "嗯"


class HeardHere:
    """This computer's recognizer: the next sentence of a script each time the user begins to speak."""

    def __init__(self, *sentences):
        self.left, self.now = list(sentences), ""

    def begin(self):
        self.now = self.left.pop(0)

    def accept(self, _pcm):
        return self.now

    def finish(self):
        return self.now


class Line(FakeBackend):
    """A voice model whose connection opens when the test lets it."""

    ready: asyncio.Event

    async def open(self, instructions, tools, on_event):
        await self.ready.wait()
        await super().open(instructions, tools, on_event)


async def frames(app, *pcm):
    for piece in pcm:
        await app.send("voice_pcm", pcm=base64.b64encode(piece).decode("ascii"))
        await asyncio.sleep(0.001)


async def say(app, voiced=40):
    await frames(app, *[QUIET] * 8, *[LOUD] * voiced, *[QUIET] * 50)


async def until(true, wait_s=3.0):
    async with asyncio.timeout(wait_s):
        while not true():
            await asyncio.sleep(0.005)


async def talking_over_a_task(*sentences, reply_timeout_s=8.0):
    agent = Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW)
    Line.ready = asyncio.Event()
    app = App(agent, backend=Line, spotter=HeardHere(*sentences), reply_timeout_s=reply_timeout_s)
    await app.voice_on()
    await app.start()
    return app, agent


async def answered(app, heard, *calls):
    await until(lambda: app.live._pending)
    await app.backend.says(LiveEvent("heard", text=heard), *calls, LiveEvent("turn_done"))
    await asyncio.sleep(0.02)


def paused_and_told(app):
    alerts = [e.fields["text"] for e in app.of("voice_alert")]
    return app.session._arbiter.holder == "voice" and any(a.startswith("没听清，任务已暂停") for a in alerts)


REPLIES = {HUM: ear("ack", HUM), OTHER_CHANGE: ear("change", OTHER_CHANGE)}


@pytest.mark.parametrize("then", REPLIES)
async def test_a_change_said_while_connecting_is_not_lost_when_the_user_says_more(then):
    app, agent = await talking_over_a_task(CHANGE, then)
    await say(app)
    await say(app)
    Line.ready.set()
    await answered(app, then, REPLIES[then])
    assert paused_and_told(app)
    assert not any(CHANGE in text for text in agent.steered)
    await app.session.close()


@pytest.mark.parametrize("then", REPLIES)
async def test_a_change_whose_connection_dropped_is_not_lost_when_the_user_says_more(then):
    app, _ = await talking_over_a_task(CHANGE, then)
    Line.ready.set()
    await say(app)
    await until(lambda: app.live._pending)
    await app.backend.says(LiveEvent("closed", reason="ConnectionClosedError"))
    await say(app)
    await answered(app, then, REPLIES[then])
    assert paused_and_told(app)
    await app.session.close()


async def test_a_change_is_not_lost_when_the_connection_drops_under_a_click():
    app, _ = await talking_over_a_task(CHANGE, "")
    Line.ready.set()
    await say(app)
    await until(lambda: app.live._pending)
    await app.live.speech_start()
    await app.backend.says(LiveEvent("closed", reason="ConnectionClosedError"))
    await app.live.speech_cancel()  # the detector takes it back
    assert paused_and_told(app)
    await app.session.close()


async def test_continue_does_not_go_on_past_the_change_that_was_lost():
    app, _ = await talking_over_a_task(CHANGE, HUM, "继续", CHANGE, "继续")
    await say(app)
    await say(app)
    Line.ready.set()
    await answered(app, HUM, REPLIES[HUM])
    await say(app)
    await answered(app, "继续", ear("resume", "继续"))
    assert app.session._arbiter.paused
    await say(app)
    await answered(app, CHANGE, ear("change", CHANGE))
    await say(app)
    await answered(app, "继续", ear("resume", "继续"))
    assert not app.session._arbiter.paused
    await app.session.close()


async def test_a_click_while_connecting_does_not_lose_the_change_before_it():
    app, _ = await talking_over_a_task(CHANGE, "")
    await say(app)
    await app.live.speech_start()
    await app.live.speech_cancel()  # the detector takes it back
    Line.ready.set()
    await asyncio.sleep(0.05)
    assert paused_and_told(app)
    await app.session.close()


async def test_one_change_said_while_connecting_still_reaches_the_task():
    app, agent = await talking_over_a_task(CHANGE)
    await say(app)
    Line.ready.set()
    await answered(app, CHANGE, ear("change", CHANGE))
    assert agent.steered and not app.session._arbiter.paused and not app.of("voice_alert")
    await app.session.close()


async def test_a_change_lost_in_a_task_that_ended_holds_nothing_in_the_next_one():
    app, _ = await talking_over_a_task(CHANGE, HUM)
    await say(app)
    await app.send("stop", task="t1")
    await asyncio.sleep(0.02)
    await app.start()
    await say(app)
    Line.ready.set()
    await answered(app, HUM, REPLIES[HUM])
    assert not app.session._arbiter.paused and not app.of("voice_alert")
    await app.session.close()


@pytest.mark.parametrize("words, seconds, noise", [("", 0.9, True), ("", 1.0, False), (CHANGE, 0.9, False)])
async def test_a_sentence_that_stayed_here_is_a_noise_only_when_short_and_wordless(words, seconds, noise):
    app, _ = await talking_over_a_task()
    kept = _Turn(1, local=True, local_words=words, began=10.0, ended=10.0 + seconds)
    assert app.live._handled(kept) is noise
    await app.session.close()


async def test_turning_voice_off_after_a_change_spoken_over_holds_nothing():
    app, _ = await talking_over_a_task(CHANGE, HUM)
    Line.ready.set()
    await say(app)
    await until(lambda: app.live._pending)
    await frames(app, *[QUIET] * 8, *[LOUD] * 10)
    await app.send("set_live_voice", on=False)
    assert not app.session._arbiter.paused and not app.of("voice_alert")
    await app.session.close()
