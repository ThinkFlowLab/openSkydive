"""Gemini sends nothing for a sentence that a newer one replaced before its reply began (live, 2026-12-22). The real adapter
and session against a Gemini server on this machine: nothing runs without the lost words, and the user is asked for all of it."""

import asyncio

import pytest

from openskydive_bridge.arbiter import voice_pause
from openskydive_bridge.live_gemini import GeminiLive, cost_usd
from openskydive_bridge.live_port import REPLACED, LiveEvent
from openskydive_bridge.live_voice import ALL_AGAIN_EN, ALL_AGAIN_ZH

from .fake_gemini_live import Call, gemini, speech
from .test_live_gemini import DONE, SPEECH, WORDS, backend, call, say
from . import test_voice_stop_as_task_begins as begins
from .test_live_voice import SLOW, App, Steerable, _Answers, ear
from .test_live_voice_answer import ear as card_ear
from .test_voice_number_yes import asked_with_nothing_running

CUT = {"serverContent": {"interrupted": True}}


def never():
    """The model is still thinking when the next sentence comes."""
    return [asyncio.Event()]


def intent(kind, words):
    return [Call("intent", {"kind": kind, "evidence": words})]


async def until(ready):
    async with asyncio.timeout(3):  # far less than the 8 s after which an unanswered sentence is given up
        while not ready():
            await asyncio.sleep(0.01)


async def listening(server, running=False):
    app = App(Steerable([("Reading", "app.read()")] * 200, step_delay=SLOW))
    app.live.providers = {"gemini": lambda: GeminiLive({"GEMINI_API_KEY": "k"}, url=server.url)}
    await app.voice_on(voice_provider="gemini")
    if running:
        await app.start()
    return app


async def sentence(app, server, words):
    """Said to its end, and its transcript came, as when a person speaks."""
    heard = len(server.last.turns) if server.sessions else 0
    await app.live.speech_start()
    await app.live.audio(speech(words))
    await app.live.speech_end()
    await until(lambda: server.sessions and len(server.last.turns) > heard)
    await until(lambda: not server.transcribe(words) or not app.live._backend.pending or app.live._backend.pending[-1].heard)


async def said_quickly(server, *said, running=False, paused=False):
    app = await listening(server, running)
    if paused:
        app.session._arbiter.signal(voice_pause(), running=True)
    for words in said:
        await sentence(app, server, words)
    await until(lambda: not app.live._pending)
    return app


def replies(kind, *said):
    """The model answers only the last sentence."""
    script = {**{words: never() for words in said[:-1]}, said[-1]: intent(kind, said[-1])}
    return lambda turn: script[turn.heard]


def alerts(app):
    return [event.fields["text"] for event in app.of("voice_alert")]


def ran(app):
    return [event.fields["text"] for event in app.of("voice_request")] + app.session._agent.steered + app.live._queued


def quoted(*said):
    return " ".join(f"“{words}”" for words in said)


@pytest.mark.parametrize("running", [False, True])
@pytest.mark.parametrize("said, note", [
    (("open the calculator", "open notes"), ALL_AGAIN_EN), (("打开计算器", "打开备忘录"), ALL_AGAIN_ZH),
    (("whatever you do, do not", "delete the second note"), ALL_AGAIN_EN),
    (("open the calculator", "open the calendar", "open notes"), ALL_AGAIN_EN)])
async def test_after_a_replaced_sentence_nothing_runs_and_all_of_it_is_asked_for_at_once(said, note, running):
    async with gemini(replies("change" if running else "request", *said)) as server:
        app = await said_quickly(server, *said, running=running)
        assert ran(app) == [] and alerts(app)[-1] == f"{note}: {quoted(*said)}"
        assert app.session._arbiter.paused is running
        assert len(server.sessions) == 1 and not server.wrong
        await app.session.close()


async def test_a_lost_sentence_that_nobody_heard_is_not_named():
    said = "whatever you do, do not", "delete the second note"
    async with gemini(replies("request", *said)) as server:
        server.transcribe = lambda words: "" if words == said[0] else words
        app = await said_quickly(server, *said)
        assert ran(app) == [] and alerts(app) == [ALL_AGAIN_EN]
        await app.session.close()


