"""The yes to a number read back counts under the conditions of a yes to a step: loud enough, whole, and heard the same
here. It ends no pause but the one the question made, and a hold, a stop or a no after the question ends the offer."""

import asyncio

import pytest

from openskydive_bridge import live_gemini
from openskydive_bridge.arbiter import user_input
from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import (TOO_QUIET_EN, TOO_QUIET_ZH, UNDELIVERED_EN, UNDELIVERED_ZH, UNFINISHED_EN,
                                           UNFINISHED_ZH)

from .test_live_gemini import DONE, WORDS
from .test_live_gemini import call as calls
from .test_live_voice import SLOW, App, Steerable, call, ear
from .test_live_voice_clarify import Responds
from .test_live_voice_numbers import PAY, asked, once
from .test_local_words import FakeSpotter
from .test_voice_whole_transcript import LOUD, Offline, speak

QUIET = b"\x01\x00" * 320


def holder(app):
    return app.session._arbiter.holder


def alert(app):
    return app.of("voice_alert")[-1].fields["text"]


def hands(app):
    app.session._arbiter.signal(user_input("Paused: you moved the mouse"), running=True)
    assert holder(app) == "user_input"


async def says(app, words, local="", *calls, loud=True, seconds=0.6):
    """One sentence through the microphone path; ``local``: what this computer's recognizer hears of it."""
    app.live._spotter = FakeSpotter(local)
    await app.live.speech_start()
    for frame in range(1, round(seconds * 50) + 1):
        await app.live.audio(LOUD if loud else QUIET, speech_s=frame / 50)
    await app.live.speech_end()
    if words:
        await app.backend.says(LiveEvent("heard", text=words), *calls, LiveEvent("turn_done"))
    await asyncio.sleep(0.01)


async def speak_without_a_reply(app):
    await app.live.speech_start()
    await app.live.audio(LOUD, speech_s=0.3)
    await app.live.audio(LOUD, speech_s=0.6)
    await app.live.speech_end()


async def asked_with_nothing_running():
    app = App(backend=Responds)
    await app.voice_on()
    await app.speak()
    await app.backend.says(once(PAY), call("start_task", text=PAY), LiveEvent("turn_done"), LiveEvent("turn_done"))
    return app


@pytest.mark.parametrize("kind", ["ack", "change", "resume", None])
@pytest.mark.parametrize("words, local, loud, why", [
    ("yes", "yes", False, TOO_QUIET_EN), ("可以", "可以", False, TOO_QUIET_ZH),
    ("yes", "no", True, UNFINISHED_EN), ("可以", "不对", True, UNFINISHED_ZH), ("可以", "不可以", True, UNFINISHED_ZH)])
async def test_a_doubtful_yes_sends_nothing_and_a_plain_one_after_it_does(kind, words, local, loud, why):
    app, agent = await asked()
    await says(app, words, local, *([ear(kind, words)] if kind else []), loud=loud)
    assert agent.steered == [] and holder(app) == "voice"
    said = app.of("voice_intent")[-1].fields
    assert alert(app) == why == said["note"] and said["done"] is False
    await says(app, words, words)
    assert len(agent.steered) == 1 and agent.steered[0].endswith(PAY) and holder(app) is None
    await app.session.close()


@pytest.mark.parametrize("words, first, rest", [("yes", "yes", "but wait until tomorrow"), ("可以", "可以", "但是等到明天")])
async def test_with_gemini_the_first_words_of_a_longer_answer_send_nothing(monkeypatch, words, first, rest):
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.0)
    for local, seconds, sent in ((f"{first} {rest}", 0.6, 0), (first, 1.9, 0), (first, 0.6, 1)):
        app, agent = await asked()
        await app.live._close()
        app.live._spotter = FakeSpotter(local)
        made = []
        app.live.providers = {"gemini": lambda made=made: made.append(Offline({"GEMINI_API_KEY": "k"})) or made[-1]}
        app.live.provider = "gemini"
        await app.live._connect()
        await speak(app, made[-1], seconds)
        await made[-1].receive(WORDS(first))
        assert agent.steered == []  # more of the sentence may still come
        await made[-1].receive(calls("intent", {"kind": "ack", "evidence": first}))
        await made[-1].receive(DONE)
        await asyncio.sleep(0.01)
        assert len(agent.steered) == sent
        await app.session.close()


