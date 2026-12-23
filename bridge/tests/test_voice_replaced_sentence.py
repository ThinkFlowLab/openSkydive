"""Gemini sends nothing for a sentence that a newer one replaced before its reply began (live, 2026-12-22). The real adapter
and session against a Gemini server on this machine: the newer sentence gets its own reply, and the lost one is told."""

import asyncio

import pytest

from openskydive_bridge.live_gemini import GeminiLive
from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import SAY_AGAIN, SAY_AGAIN_ZH, UNDELIVERED_EN

from .fake_gemini_live import Call, gemini, speech
from .test_live_gemini import DONE, SPEECH, WORDS, backend, call, say
from .test_live_voice import SLOW, App, Steerable, ear

NEVER = [asyncio.Event()]  # the model is still thinking when the next sentence comes
CUT = {"serverContent": {"interrupted": True}}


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
    """Said to its end, and the server has it."""
    heard = len(server.last.turns) if server.sessions else 0
    await app.live.speech_start()
    await app.live.audio(speech(words))
    await app.live.speech_end()
    await until(lambda: server.sessions and len(server.last.turns) > heard)


@pytest.mark.parametrize("first, second, note", [("open the calculator", "open notes", SAY_AGAIN), ("打开计算器", "打开备忘录", SAY_AGAIN_ZH)])
async def test_the_second_of_two_quick_requests_starts_and_the_lost_first_one_is_told(first, second, note):
    replies = {first: NEVER, second: intent("request", second)}
    async with gemini(lambda turn: replies[turn.heard]) as server:
        app = await listening(server)
        await sentence(app, server, first)
        await sentence(app, server, second)
        await until(lambda: app.of("voice_request") and not app.live._pending)
        assert [event.fields["text"] for event in app.of("voice_request")] == [second]
        assert [event.fields["text"] for event in app.of("voice_alert")] == [f"{note}: “{first}”"]
        assert len(server.sessions) == 1 and not server.wrong
        await app.session.close()


async def test_the_last_of_three_quick_requests_starts_and_both_others_are_told():
    said = ["open the calculator", "open the calendar", "open notes"]
    replies = {said[0]: NEVER, said[1]: NEVER, said[2]: intent("request", said[2])}
    async with gemini(lambda turn: replies[turn.heard]) as server:
        app = await listening(server)
        for words in said:
            await sentence(app, server, words)
        await until(lambda: app.of("voice_request") and not app.live._pending)
        assert [event.fields["text"] for event in app.of("voice_request")] == said[2:]
        assert [event.fields["text"] for event in app.of("voice_alert")] == [f"{SAY_AGAIN}: “{words}”" for words in said[:2]]
        await app.session.close()


async def test_a_lost_change_to_a_running_task_pauses_it_after_the_next_change_was_taken():
    first, second = "use the blue one", "make it larger"
    replies = {first: NEVER, second: intent("change", second)}
    async with gemini(lambda turn: replies[turn.heard]) as server:
        app = await listening(server, running=True)
        await sentence(app, server, first)
        await sentence(app, server, second)
        await until(lambda: app.session._agent.steered and not app.live._pending)
        assert app.session._agent.steered == [second] and app.session._arbiter.paused
        assert app.of("voice_alert")[-1].fields["text"] == f"{UNDELIVERED_EN}: “{first}”"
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