async def test_the_next_request_runs_once_all_of_it_was_asked_for():
    said = "open the calculator", "open notes"
    script = {said[0]: never(), said[1]: intent("request", said[1]), "open mail": intent("request", "open mail")}
    async with gemini(lambda turn: script[turn.heard]) as server:
        app = await said_quickly(server, *said)
        await sentence(app, server, "open mail")
        await until(lambda: not app.live._pending)
        assert ran(app) == ["open mail"] and len(alerts(app)) == 1
        await app.session.close()


@pytest.mark.parametrize("kind, second", [("stop", "stop"), ("cancel_queued", "never mind")])
async def test_after_a_stop_or_a_never_mind_the_lost_sentence_is_not_asked_for(kind, second):
    async with gemini(replies(kind, "open the calculator", second)) as server:
        app = await said_quickly(server, "open the calculator", second)
        assert ran(app) == [] and not any(ALL_AGAIN_EN in text for text in alerts(app))
        await app.session.close()


async def test_a_stop_after_a_replaced_sentence_still_pauses_the_task():
    async with gemini(replies("stop", "use the blue one", "stop")) as server:
        app = await said_quickly(server, "use the blue one", "stop", running=True)
        assert app.session._arbiter.paused and not any(ALL_AGAIN_EN in text for text in alerts(app))
        await app.session.close()


async def test_a_continue_after_a_replaced_sentence_does_not_go_on():
    async with gemini(replies("resume", "please don't", "continue")) as server:
        app = await said_quickly(server, "please don't", "continue", running=True, paused=True)
        assert app.session._arbiter.paused and alerts(app)[-1] == f"{ALL_AGAIN_EN}: {quoted("please don't", 'continue')}"
        await app.session.close()


async def test_small_talk_after_a_replaced_sentence_names_only_what_was_lost():
    async with gemini(replies("chat", "open the calculator", "what a nice day")) as server:
        app = await said_quickly(server, "open the calculator", "what a nice day")
        assert alerts(app) == [f"{ALL_AGAIN_EN}: {quoted('open the calculator')}"]
        await app.session.close()


async def test_a_reply_that_never_came_costs_nothing():
    async with gemini(replies("request", "open the calculator", "open notes")) as server:
        app = await said_quickly(server, "open the calculator", "open notes")
        assert app.live.spent_usd == pytest.approx(cost_usd(server.usage))
        await app.session.close()


async def test_a_request_after_a_lost_one_is_asked_for_too_when_it_is_spoken_over_itself():
    app = App()
    await app.voice_on()
    for words in ("open the calculator", "", ""):  # the server transcribes the later ones once the first has ended
        await app.speak(words)
    await app.backend.says(LiveEvent("turn_done", reason=REPLACED), LiveEvent("heard", text="open notes"),
                           ear("request", "open notes"), ear("request", "open notes"), LiveEvent("turn_done"))
    assert app.of("voice_request") == []
    assert alerts(app) == [f"{ALL_AGAIN_EN}: {quoted('open the calculator', 'open notes')}"]  # named once, not per call
    await app.session.close()


async def test_two_requests_whose_replies_both_come_are_both_kept_and_nothing_is_told_as_lost():
    first, second = "open the calculator", "open notes"
    async with gemini(lambda turn: intent("request", turn.heard)) as server:
        app = await listening(server)
        await sentence(app, server, first)
        await until(lambda: app.of("voice_request"))
        await sentence(app, server, second)
        await until(lambda: not app.live._pending)
        assert [event.fields["text"] for event in app.of("voice_request")] == [first]
        assert app.live._queued == [second] and app.of("voice_alert") == []
        await app.session.close()


