"""RFC v2 step 5 (2026-12-21): a sentence begun within JOIN_GAP_S of the end of one whose request is still in flight
(waiting for it, on its way to start, or just begun) is the rest of that request: the whole of it goes as one, in the
user's words, whatever the ear made of the second half alone. Repro of the v8.2 run (runs/20261221-171423-...): turn 4
(66.99-69.89 s) was spoken over by turn 5 (70.58-73.41 s, a digit sum), which was judged alone and lost; turn 4 then
started alone."""
import asyncio

import pytest

from openskydive_bridge import live_voice
from openskydive_bridge.live_port import LiveEvent

from .test_live_voice import SLOW, App, Steerable, _Clock, call

FIRST, REST = "打开计算器帮我算一下", "三加五加七等于多少"


def ear(kind, evidence, complete=True):
    return LiveEvent("call", call_id="c1", name="intent",
                     args={"kind": kind, "evidence": evidence, "complete": complete})


def cut(evidence=FIRST):
    return ear("request", evidence, complete=False)  # the ear heard the request cut off mid-sentence


async def start(app, clock, at):
    clock.now = at
    await app.live.speech_start()
    await app.live.audio(b"\0" * 3200)


async def end(app, clock, at, heard):
    await app.backend.says(LiveEvent("heard", text=heard))
    clock.now = at
    await app.live.speech_end()


async def v82(app, clock, second_reply, gap_to=70.58, first=None, rest=REST):
    await start(app, clock, 66.99)
    await end(app, clock, 69.89, FIRST)
    await start(app, clock, gap_to)  # turn 5 begins before turn 4's reply
    await app.backend.says(first or cut(), LiveEvent("turn_done"))  # turn 4's reply: it waits for turn 5
    await end(app, clock, gap_to + 2.83, rest)
    await app.backend.says(*second_reply, LiveEvent("turn_done"))


@pytest.mark.parametrize("second", [
    [], [ear("unclear", REST)], [ear("chat", REST)], [ear("request", REST)], [ear("change", REST)],
    [call("start_task", text="算 3+5+7")]])
async def test_v82_turns_4_and_5_start_one_task_with_the_whole_request(second):
    app = App()
    clock = app.live._clock = _Clock()
    await app.voice_on()
    await v82(app, clock, second)
    assert [e.fields["text"] for e in app.of("voice_request")] == [FIRST + REST]
    assert not app.live._queued and not app.live._deferred
    await app.session.close()


async def test_a_whole_request_right_after_a_whole_request_is_its_own():
    app = App()
    clock = app.live._clock = _Clock()
    await app.voice_on()
    await v82(app, clock, [ear("request", REST)], first=ear("request", FIRST))
    texts = [e.fields["text"] for e in app.of("voice_request")]
    assert texts[0] == FIRST and FIRST + REST not in texts
    await app.session.close()


async def test_a_sentence_begun_after_the_gap_is_still_the_rest_of_a_request_cut_off():
    app = App()
    clock = app.live._clock = _Clock()
    await app.voice_on()
    await v82(app, clock, [ear("request", REST)], gap_to=69.89 + live_voice.JOIN_GAP_S + 0.2)
    assert [e.fields["text"] for e in app.of("voice_request") if e.fields["submit"]] == [FIRST + REST]
    await app.session.close()


async def test_an_ack_right_after_a_request_cut_off_joins_and_starts_nothing():
    app = App()
    clock = app.live._clock = _Clock()
    await app.voice_on()
    await v82(app, clock, [ear("ack", REST)])
    await asyncio.sleep(live_voice.HALF_TICK_S * 3)
    assert [(e.fields["text"], e.fields["submit"]) for e in app.of("voice_request")] == [(FIRST, False)]
    await app.session.close()


async def test_the_rest_said_right_after_a_request_began_goes_to_that_task_whole():
    agent = Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW)
    app = App(agent)
    clock = app.live._clock = _Clock()
    await app.voice_on()
    await start(app, clock, 10.0)
    await end(app, clock, 12.0, FIRST)
    await app.backend.says(cut(), LiveEvent("turn_done"))
    await app.send("start", task="t1", text=FIRST, mode="act")  # the app begins it
    await start(app, clock, 12.7)
    await end(app, clock, 14.0, REST)
    await app.backend.says(ear("unclear", REST), LiveEvent("turn_done"))
    assert [e.fields["text"] for e in app.of("voice_steer")] == [FIRST + REST]
    assert not app.live._queued and app.session._arbiter.holder != "voice"
    await app.session.close()


class FirstEndsWhenTold(Steerable):
    """Its first task ends as the last model call comes back, held or not; the next ones go on."""

    def __init__(self):
        super().__init__([("Reading", "app.read()")] * 30, step_delay=SLOW)
        self.finish = asyncio.Event()
        self.runs = 0

    async def run(self, query, conversation_id, heard, authorize):
        self.runs += 1
        if self.runs > 1:
            return await super().run(query, conversation_id, heard, authorize)
        await self.finish.wait()
        return "Exported."


async def cut_as_the_task_ends(app, agent, clock):
    """A request cut off that is said while a task runs, and decided once that task has ended: it is on its way at once.
    The words it starts with."""
    await app.send("start", task="t0", text="Export this report", mode="act")
    await start(app, clock, 10.0)
    await end(app, clock, 12.0, FIRST)
    agent.finish.set()
    for _ in range(100):
        if not app.session._running():
            break
        await asyncio.sleep(0.02)
    await app.backend.says(cut(), LiveEvent("turn_done"))
    started = [e.fields["text"] for e in app.of("voice_request") if e.fields["submit"]]
    assert len(started) == 1 and started[0].endswith(FIRST)
    return started[0]