async def test_a_yes_the_person_speaks_on_after_sends_nothing():
    app, agent = await asked()
    app.live._spotter = FakeSpotter("yes")
    await speak_without_a_reply(app)
    await app.live.speech_start()
    await app.backend.says(LiveEvent("heard", text="yes"), ear("change", "yes"), LiveEvent("turn_done"))
    assert agent.steered == [] and holder(app) == "voice"
    await app.session.close()


# --- pauses ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("words, why", [("yes", UNDELIVERED_EN), ("可以", UNDELIVERED_ZH)])
@pytest.mark.parametrize("while_speaking", [True, False])
async def test_a_pause_by_your_hands_after_the_question_ends_the_offer_and_stays(words, why, while_speaking):
    app, agent = await asked()
    if while_speaking:
        app.live._spotter = FakeSpotter(words)
        await app.live.speech_start()
        await app.live.audio(LOUD, speech_s=0.3)
        await app.live.audio(LOUD, speech_s=0.6)
        hands(app)
        await app.live.speech_end()
        await app.backend.says(LiveEvent("heard", text=words), ear("ack", words), LiveEvent("turn_done"))
    else:
        hands(app)
        await says(app, words, words, ear("ack", words))
    assert agent.steered == [] and holder(app) == "user_input" and alert(app) == why
    await says(app, words, words, ear("ack", words))
    assert agent.steered == [] and holder(app) == "user_input"
    await app.session.close()


async def test_after_resume_was_pressed_a_yes_is_no_answer_any_more():
    app, agent = await asked()
    await app.send("resume", task="t1")
    await says(app, "yes", "yes", ear("ack", "yes"))
    assert agent.steered == [] and holder(app) is None
    await app.session.close()


async def in_your_hands_pause():
    agent = Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW)
    app = App(agent, backend=Responds)
    await app.voice_on()
    await app.start()
    hands(app)
    await app.speak()
    await app.backend.says(once(PAY), call("steer", text=PAY), LiveEvent("turn_done"), LiveEvent("turn_done"))
    assert holder(app) == "user_input"
    return app, agent


@pytest.mark.parametrize("words, calls", [("yes", []), ("no, 1900", [ear("change", "no, 1900")])])
async def test_an_answer_goes_to_a_task_you_had_paused_before_the_question_and_it_stays_paused(words, calls):
    app, agent = await in_your_hands_pause()
    await says(app, words, words, *calls)
    assert len(agent.steered) == 1 and holder(app) == "user_input"
    await app.session.close()


async def test_a_correction_asked_about_in_your_pause_leaves_it_to_you():
    app, agent = await in_your_hands_pause()
    await app.speak()
    await app.backend.says(once("no, 1900"), call("steer", text="no, 1900"), LiveEvent("turn_done"), LiveEvent("turn_done"))
    await says(app, "yes", "yes")
    assert len(agent.steered) == 1 and holder(app) == "user_input"
    await app.session.close()


async def test_a_correction_ends_no_pause_by_your_hands():
    app, agent = await asked()
    hands(app)
    await says(app, "no, 1900", "no 1900", ear("change", "no, 1900"))
    assert len(agent.steered) == 1 and holder(app) == "user_input"
    await app.session.close()


async def test_the_yes_to_a_corrected_number_ends_the_pause_that_the_first_question_made():
    app, agent = await asked()
    await app.speak()
    await app.backend.says(once("no, 1900"), call("steer", text="no, 1900"), LiveEvent("turn_done"), LiveEvent("turn_done"))
    await says(app, "yes", "yes")
    assert len(agent.steered) == 1 and holder(app) is None
    await app.session.close()


