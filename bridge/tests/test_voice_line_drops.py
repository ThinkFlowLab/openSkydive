"""What the user said to a running task while the connection to the voice model opens or drops: the task never goes on with
the old plan without a word. Microphone frames go in as the app sends them; no network, model or sound."""

import asyncio
import base64

import pytest

from openskydive_bridge.arbiter import user_input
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
        while not app.live._frames.empty():
            await asyncio.sleep(0)


async def say(app, voiced=40):
    await frames(app, *[QUIET] * 40, *[LOUD] * voiced, *[QUIET] * 50)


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


def told_at_once(app, words):
    return f"没听清，请再说一遍: “{words}”" in [e.fields["text"] for e in app.of("voice_alert")]


OTHER_REQUEST = "然后打开备忘录"
REPLIES = {HUM: ear("ack", HUM), OTHER_REQUEST: ear("request", OTHER_REQUEST)}


async def opening(app):
    await say(app)


async def dropped(app):
    Line.ready.set()
    await say(app)
    await until(lambda: app.live._pending)
    await app.backend.says(LiveEvent("closed", reason="ConnectionClosedError"))


LOSSES = pytest.mark.parametrize("lose", [opening, dropped])


async def then_said(app, heard, reply):
    await say(app)
    Line.ready.set()
    await answered(app, heard, reply)


@LOSSES
@pytest.mark.parametrize("then", REPLIES)
async def test_a_lost_change_holds_the_task_when_the_user_says_more(lose, then):
    app, _ = await talking_over_a_task(CHANGE, then)
    await lose(app)
    await then_said(app, then, REPLIES[then])
    assert told_at_once(app, CHANGE) and paused_and_told(app)
    await app.session.close()


@LOSSES
@pytest.mark.parametrize("again", [CHANGE, OTHER_CHANGE])
async def test_a_change_taken_after_a_lost_one_goes_on_and_the_lost_one_was_said(lose, again):
    app, agent = await talking_over_a_task(CHANGE, again)
    await lose(app)
    await then_said(app, again, ear("change", again))
    assert agent.steered[0].endswith(again) and told_at_once(app, CHANGE)
    assert not app.session._arbiter.paused and len(app.of("voice_alert")) == 1
    await app.session.close()


async def test_a_lost_request_said_again_waits_its_turn_and_the_task_goes_on():
    app, _ = await talking_over_a_task(OTHER_REQUEST, OTHER_REQUEST)
    await opening(app)
    await then_said(app, OTHER_REQUEST, REPLIES[OTHER_REQUEST])
    assert app.of("voice_queue")[-1].fields["count"] == 1 and not app.session._arbiter.paused
    await app.session.close()


async def pause_by_voice(app):
    app.session._voice_hands().pause()


async def pause_by_hands(app):
    app.session._arbiter.signal(user_input("you moved the mouse"), running=True)


@LOSSES
@pytest.mark.parametrize("pause", [pause_by_voice, pause_by_hands])
@pytest.mark.parametrize("lost, in_the_end", [("继续", True), (HUM, True), ("", True), ("改成七吧", True), (CHANGE, False)])
async def test_the_first_continue_after_a_loss_is_refused_and_said_and_only_a_lost_change_blocks_the_next(
        lose, pause, lost, in_the_end):
    app, _ = await talking_over_a_task(lost, "继续", "继续")
    await pause(app)
    if lose is opening and not lost:
        lose = dropped  # a sound with no words that never left this computer is a noise
    await lose(app)
    await then_said(app, "继续", ear("resume", "继续"))
    told = "没听清，任务已暂停" if in_the_end else "上一条指令未送达"  # a change was lost: what to do about it
    assert app.session._arbiter.paused and app.of("voice_alert")[-1].fields["text"].startswith(told)
    await then_said(app, "继续", ear("resume", "继续"))
    assert app.session._arbiter.paused is not in_the_end
    await app.session.close()


async def test_a_change_the_task_is_just_taking_as_the_line_dies_is_not_said_to_be_lost():
    app, agent = await talking_over_a_task(CHANGE, HUM)
    Line.ready.set()
    taking = asyncio.Event()
    steer = app.live._hands.steer

    async def takes_a_while(words):
        await taking.wait()
        return await steer(words)

    app.live._hands.steer = takes_a_while
    await say(app)
    await until(lambda: app.live._pending)
    call = asyncio.create_task(app.backend.says(LiveEvent("heard", text=CHANGE), ear("change", CHANGE)))
    await asyncio.sleep(0.01)
    await frames(app, *[QUIET] * 40, *[LOUD] * 10)
    await app.backend.says(LiveEvent("closed", reason="ConnectionClosedError"))
    taking.set()
    await call
    assert agent.steered and not app.of("voice_alert")
    await app.session.close()


