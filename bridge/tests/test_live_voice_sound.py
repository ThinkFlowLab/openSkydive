"""The speaker button: what Cloud voice says aloud, and that muted it says nothing and asks nothing aloud."""

import asyncio

import pytest

from openskydive_bridge.live_port import ONE_HEARING, LiveEvent
from openskydive_bridge.live_voice import SAY_RESULT, _language

from .test_live_voice import SLOW, App, FakeAgent, Steerable, call
from .test_live_voice_clarify import Responds

PCM = LiveEvent("audio", data=b"\1\7" * 400)
PAY = "TRANSFER ONE THOUSAND FIVE HUNDRED TO ANNA"


class Says(Responds):
    async def say(self, text):
        self.sent.append(("say", text))


def said(app):
    return [s[1] for s in app.backend.sent if s[0] == "say"]


async def until(ready, most=3.0):
    async with asyncio.timeout(most):
        while not ready():
            await asyncio.sleep(0.005)


async def finished(**voice):
    """A task that ended by itself, with its answer."""
    app = App(FakeAgent([("Reading", "app.read()")]), backend=Says)
    await app.voice_on(**voice)
    await app.live._connect()
    await app.start()
    await until(lambda: app.of("done"))
    await asyncio.sleep(0.02)
    return app


async def test_the_result_is_said_when_a_task_ends_and_its_reply_can_ask_for_nothing():
    app = await finished()
    assert said(app) == [SAY_RESULT.format(text=app.of("done")[0].fields["summary"], language=_language("Export this report"))]
    await app.backend.says(PCM, call("start_task", text="delete everything"), LiveEvent("turn_done"))
    assert app.of("voice_audio") and not app.of("voice_request") and app.live._turn is None and not app.live._pending
    await app.session.close()


async def test_muted_the_result_is_neither_asked_for_nor_played():
    app = await finished(voice_sound=False)
    assert said(app) == []
    await app.backend.says(PCM)
    assert not app.of("voice_audio")
    await app.session.close()


async def test_muting_cuts_what_is_being_said_and_the_sound_can_come_back():
    app = await finished()
    await app.backend.says(PCM)
    before = len(app.of("voice_audio")), len(app.of("voice_cut"))
    await app.send("voice_sound", on=False)
    await app.backend.says(PCM)
    assert (len(app.of("voice_audio")), len(app.of("voice_cut"))) == (before[0], before[1] + 1)
    await app.send("voice_sound", on=True)
    await app.backend.says(PCM)
    assert len(app.of("voice_audio")) > before[0]
    await app.session.close()


async def test_the_user_speaking_over_the_result_cuts_it():
    app = await finished()
    await app.backend.says(PCM)
    cuts = len(app.of("voice_cut"))
    await app.live.speech_start()
    assert len(app.of("voice_cut")) == cuts + 1
    await app.session.close()


async def test_nothing_is_said_while_the_user_speaks_or_after_a_stop():
    app = App(Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW), backend=Says)
    await app.voice_on()
    await app.live._connect()
    await app.start()
    await app.send("stop", task="t1")
    await asyncio.sleep(0.02)
    assert said(app) == []  # it did not end by itself
    await app.live.speech_start()
    app.live.say(SAY_RESULT, "Done", "Export it")
    await asyncio.sleep(0.02)
    assert said(app) == []
    await app.session.close()


async def test_a_voice_that_cannot_read_out_says_nothing():
    app = App(FakeAgent([("Reading", "app.read()")]), backend=Responds)
    await app.voice_on()
    await app.live._connect()
    await app.start()
    await until(lambda: app.of("done"))
    await asyncio.sleep(0.02)
    assert not app.live._pending and app.live._turn is None
    await app.session.close()


async def heard_once(**voice):
    agent = Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW)
    app = App(agent, backend=Says)
    await app.voice_on(**voice)
    await app.start()
    await app.speak()
    await app.backend.says(LiveEvent("heard", text=PAY, reason=ONE_HEARING), call("steer", text=PAY), LiveEvent("turn_done"))
    return app, agent


async def test_with_the_sound_on_a_number_heard_once_is_read_back_in_digits_and_waits():
    app, agent = await heard_once()
    assert agent.steered == [] and app.session._arbiter.paused
    assert app.of("voice_alert")[-1].fields["text"] == "I heard 1500. Is that right?"
    await app.session.close()


async def test_muted_a_number_heard_once_is_shown_and_the_task_goes_on():
    app, agent = await heard_once(voice_sound=False)
    await until(lambda: agent.steered)
    assert agent.steered[-1].endswith(PAY) and not app.session._arbiter.paused
    assert app.of("voice_alert")[-1].fields["text"] == "Heard: 1500"
    assert not any(s[0] == "respond" for s in app.backend.sent)
    await app.session.close()


async def test_muted_an_unclear_request_is_asked_on_screen_and_the_task_stays_held():
    agent = Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW)
    app = App(agent, backend=Says)
    await app.voice_on(voice_sound=False)
    await app.start()
    await app.speak("点那个按钮")
    await app.backend.says(call("steer", text="点那个按钮"), LiveEvent("turn_done"))
    assert agent.steered == [] and app.session._arbiter.paused and app.live._turn is None
    assert app.of("voice_alert") and not any(s[0] == "respond" for s in app.backend.sent)
    await app.session.close()


@pytest.mark.parametrize("local, cloud, taken", [
    ("ADD ONE HUNDRED TWENTY NINE THOUSAND THREE HUNDRED TWELVE", "Add 129,312", True),
    ("ADD ONE HUNDRED TWENTY NINE THOUSAND THREE HUNDRED TWELVE", "Add 129,321", False)])
async def test_a_number_the_recognizer_wrote_in_words_is_compared_with_the_transcript_s_digits(local, cloud, taken):
    agent = Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW)
    app = App(agent, backend=Says)
    await app.voice_on()
    await app.start()
    await app.speak(cloud)
    app.live._turn.local_words = local
    await app.backend.says(call("steer", text=cloud), LiveEvent("turn_done"))
    await asyncio.sleep(0.05)
    assert bool(agent.steered) is taken
    await app.session.close()


@pytest.mark.parametrize("fields, asked", [({}, 1), ({"voice_sound": False}, 0)])
async def test_a_step_that_waits_for_an_ok_is_asked_aloud_and_on_screen_or_muted_on_screen_only(fields, asked):
    app = App(FakeAgent([("Send the message", "app.element(1).click()")]), backend=Says)
    await app.voice_on(**fields)
    await app.live._connect()
    await app.start()
    await until(lambda: app.of("confirm"))
    await asyncio.sleep(0.02)
    assert len(said(app)) == asked and all(app.of("confirm")[0].fields["question"] in text for text in said(app))
    await app.session.close()


def test_it_speaks_the_language_of_the_request():
    assert _language("打开计算器") == "Chinese" and _language("OPEN CALCULATOR") == "English"
