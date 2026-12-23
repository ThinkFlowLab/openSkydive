"""Gemini's transcript comes in pieces with no last-piece marker: a spoken yes counts only when its words account for
all the speech this computer heard. The real Gemini adapter, a fake socket, no model, sound or network."""

import asyncio

import pytest

from openskydive_bridge import live_gemini
from openskydive_bridge.live_gemini import GeminiLive
from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.voice_decide import ANSWER, DEFAULT, RESUME, Heard, State, accounts_for, decide

from .test_live_gemini import DONE, SPEECH, WORDS, Sink, backend, say
from .test_live_gemini import call as calls
from .test_live_voice_answer import asking, ear, until
from .test_local_words import FakeSpotter

LOUD = b"\x00\x20" * 320
CARD_YES = {"kind": "answer", "answer": "allow"}


class Offline(GeminiLive):
    async def open(self, instructions, tools, on_event):
        self._instructions, self._tools, self._ws, self._on_event = instructions, tuple(tools), Sink(), on_event
        self._configured = self._state()


async def at_a_card(local: str | None):
    """A Send card is on screen, and Gemini is the voice. ``local``: what this computer's recognizer hears."""
    app = await asking()
    await app.live._close()
    app.live._spotter = FakeSpotter(local) if local is not None else None
    made = []
    app.live.providers = {"gemini": lambda: made.append(Offline({"GEMINI_API_KEY": "k"})) or made[-1]}
    app.live.provider = "gemini"
    await app.live._connect()
    return app, made[-1]


async def speak(app, gemini, seconds: float):
    await app.live.speech_start()
    for frame in range(1, round(seconds * 50) + 1):
        await app.live.audio(LOUD, speech_s=frame / 50)
    await app.live.speech_end()
    await gemini.receive(SPEECH)


def allowed(app) -> list[bool]:
    return [event.fields["allow"] for event in app.of("voice_answer")]


@pytest.mark.parametrize("local", ["yes", "", None])
@pytest.mark.parametrize("words_before_the_end", [True, False])
@pytest.mark.parametrize("first, rest", [("yes", " but wait until tomorrow"), ("可以", "，但是等到明天再发")])
async def test_the_first_words_of_a_longer_sentence_allow_nothing_however_late_the_rest_comes(
        monkeypatch, local, words_before_the_end, first, rest):
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.02)
    app, gemini = await at_a_card(local and first)
    await speak(app, gemini, seconds=1.9)
    if words_before_the_end:
        await gemini.receive(WORDS(first))
    await gemini.receive(calls("intent", {**CARD_YES, "evidence": first}))
    await gemini.receive(DONE)
    if not words_before_the_end:
        await gemini.receive(WORDS(first))
    await asyncio.sleep(0.1)  # longer than the wait for another piece
    await gemini.receive(WORDS(rest))
    await asyncio.sleep(0.05)
    assert allowed(app) == [] and app.of("done") == []
    note = app.of("voice_intent")[-1].fields
    assert not note["done"] and note["note"] == "say yes or no: the question is still open"
    await app.session.close()


@pytest.mark.parametrize("local", [True, False])
@pytest.mark.parametrize("words, seconds", [("yes", 0.6), ("Yes, go ahead.", 1.7), ("可以", 0.6), ("可以，没问题", 1.6)])
async def test_a_plain_yes_allows_the_step_as_soon_as_the_reply_ends(monkeypatch, local, words, seconds):
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.0)
    app, gemini = await at_a_card(words if local else None)
    await speak(app, gemini, seconds)
    await gemini.receive(WORDS(words))
    await gemini.receive(calls("intent", {**CARD_YES, "evidence": words}))
    await gemini.receive(DONE)
    assert allowed(app) == [True]
    await until(app, "done")
    assert app.of("done")[0].fields["steps"] == 1
    await app.session.close()


async def test_after_a_refused_yes_a_plain_one_allows_the_step(monkeypatch):
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.0)
    app, gemini = await at_a_card(None)
    for call_id, seconds, answers in (("c1", 1.9, []), ("c2", 0.6, [True])):
        await speak(app, gemini, seconds)
        await gemini.receive(WORDS("yes"))
        await gemini.receive(calls("intent", {**CARD_YES, "evidence": "yes"}, call_id))
        await gemini.receive(DONE)
        assert allowed(app) == answers
    await app.session.close()


async def test_a_slow_yes_allows_the_step_with_a_voice_that_sends_whole_transcripts():
    app = await asking()
    await app.live.speech_start()
    await app.live.audio(LOUD, speech_s=1.9)
    await app.live.audio(LOUD, speech_s=1.9)
    await app.live.speech_end()
    await app.backend.says(LiveEvent("heard", text="yes"), ear(True, "yes"), LiveEvent("turn_done"))
    assert allowed(app) == [True]
    await app.session.close()


async def test_the_wait_for_missing_words_never_cuts_short_the_wait_for_more_of_them(monkeypatch):
    monkeypatch.setattr(live_gemini, "WORDS_WAIT_S", 0.1)
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.2)
    g, sink = backend()
    await say(g)
    await g.receive(calls("intent", {**CARD_YES, "evidence": "yes"}))
    await g.receive(DONE)
    await asyncio.sleep(0.05)
    await g.receive(WORDS("yes"))
    await asyncio.sleep(0.1)  # the wait for missing words is over, the other one is not
    assert sink.kinds() == ["heard"]
    await g.receive(WORDS(" but wait"))
    await asyncio.sleep(0.3)
    assert sink.kinds() == ["heard", "heard", "call", "turn_done"]


@pytest.mark.parametrize("words, seconds, all_of_it", [
    ("Yes", 0.68, True), ("Allow it", 0.86, True), ("Yes, go ahead", 1.74, True), ("可以", 0.6, True),
    ("可以，没问题", 1.66, True), ("Yes", 1.0, True), ("允许 3", 1.4, True),
    ("Yes", 1.12, False), ("Go ahead", 1.62, False), ("可以", 1.36, False), ("好", 2.4, False), ("", 0.7, False)])
def test_the_length_of_a_plain_yes_and_of_one_with_more_after_it(words, seconds, all_of_it):
    assert accounts_for(words, seconds) is all_of_it


def test_an_unfinished_transcript_allows_nothing_and_goes_on_with_nothing_but_still_denies():
    def said(kind, words, answer=None):
        return Heard(kind=kind, evidence=words, transcript=words, answer=answer)

    at_a_card = State(running=True, card=True, unfinished=True)
    assert decide(said("answer", "yes", "allow"), at_a_card) == (DEFAULT, "unfinished")
    assert decide(said("answer", "no", "deny"), at_a_card) == (ANSWER, "")
    paused = State(running=True, voice_paused=True, unfinished=True)
    assert decide(said("resume", "继续"), paused) == (DEFAULT, "unfinished")
    assert decide(said("resume", "继续"), State(running=True, voice_paused=True)) == (RESUME, "")
