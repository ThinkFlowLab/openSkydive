"""Gemini's transcript comes in pieces with no last-piece marker: a spoken yes counts only when this computer's own
recognizer heard it too and its words fill the time it was spoken for. The real Gemini adapter, a fake socket, no model,
sound or network."""

import asyncio

import pytest

from openskydive_bridge import live_gemini
from openskydive_bridge.arbiter import voice_pause
from openskydive_bridge.languages import language
from openskydive_bridge.live_gemini import GeminiLive
from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import ANSWER_SLOW_EN, ANSWER_SLOW_ZH, UNFINISHED_EN, UNFINISHED_ZH, VOICE_CANNOT_RESUME
from openskydive_bridge.voice_decide import (ANSWER, DEFAULT, RESUME, Heard, State, accounts_for, decide, heard_out,
                                             recognizer_knows)

from .test_live_gemini import DONE, SPEECH, WORDS, Sink, backend, say
from .test_live_gemini import call as calls
from .test_live_voice import SLOW, App, Steerable
from .test_live_voice import ear as said_as
from .test_live_voice_answer import SEND, asking, ear, until
from .test_local_words import FakeSpotter

LOUD = b"\x00\x20" * 320
CARD_YES = {"kind": "answer", "answer": "allow"}


class Offline(GeminiLive):
    async def open(self, instructions, tools, on_event):
        self._instructions, self._tools, self._ws, self._on_event = instructions, tuple(tools), Sink(), on_event
        self._configured = self._state()


async def at_a_card(local: str | None, steps=(SEND,)):
    """A Send card is on screen, and Gemini is the voice. ``local``: what this computer's recognizer hears."""
    app = await asking(steps=steps)
    await app.live._close()
    app.live._spotter = FakeSpotter(local) if local is not None else None
    made = []
    app.live.providers = {"gemini": lambda: made.append(Offline({"GEMINI_API_KEY": "k"})) or made[-1]}
    app.live.provider = "gemini"
    await app.live._connect()
    return app, made[-1]


async def speak(app, gemini, seconds: float):
    await app.live.speech_start()
    await speak_on(app, gemini, seconds)


async def speak_on(app, gemini, seconds: float):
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
    zh, en = (ANSWER_SLOW_ZH, ANSWER_SLOW_EN) if local else (UNFINISHED_ZH, UNFINISHED_EN)  # heard here too: only too long
    why = zh if first == "可以" else en
    assert app.of("voice_intent")[-1].fields["note"] == why and app.of("voice_alert")[-1].fields["text"] == why
    await app.session.close()


@pytest.mark.parametrize("local", ["all of it", "", None])
@pytest.mark.parametrize("first, rest, seconds", [
    ("go ahead", "but not yet", 0.98), ("yes please", "not now", 1.02), ("yes go ahead", "tomorrow", 1.14),
    ("OK", "later", 0.62), ("yes", "but not to Bob", 0.8), ("可以", "吗", 0.8)])
async def test_a_short_rest_allows_nothing_unless_the_recognizer_here_missed_it_too(
        monkeypatch, local, first, rest, seconds):
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.0)
    assert accounts_for(first, seconds)  # its length alone does not tell
    app, gemini = await at_a_card(f"{first} {rest}" if local else local)
    await speak(app, gemini, seconds)
    await gemini.receive(WORDS(first))
    await gemini.receive(calls("intent", {**CARD_YES, "evidence": first}))
    await gemini.receive(DONE)
    assert allowed(app) == [] and app.of("done") == []
    assert app.of("voice_alert")[-1].fields["text"] in (UNFINISHED_EN, UNFINISHED_ZH)
    assert app.session._open_question() is not None  # the card and its buttons are still there
    await app.session.close()


async def test_a_continue_that_this_computer_did_not_hear_keeps_the_task_paused_and_says_why(monkeypatch):
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.0)
    agent = Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW)
    app = App(agent, spotter=FakeSpotter(""))
    made = []
    app.live.providers = {"gemini": lambda: made.append(Offline({"GEMINI_API_KEY": "k"})) or made[-1]}
    await app.voice_on(voice_provider="gemini")
    await app.start()
    app.session._arbiter.signal(voice_pause(), running=True)
    for call_id, local, paused in (("c1", "", True), ("c2", "continue", False)):
        app.live._spotter = FakeSpotter(local)
        await app.live.speech_start()
        await app.live._connect()
        await speak_on(app, made[-1], 0.6)
        await made[-1].receive(WORDS("Continue."))
        await made[-1].receive(calls("intent", {"kind": "resume", "evidence": "Continue."}, call_id))
        await made[-1].receive(DONE)
        assert app.session._arbiter.paused is paused
        assert [event.fields["text"] for event in app.of("voice_alert")] == [UNFINISHED_EN]
    await app.session.close()


