"""What did not work in the Windows test of this voice design (2026-12-22): going on after a pause made with the mouse,
a request with a number in it, "skip" on a card, and ending a paused task with "stop"."""

import asyncio

import pytest

from openskydive_bridge.live_port import INSTRUCTIONS_WITH_ANSWERS
from openskydive_bridge.live_qwen import TaskRules
from openskydive_bridge.voice_decide import grounded, whole

from .test_live_voice import SLOW, App, FakeBackend, LiveEvent, Steerable
from .test_local_words import FakeSpotter, spoken, to_model
from .test_voice_intent_tool import intent
from .test_voice_undelivered import holder


class Told(TaskRules, FakeBackend):
    """A backend that is told the task's state, as every real one is."""


async def running(spotter=None, backend=FakeBackend):
    app = App(Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW), spotter=spotter, backend=backend)
    await app.voice_on()
    await app.start()
    return app


async def ended(app):
    for _ in range(100):
        if not app.session._running():
            return True
        await asyncio.sleep(0.01)
    return False


async def test_the_voice_model_is_told_of_a_pause_made_with_the_mouse():
    app = await running(backend=Told)
    await app.speak("嗯")
    await app.backend.says(intent("ack", "嗯"), LiveEvent("turn_done"))
    assert app.backend._state() == "running"
    app.live._hands.paused_by_hands = lambda: True
    assert app.backend._state() == "paused"
    await app.session.close()


@pytest.mark.parametrize("evidence, transcript", [
    ("add the numbers from one to thirty", "Add the numbers from 1 to 30."), ("twenty-five", "25"),
    ("two hundred and five", "205"), ("three thousand four hundred", "3,400"), ("a hundred", "100"),
    ("five plus three", "5 + 3"), ("三加五", "3加5"), ("十二乘以十二", "12乘以12"), ("二百零五", "205")])
def test_a_number_is_the_same_words_spelled_out_or_in_digits(evidence, transcript):
    assert grounded(evidence, transcript) and grounded(transcript, evidence)
    assert whole(evidence, transcript)


@pytest.mark.parametrize("evidence, transcript", [
    ("one to thirty", "1 to 13"), ("two hundred", "2000"), ("三加五", "3加6"), ("delete everything", "Add 1 to 30")])
def test_another_number_is_not_what_was_said(evidence, transcript):
    assert not grounded(evidence, transcript)


def test_skip_on_a_card_is_told_to_be_a_no():
    rules = TaskRules()
    rules.bind_task_state(lambda: True, lambda: False)
    rules.bind_question(lambda: ("c1", "Send it?"))
    told, _ = rules._rules(rules._state())
    assert '"skip"' in told and '"跳过"' in told
    assert '"skip"' in INSTRUCTIONS_WITH_ANSWERS


@pytest.mark.parametrize("words", ["stop", "stop the task", "停"])
@pytest.mark.parametrize("local", [True, False])
async def test_a_stop_said_while_paused_ends_the_task(words, local):
    app = await running(FakeSpotter("wait") if local else None)
    for said, kind in (("wait", "pause"), (words, "stop")):
        if local:
            app.live._spotter = FakeSpotter(said)
            await spoken(app)
            if kind == "pause":
                assert holder(app) == "voice"  # done here: no model hears it
                continue
        else:
            await app.speak(said)
        heard = [LiveEvent("heard", text=said)] if local else []  # ``speak`` has said it already
        await app.backend.says(*heard, intent(kind, said), LiveEvent("turn_done"))
    assert await ended(app)
    await app.session.close()


@pytest.mark.parametrize("kind", ["pause", "unclear"])
async def test_a_holding_word_said_while_paused_ends_nothing_unless_the_ear_says_stop(kind):
    app = await running(FakeSpotter("wait"))
    await spoken(app)
    app.live._spotter = FakeSpotter("stop")
    await spoken(app)
    await app.backend.says(LiveEvent("heard", text="Stop."), intent(kind, "Stop"), LiveEvent("turn_done"))
    await asyncio.sleep(0.05)
    assert app.session._running() and app.session._arbiter.paused
    await app.session.close()


async def test_a_stop_said_while_the_task_runs_is_still_done_here_as_a_pause():
    app = await running(FakeSpotter("stop"))
    await spoken(app)
    assert app.session._running() and holder(app) == "voice" and to_model(app) == []
    await app.session.close()
