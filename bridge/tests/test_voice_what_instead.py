"""Cloud voice after a finished task: "不要使用Python。" says what not to use and not what to use. The app asks, and the answer goes
on with those words (issue #526). No model, network or key: a fake backend says what the ear answers."""

import asyncio

import pytest

from openskydive_bridge.fake_agent import FakeAgent
from openskydive_bridge.live_port import INTENT_TOOL, KINDS, LiveEvent
from openskydive_bridge.live_voice import INSTEAD_EN, INSTEAD_ZH

from .test_live_voice import SLOW, App, Steerable, _Answers, _ended_while_speaking, ear
from .test_live_voice_clarify import Responds
from .test_voice_echo_by_content import replied

NO_PYTHON = "不要使用Python。"


async def ended(app):
    async with asyncio.timeout(10):
        while not app.of("done"):
            await asyncio.sleep(0.01)


async def after_a_task(backend=Responds):
    app = App(FakeAgent([("Reading", "app.read()")], step_delay=0), backend=backend)
    await app.voice_on()
    await app.start()
    await ended(app)
    assert not app.live._hands.running() and app.live._hands.last_request()
    return app


async def says(app, words, kind="request", **more):
    await app.speak(words)
    await app.backend.says(ear(kind, words, **more), LiveEvent("turn_done"), LiveEvent("turn_done"))


@pytest.mark.parametrize("kind", ["request", "change", "chat", "unclear"])
@pytest.mark.parametrize(("words", "question"), [(NO_PYTHON, INSTEAD_ZH), ("Not in Python.", INSTEAD_EN)])
async def test_words_that_only_reject_something_are_asked_about_and_start_nothing(kind, words, question):
    app = await after_a_task()
    await says(app, words, kind, needs_instead=True)
    assert app.of("voice_request") == []
    assert app.of("voice_intent")[-1].fields["note"] == question
    (asked,) = [sent for sent in app.backend.sent if sent[0] == "respond"]
    assert question in asked[2] and "which one" not in asked[2]
    await app.session.close()


async def test_the_answer_goes_on_with_what_was_rejected():
    app = await after_a_task()
    await says(app, NO_PYTHON, needs_instead=True)
    await says(app, "用汇编。")
    (request,) = app.of("voice_request")
    assert request.fields["text"].startswith("不要使用Python") and request.fields["text"].endswith("用汇编。")
    await app.session.close()


async def test_a_word_too_short_to_answer_leaves_the_question_open():
    app = await after_a_task()
    await says(app, NO_PYTHON, needs_instead=True)
    await says(app, "好")
    assert app.of("voice_request") == []
    await says(app, "用汇编。")
    assert app.of("voice_request")[-1].fields["text"].startswith("不要使用Python")
    await app.session.close()


async def test_the_question_needs_no_exact_quote():
    app = await after_a_task()
    await app.speak("Not in Pyton.")
    await app.backend.says(ear("request", "not in Python please", needs_instead=True), LiveEvent("turn_done"), LiveEvent("turn_done"))
    assert app.of("voice_intent")[-1].fields["note"] == INSTEAD_EN
    await app.session.close()


async def test_the_question_is_shown_when_it_cannot_be_said():
    app = await after_a_task(backend=None)
    await says(app, NO_PYTHON, needs_instead=True)
    assert app.of("voice_alert")[-1].fields["text"] == INSTEAD_ZH
    await app.session.close()


def asked_or_begun(app):
    return [sent for sent in app.backend.sent if sent[0] == "respond"] + app.of("voice_request")


async def no_task(app):
    await app.voice_on()


async def a_stopped_task(app):
    await app.voice_on()
    await app.start()
    await app.send("stop", task="t1")
    await asyncio.sleep(0.02)


async def a_task_long_ago(app):
    app.live._clock = lambda: 1000.0  # noqa: SLF001 - whole seconds: with others, 300 s later can count as a little less
    await app.voice_on()
    await app.start()
    await ended(app)
    app.live._clock = lambda: 1300.0  # noqa: SLF001


@pytest.mark.parametrize("before", [no_task, a_stopped_task, a_task_long_ago])
@pytest.mark.parametrize("kind", ["request", "change", "chat", "unclear"])
async def test_with_no_task_just_done_nothing_is_asked_and_nothing_starts(before, kind):
    app = App(FakeAgent([("Reading", "app.read()")], step_delay=SLOW if before is a_stopped_task else 0), backend=Responds)
    await before(app)
    await says(app, "Don't use Python.", kind, needs_instead=True)
    assert asked_or_begun(app) == []
    await app.session.close()