@pytest.mark.parametrize("words, local, seconds", [
    ("Yes.", "YES", 0.68), ("Yes, go ahead.", "YES GO AHEAD", 1.54), ("Einverstanden.", "EINVERSTANDEN", 1.06),
    ("可以。", "可以", 0.48), ("可以，没问题。", "可以没问题", 1.6)])
async def test_a_plain_yes_allows_the_step_as_soon_as_the_reply_ends(monkeypatch, local, words, seconds):
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.0)
    app, gemini = await at_a_card(local)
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
    app, gemini = await at_a_card("yes")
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
    ("Yes", 0.68, True), ("Yes", 0.8, True), ("Go ahead", 0.74, True), ("Einverstanden", 1.2, True), ("Yes, go ahead", 1.54, True),
    ("It’s fine", 1.0, True), ("可以", 0.48, True), ("可以，没问题", 1.6, True), ("允许 3", 1.05, True),
    ("Yes", 1.12, False), ("Go ahead", 1.1, False), ("Yes please", 1.2, False), ("Yes go ahead", 1.38, False),
    ("It’s fine", 1.2, False), ("可以", 1.04, False), ("可以没问题", 1.6, False), ("好", 2.4, False), ("", 0.7, False)])
def test_the_length_of_a_plain_yes_and_of_one_with_more_after_it(words, seconds, all_of_it):
    assert accounts_for(words, seconds) is all_of_it


def test_nothing_heard_here_is_no_second_hearing():
    assert heard_out("Yes", "YES", 0.6, kanji=False)
    assert not heard_out("Yes", " ", 0.6, kanji=False)
    assert not heard_out("Yes", "YES", 1.9, kanji=False)


@pytest.mark.parametrize("words", ["Yes, go ahead.", "OK", "All right, do it.", "Keep going.", "可以", "OK，可以", "Continue."])
def test_the_recognizer_here_knows_chinese_and_english(words):
    assert recognizer_knows(words, kanji=False)


@pytest.mark.parametrize("words", ["Sí.", "Vale.", "Sí, OK", "D’accord.", "Ja, bitte.", "はい。", "はい、OK", "네.", "네, 좋아요.", "可以です"])
def test_it_knows_no_other_language(words):
    assert not recognizer_knows(words, kanji=False)


def test_with_my_language_japanese_only_english_is_left_to_the_recognizer_here():
    assert recognizer_knows("OK", kanji=True) and recognizer_knows("Yes, go ahead.", kanji=True)
    assert not recognizer_knows("了解", kanji=True) and not recognizer_knows("はい", kanji=True)


OTHER_LANGUAGES = [("es", "Sí", "pero espera a mañana", 0.4), ("fr", "D'accord", "mais pas à Paul", 0.7),
                   ("ja", "どうぞ", "あしたにしてください", 0.5), ("ko", "네", "내일까지 기다려요", 0.3)]


@pytest.mark.parametrize("picked", [True, False], ids=["my language", "automatic"])
@pytest.mark.parametrize("tag, yes, rest, seconds", OTHER_LANGUAGES)
async def test_a_yes_in_another_language_counts_though_the_recognizer_here_writes_nothing(
        monkeypatch, picked, tag, yes, rest, seconds):
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.0)
    app, gemini = await at_a_card("")
    app.live.language = language(tag) if picked else None
    await speak(app, gemini, seconds)
    await gemini.receive(WORDS(yes))
    await gemini.receive(calls("intent", {**CARD_YES, "evidence": yes}))
    await gemini.receive(DONE)
    assert allowed(app) == [True]
    await app.session.close()


@pytest.mark.parametrize("picked", [True, False], ids=["my language", "automatic"])
@pytest.mark.parametrize("tag, yes, rest, seconds", OTHER_LANGUAGES)
async def test_the_first_words_of_a_longer_sentence_in_another_language_allow_nothing(
        monkeypatch, picked, tag, yes, rest, seconds):
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.02)
    app, gemini = await at_a_card("")
    app.live.language = language(tag) if picked else None
    await speak(app, gemini, seconds + 1.2)
    await gemini.receive(WORDS(yes))
    await gemini.receive(calls("intent", {**CARD_YES, "evidence": yes}))
    await gemini.receive(DONE)
    await asyncio.sleep(0.1)
    await gemini.receive(WORDS(f" {rest}"))
    await asyncio.sleep(0.02)
    assert allowed(app) == [] and app.of("done") == []
    assert app.of("voice_alert")[-1].fields["text"] == UNFINISHED_EN  # never in Chinese to a Japanese or Korean speaker
    await app.session.close()