# --- a stop or a no in between ------------------------------------------------------------------------------------
@pytest.mark.parametrize("said", ["stop", "停"])
async def test_a_stop_after_the_question_ends_the_offer(said):
    app = await asked_with_nothing_running()
    await says(app, "", said)  # decided here: the voice model hears nothing of it
    await says(app, "yes", "yes", ear("ack", "yes"))
    assert app.of("voice_request") == []
    await app.session.close()


async def test_a_sentence_that_got_no_reply_ends_the_offer_for_it_may_have_been_a_stop():
    app = await asked_with_nothing_running()
    app.live._reply_timeout_s = 0.02
    await says(app, "", "a longer sentence that nobody answered", seconds=2.2)
    await asyncio.sleep(0.1)
    await says(app, "yes", "yes", ear("ack", "yes"))
    assert app.of("voice_request") == []
    await app.session.close()


async def test_a_yes_after_the_task_ended_is_told_nothing():
    app, agent = await asked()
    app.live.forget()
    told = len(app.of("voice_alert"))
    await says(app, "yes", "yes", ear("ack", "yes"))
    assert agent.steered == [] and len(app.of("voice_alert")) == told
    await app.session.close()


async def test_a_stop_heard_only_here_ends_the_offer():
    app = await asked_with_nothing_running()
    await says(app, "yes", "stop", ear("ack", "yes"), seconds=2.2)  # long enough to have gone to the model
    await says(app, "yes", "yes", ear("ack", "yes"))
    assert app.of("voice_request") == []
    await app.session.close()


async def test_a_no_that_the_yes_was_said_over_ends_the_offer():
    app = await asked_with_nothing_running()
    for local in ("no do not do that now", "yes"):
        app.live._spotter = FakeSpotter(local)
        await speak_without_a_reply(app)
    await app.backend.says(LiveEvent("heard", text="no, do not do that now"), ear("chat", "no"), LiveEvent("turn_done"))
    await app.backend.says(LiveEvent("heard", text="yes"), ear("ack", "yes"), LiveEvent("turn_done"))
    assert app.of("voice_request") == []
    await app.session.close()


async def test_with_nothing_running_a_doubtful_yes_leaves_the_question_open():
    app = await asked_with_nothing_running()
    await says(app, "yes", "yes", ear("ack", "yes"), loud=False)
    assert app.of("voice_request") == [] and alert(app) == TOO_QUIET_EN
    await says(app, "yes", "yes", ear("ack", "yes"))
    assert [e.fields["text"] for e in app.of("voice_request")] == [PAY]
    await app.session.close()


async def test_a_yes_whose_whole_transcript_has_come_counts_before_the_reply():
    class Transcribes(Responds):
        transcribes_committed_audio_only = True  # as Qwen and GPT Realtime

    app = App(backend=Transcribes)
    await app.voice_on()
    await app.speak()
    await app.backend.says(once(PAY), call("start_task", text=PAY), LiveEvent("turn_done"), LiveEvent("turn_done"))
    app.live._spotter = FakeSpotter("yes")
    await speak_without_a_reply(app)
    await app.backend.says(LiveEvent("heard", text="yes"))
    assert [e.fields["text"] for e in app.of("voice_request")] == [PAY]
    await app.backend.says(ear("request", "yes"), LiveEvent("turn_done"))  # the reply to it asks for nothing more
    assert [e.fields["text"] for e in app.of("voice_request")] == [PAY] and not app.of("voice_queue")
    await app.session.close()


@pytest.mark.parametrize("words", ["yes", "Yes, go ahead.", "可以", "好的，可以"])
async def test_a_plain_yes_starts_the_request_at_once(words):
    app = await asked_with_nothing_running()
    await says(app, words, words)
    assert [e.fields["text"] for e in app.of("voice_request")] == [PAY]
    await app.session.close()