async def test_the_rest_said_while_a_request_is_on_its_way_goes_to_it_when_it_begins():
    agent = FirstEndsWhenTold()
    app = App(agent)
    clock = app.live._clock = _Clock()
    await app.voice_on()
    sent = await cut_as_the_task_ends(app, agent, clock)
    await start(app, clock, 12.7)
    await end(app, clock, 14.0, REST)
    await app.backend.says(ear("request", REST), LiveEvent("turn_done"))
    assert not app.live._queued
    await app.send("start", task="t1", text=sent, mode="act")
    for _ in range(100):
        if app.of("voice_steer"):
            break
        await __import__("asyncio").sleep(0.01)
    assert [e.fields["text"] for e in app.of("voice_steer")] == [FIRST + REST]
    await app.session.close()


# --- review of steps 2-6 -----------------------------------------------------------------------------------------
class Refuses(Steerable):
    def steer(self, text):
        return False  # the task did not take it


async def test_a_rest_the_running_task_did_not_take_leaves_it_paused():
    app = App(Refuses([("Reading", "app.read()")] * 30, step_delay=SLOW))
    clock = app.live._clock = _Clock()
    await app.voice_on()
    await start(app, clock, 10.0)
    await end(app, clock, 12.0, FIRST)
    await app.backend.says(cut(), LiveEvent("turn_done"))
    await app.send("start", task="t1", text=FIRST, mode="act")
    await start(app, clock, 12.7)
    await end(app, clock, 14.0, REST)
    await app.backend.says(ear("change", REST), LiveEvent("turn_done"))
    assert app.session._arbiter.holder == "voice"  # never on with half the request (P0)
    await app.session.close()


async def test_a_rest_waiting_for_a_start_that_never_comes_is_forgotten():
    agent = FirstEndsWhenTold()
    app = App(agent)
    clock = app.live._clock = _Clock()
    await app.voice_on()
    sent = await cut_as_the_task_ends(app, agent, clock)
    await start(app, clock, 12.7)
    await end(app, clock, 14.0, REST)
    await app.backend.says(ear("request", REST), LiveEvent("turn_done"))
    assert app.live._rest_on_start is not None
    clock.now += 60  # it never began; much later the user starts the same words themselves
    await app.send("start", task="t1", text=sent, mode="act")
    await asyncio.sleep(0.05)
    assert not [e for e in app.of("voice_intent") if e.fields["intent"] == "steer"]
    await app.session.close()


@pytest.mark.parametrize("local, joins", [("五百", False), ("五千", True)])
async def test_an_amount_that_two_hearings_differ_in_does_not_join_the_task_by_itself(local, joins):
    app = App(Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW))
    clock = app.live._clock = _Clock()
    await app.voice_on()
    await start(app, clock, 10.0)
    await end(app, clock, 12.0, "给小王转")
    await app.backend.says(cut("给小王转"), LiveEvent("turn_done"))
    await app.send("start", task="t1", text="给小王转", mode="act")
    await start(app, clock, 12.7)
    app.live._turn.local_words = local
    await end(app, clock, 14.0, "5000")
    await app.backend.says(ear("change", "5000"), LiveEvent("turn_done"))
    assert bool(app.of("voice_steer")) is joins
    assert ("我听到的是" in str(app.of("voice_alert"))) is not joins and (joins or app.session._arbiter.paused)
    await app.session.close()


async def test_a_hold_word_after_a_cut_off_request_is_not_joined_to_it():
    app = App()
    clock = app.live._clock = _Clock()
    await app.voice_on()
    await v82(app, clock, [ear("unclear", "等一下")], rest="等一下")
    assert not any("等一下" in e.fields["text"] for e in app.of("voice_request"))
    await app.session.close()


ECHO = "好的正在打开"


@pytest.mark.parametrize("second", [[], [ear("unclear", ECHO)], [ear("request", ECHO)], [ear("change", ECHO)]])
async def test_speech_begun_over_the_apps_own_audio_joins_no_request(second):
    # Delta review S-A (2026-12-22): the app's own echo within 1.5 s of a request cut off was joined to it
    # ("打开计算器帮我算一下好的正在打开"), for a request, unclear and no call. The user's rule: it only cuts the audio.
    app = App()
    clock = app.live._clock = _Clock()
    await app.voice_on()
    await start(app, clock, 66.99)
    await end(app, clock, 69.89, FIRST)
    await app.backend.says(LiveEvent("said", text="好的，正在打开计算器。"),
                           LiveEvent("audio", data=b"\x00\x10" * 12000))  # the ear's reply, coming back as ECHO
    app.live._overlap.until = 70.4  # the ear's voice played until just before the next sentence began
    await start(app, clock, 70.58)
    await app.backend.says(cut(), LiveEvent("turn_done"))
    await end(app, clock, 71.2, ECHO)
    await app.backend.says(*second, LiveEvent("turn_done"))
    assert all(ECHO not in e.fields["text"] for e in app.of("voice_request")), [e.fields for e in app.of("voice_request")]
    await app.session.close()