async def test_a_lost_sentence_with_no_words_is_said_without_any():
    app, _ = await talking_over_a_task("", HUM)
    await dropped(app)
    await say(app)
    assert [e.fields["text"] for e in app.of("voice_alert")] == ["没听清，请再说一遍"]
    await app.session.close()


async def test_a_noise_while_connecting_is_no_lost_sentence():
    app, _ = await talking_over_a_task("", HUM)
    await opening(app)
    await then_said(app, HUM, REPLIES[HUM])
    assert not app.session._arbiter.paused and not app.of("voice_alert")
    await app.session.close()


async def test_the_app_s_own_echo_is_no_lost_sentence():
    app, _ = await talking_over_a_task("名字或位置", HUM)
    app.live._app_said[0] = "说说它的名字或位置。"
    app.live._overlap.until = app.live._clock() + 5
    await dropped(app)
    app.live._overlap.until = 0.0
    await then_said(app, HUM, REPLIES[HUM])
    assert not app.session._arbiter.paused and not app.of("voice_alert")
    await app.session.close()


async def test_a_lost_change_is_said_once_when_the_user_s_hands_pause_the_task_meanwhile():
    app, _ = await talking_over_a_task(CHANGE, HUM)
    await opening(app)
    await frames(app, *[QUIET] * 40, *[LOUD] * 40)
    app.session._arbiter.signal(user_input("you moved the mouse"), running=True)
    await frames(app, *[QUIET] * 50)
    Line.ready.set()
    await answered(app, HUM, REPLIES[HUM])
    assert app.session._arbiter.paused and told_at_once(app, CHANGE) and len(app.of("voice_alert")) == 1
    await app.session.close()


async def test_a_change_the_voice_asked_about_is_not_said_to_be_lost_when_the_line_drops():
    app, agent = await talking_over_a_task("点那个按钮", "红色那个")
    Line.ready.set()
    await say(app)
    await until(lambda: app.live._pending)
    await app.backend.says(LiveEvent("heard", text="点那个按钮"), ear("change", "点那个按钮", needs_which=True),
                           LiveEvent("closed", reason="ConnectionClosedError"))
    asked = len(app.of("voice_alert"))
    await then_said(app, "红色那个", ear("change", "红色那个"))
    assert agent.steered and len(app.of("voice_alert")) == asked
    await app.session.close()


async def test_a_change_still_on_its_way_to_the_model_is_not_lost():
    app, agent = await talking_over_a_task(CHANGE, HUM)
    Line.ready.set()
    slow = asyncio.Event()

    async def takes_a_while(self, _pcm):
        await slow.wait()

    await app.live._connect()
    app.backend.audio = takes_a_while.__get__(app.backend)
    await app.live.speech_start()
    await app.live.audio(LOUD)
    ending = asyncio.create_task(app.live.speech_end())
    await asyncio.sleep(0.01)
    app.live._turn.spoken = True  # as when it ended while the connection was still opening (``speech_end``)
    await app.live.speech_start()
    slow.set()
    await ending
    await app.live.audio(LOUD)
    await app.live.speech_end()
    await app.backend.says(LiveEvent("heard", text=CHANGE), ear("change", CHANGE), LiveEvent("turn_done"))
    await app.backend.says(LiveEvent("heard", text=HUM), ear("ack", HUM), LiveEvent("turn_done"))
    assert agent.steered and not app.session._arbiter.paused and not app.of("voice_alert")
    await app.session.close()


async def test_a_click_taken_back_while_the_dropped_connection_closes_still_holds_the_task():
    app, _ = await talking_over_a_task(CHANGE, "")
    Line.ready.set()
    await say(app)
    await until(lambda: app.live._pending)
    await app.live.speech_start()
    closed = asyncio.Event()
    app.backend.close = closed.wait
    dropping = asyncio.create_task(app.backend.says(LiveEvent("closed", reason="ConnectionClosedError")))
    await asyncio.sleep(0.01)
    await app.live.speech_cancel()
    assert paused_and_told(app)
    closed.set()
    await dropping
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
    await frames(app, *[QUIET] * 40, *[LOUD] * 10)
    await app.send("set_live_voice", on=False)
    assert not app.session._arbiter.paused and not app.of("voice_alert")
    await app.session.close()