@pytest.mark.parametrize("yes", ["了解", "許可", "承認"])
@pytest.mark.parametrize("tag, counts", [("ja", True), ("zh-CN", False), (None, False)], ids=["japanese", "chinese", "automatic"])
async def test_a_yes_in_kanji_alone_is_japanese_when_that_is_my_language(monkeypatch, yes, tag, counts):
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.0)
    app, gemini = await at_a_card("")
    app.live.language = language(tag)
    await speak(app, gemini, 0.6)
    await gemini.receive(WORDS(yes))
    await gemini.receive(calls("intent", {**CARD_YES, "evidence": yes}))
    await gemini.receive(DONE)
    assert allowed(app) == ([True] if counts else [])
    assert [event.fields["text"] for event in app.of("voice_alert")] == ([] if counts else [UNFINISHED_ZH])
    await app.session.close()


async def test_a_japanese_speaker_is_not_told_in_chinese_why_a_yes_in_kanji_did_not_count(monkeypatch):
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.0)
    app, gemini = await at_a_card("")
    app.live.language = language("ja")
    await speak(app, gemini, 2.0)  # more was said than these words
    await gemini.receive(WORDS("了解"))
    await gemini.receive(calls("intent", {**CARD_YES, "evidence": "了解"}))
    await gemini.receive(DONE)
    assert allowed(app) == []
    assert [event.fields["text"] for event in app.of("voice_alert")] == [UNFINISHED_EN]
    await app.session.close()


async def test_another_reading_of_the_recognizer_here_still_refuses_a_yes_in_another_language(monkeypatch):
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.0)
    app, gemini = await at_a_card("SEE BUT WAIT")
    await speak(app, gemini, 0.4)
    await gemini.receive(WORDS("Sí"))
    await gemini.receive(calls("intent", {**CARD_YES, "evidence": "Sí"}))
    await gemini.receive(DONE)
    assert allowed(app) == []
    await app.session.close()


def test_an_unfinished_transcript_allows_nothing_and_goes_on_with_nothing_but_still_denies():
    def said(kind, words, answer=None):
        return Heard(kind=kind, evidence=words, transcript=words, answer=answer)

    at_a_card = State(running=True, card=True, unfinished=True)
    assert decide(said("answer", "yes", "allow"), at_a_card) == (DEFAULT, "unfinished")
    assert decide(said("answer", "no", "deny"), at_a_card) == (ANSWER, "")
    paused = State(running=True, voice_paused=True, unfinished=True)
    assert decide(said("resume", "继续"), paused) == (DEFAULT, "unfinished")
    assert decide(said("resume", "继续"), State(running=True, voice_paused=True)) == (RESUME, "")


async def test_a_yes_to_a_card_that_was_clicked_meanwhile_is_told_that_no_question_is_open(monkeypatch):
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.0)
    app, gemini = await at_a_card("yes", steps=(SEND, ("Reading", "app.read()")))
    app.session._agent._step_delay = SLOW  # the task still runs when the yes is decided
    await app.live.speech_start()
    card = app.of("confirm")[-1].fields
    await app.send("answer", task=card["task"], id=card["id"], allow=True)
    await speak_on(app, gemini, 0.6)
    await gemini.receive(WORDS("yes"))
    await gemini.receive(calls("intent", {**CARD_YES, "evidence": "yes"}))
    await gemini.receive(DONE)
    assert allowed(app) == [] and app.of("voice_intent")[-1].fields["note"] == "no question is open"
    await app.session.close()


async def test_a_continue_after_the_pause_button_is_told_that_voice_cannot_undo_it():
    app = App(Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW))
    await app.voice_on()
    await app.start()
    await app.send("pause", task="t1")
    await app.speak("continue")
    await app.backend.says(said_as("resume", "continue"), LiveEvent("turn_done"))
    assert app.session._arbiter.paused
    assert app.of("voice_intent")[-1].fields["note"] == VOICE_CANNOT_RESUME
    await app.session.close()