@pytest.mark.parametrize("kind", ["stop", "pause", "resume", "answer", "cancel_queued", "ack", "question"])
async def test_what_the_ear_calls_something_else_stays_that(kind):
    app = await after_a_task()
    await says(app, "Stop, not like that.", kind, needs_instead=True)
    assert app.of("voice_request") == [] and not any(INSTEAD_EN in str(sent) for sent in app.backend.sent)
    await app.session.close()


async def test_words_about_a_request_on_its_way_let_it_begin_paused():
    app = await after_a_task()
    await says(app, "Open Mail.")
    await says(app, "Not in Mail.", needs_instead=True)
    assert [event.fields["text"] for event in app.of("voice_request")] == ["Open Mail."]
    assert app.of("voice_alert")[-1].fields["text"].startswith("Didn't catch that: paused")
    await app.session.close()


async def test_the_apps_own_words_coming_back_are_not_asked_about():
    app = await after_a_task()
    await replied(app, "好的，不要使用Python。")
    await says(app, NO_PYTHON, "chat", needs_instead=True)
    assert asked_or_begun(app) == []
    await app.session.close()


async def test_a_number_that_is_rejected_is_not_read_back_first():
    app = await after_a_task()
    await app.speak("不要用1500。")
    app.live._pending[-1].one_hearing = True  # noqa: SLF001
    await app.backend.says(ear("request", "不要用1500。", needs_instead=True), LiveEvent("turn_done"), LiveEvent("turn_done"))
    assert app.of("voice_intent")[-1].fields["note"] == INSTEAD_ZH
    await app.session.close()


async def test_said_as_the_task_ends_it_still_goes_on_with_the_answer():
    app = await _ended_while_speaking(NO_PYTHON)
    await app.backend.says(ear("change", NO_PYTHON, needs_instead=True), LiveEvent("turn_done"), LiveEvent("turn_done"))
    await says(app, "用汇编。")
    (request,) = app.of("voice_request")
    assert request.fields["text"].startswith("不要使用Python")
    await app.session.close()


async def test_a_running_task_is_told_as_before():
    agent = Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW)
    app = App(agent, backend=Responds)
    await app.voice_on()
    await app.start()
    await says(app, NO_PYTHON, "change", needs_instead=True)
    assert [event.fields["text"] for event in app.of("voice_steer")] == [NO_PYTHON]
    await app.session.close()


def test_the_ear_can_say_so():
    assert INTENT_TOOL["parameters"]["properties"]["needs_instead"] == {"type": "boolean"}


@pytest.mark.parametrize(("words", "mark"), [("点那个按钮", "needs_which"), (NO_PYTHON, "needs_instead")])
async def test_an_answer_begun_before_the_task_ended_still_goes_with_the_question(words, mark):
    agent = _Answers()
    app = App(agent, backend=Responds)
    await app.voice_on()
    await app.send("start", task="t1", text="打开计算器。", mode="act")
    await app.speak(words)
    await app.speak("红色那个。")
    agent.finish.set()
    await ended(app)
    await app.backend.says(ear("change", words, **{mark: True}), LiveEvent("turn_done"))
    await app.backend.says(ear("change", "红色那个。"), LiveEvent("turn_done"))
    (request,) = app.of("voice_request")
    assert words.rstrip("。") in request.fields["text"] and "红色那个" in request.fields["text"]
    await app.session.close()


async def number_read_back():
    app = await after_a_task()
    await app.speak("给安娜转账1500。")
    app.live._pending[-1].one_hearing = True  # noqa: SLF001
    await app.backend.says(ear("request", "给安娜转账1500。", grave=True), LiveEvent("turn_done"), LiveEvent("turn_done"))
    assert app.live._unchecked is not None  # noqa: SLF001
    return app


async def test_a_correction_of_a_number_read_back_stays_a_correction():
    app = await number_read_back()
    await says(app, "不是1500，是1600。", "change", needs_instead=True)
    assert app.of("voice_request") == [] and app.live._unchecked is not None  # noqa: SLF001
    assert "1500" in app.live._unchecked.words and "1600" in app.live._unchecked.words  # noqa: SLF001
    await app.session.close()


@pytest.mark.parametrize("words", ["不要用微信。", NO_PYTHON])
@pytest.mark.parametrize("kind", [kind for kind in KINDS if kind != "answer"])
async def test_a_rejection_after_a_number_read_back_starts_nothing(kind, words):
    app = await number_read_back()
    await says(app, words, kind, needs_instead=True)
    assert app.of("voice_request") == []
    await app.session.close()