async def test_a_reply_that_crossed_the_next_sentence_is_still_the_first_ones():
    g, sink = backend()
    await say(g)
    await g.receive(WORDS("open the calculator"))
    await say(g, voiced=False)  # its start is sent; the server has not said yet that it heard it
    await g.receive(call("start_task", {"text": "open the calculator"}))
    assert sink.kinds() == ["heard", "call"] and len(g.pending) == 2
    await g.receive(SPEECH)
    await g.receive(CUT)
    await g.receive(DONE)
    await g.receive(WORDS("open notes"))
    assert [event.text for event in sink.events if event.kind == "heard"] == ["open the calculator", "open notes"]
    assert sink.kinds() == ["heard", "call", "turn_done", "heard"]
    await g.close()


async def test_the_cut_of_a_reply_ends_the_sentence_it_belongs_to():
    g, sink = backend()
    await say(g)
    await g.receive(WORDS("open the calculator"))
    await say(g)
    await g.receive(CUT)
    await g.receive(DONE)
    assert sink.kinds() == ["heard", "turn_done"] and len(g.pending) == 1
    await g.close()


async def test_a_request_that_was_taken_is_not_told_as_lost_when_it_is_spoken_over():
    app = App()
    await app.voice_on()
    await app.speak("open the calculator")
    await app.backend.says(ear("request", "open the calculator"))
    await app.live.speech_start()  # before that reply has ended
    await app.backend.says(LiveEvent("turn_done"))
    assert [event.fields["text"] for event in app.of("voice_request")] == ["open the calculator"]
    assert app.of("voice_alert") == []
    await app.session.close()


async def test_a_reply_that_beats_the_word_that_speech_was_heard_is_the_sentences_own():
    g, sink = backend()
    await say(g, voiced=False)
    await g.receive(WORDS("open the calculator"))
    await g.receive(call("start_task", {"text": "open the calculator"}))
    assert sink.kinds() == ["heard", "call"] and len(g.pending) == 1
    await g.close()


async def test_a_change_after_a_lost_one_is_no_new_task_when_the_task_ended_meanwhile():
    app = App(answers := _Answers())
    await app.voice_on()
    await app.start()
    await app.speak("use the blue one")
    await app.speak("make it larger")
    answers.finish.set()
    await until(lambda: not app.session._running())
    await app.backend.says(LiveEvent("turn_done", reason=REPLACED), LiveEvent("heard", text="make it larger"),
                           ear("change", "make it larger"), LiveEvent("turn_done"))
    assert app.of("voice_request") == []
    await app.session.close()


async def lost_and(app, words, *calls):
    """A sentence that nobody heard is replaced by ``words``."""
    await app.backend.says(LiveEvent("turn_done", reason=REPLACED), LiveEvent("heard", text=words), *calls, LiveEvent("turn_done"))


@pytest.mark.parametrize("words, kind", [("open mail", "request"), ("what a nice day", "chat")])
@pytest.mark.parametrize("begun", [False, True])
async def test_a_request_on_its_way_is_held_for_the_lost_sentence_may_have_been_a_stop(words, kind, begun):
    app = await begins.asked()
    app.here.words = ""
    await app.speak()
    await app.speak()
    if begun:
        await begins.begins(app)
    await lost_and(app, words, ear(kind, words))
    if not begun:
        await begins.begins(app)
    assert begins.holder(app) == "voice" and len(app.of("voice_request")) == 1
    await app.session.close()


@pytest.mark.parametrize("call", [card_ear(True, "yes"), ear("ack", "yes"), ear("request", "yes")])
async def test_a_yes_to_a_number_read_back_does_not_count_after_a_lost_sentence(call):
    app = await asked_with_nothing_running()
    await app.speak()
    await app.speak()
    await lost_and(app, "yes", call)
    assert app.of("voice_request") == [] and alerts(app)[-1] == ALL_AGAIN_EN
    await app.speak()
    await app.backend.says(LiveEvent("heard", text="yes"), ear("ack", "yes"), LiveEvent("turn_done"))
    assert app.of("voice_request") == []  # the lost sentence may have been a no: the offer is over
    await app.session.close()


async def test_a_message_that_says_no_cut_came_is_no_reply():
    g, sink = backend()
    await say(g)
    await g.receive(WORDS("open the calculator"))
    await say(g)
    await g.receive({"serverContent": {"interrupted": False}})
    assert sink.kinds() == ["heard"] and len(g.pending) == 2
    await g.close()
