"""An answer said while the app reads its question out (the user's decision, 2026-12-26): a short "同意" counts at once, but for
a question that may be about paying, sending or deleting. A hum, a cough, the app's own voice and unclear talk allow nothing.
Every answer that does not count is told at once. Made-up sentences, synthetic sound, a scripted voice: no recording."""
import asyncio

import pytest

from openskydive_bridge.fake_agent import FakeAgent
from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import (AFTER_READING, ANSWER_AGAIN, ANSWER_AGAIN_ZH, NO_REPLY_EN, NOT_ANSWERED, SAME_AS_READ, SAY_QUESTION, TOO_BRIEF, TOO_QUIET_EN,
                                           UNFINISHED_EN)
from openskydive_bridge.protocol import Event
from openskydive_bridge.speech_detect import SpeechDetector
from openskydive_bridge.voice_decide import TOO_SOON

from .test_live_voice import App, ear, silence, tone
from .test_live_voice_answer import SEND, FakeQwen, Overlay, until

READ_OUT = "请允许在记事本中点击新建"
LOUD = b"\x00\x10" * 24000  # 1 s of the app's voice


class Reads(FakeQwen):
    async def say(self, text):
        self.sent.append(("say", text))


class Here:
    """This computer's recognizer: the test says what it hears, and when it finds the app's words in the app's audio."""

    def __init__(self):
        self.words, self.pieces = "", []

    def begin(self):
        pass

    def accept(self, _pcm):
        return self.words

    def finish(self):
        return self.words

    def timed(self, _pcm, _rate):
        return self.pieces


async def read_out(grave=False, seconds=4, text=READ_OUT, pieces=(), said=None):
    """A step's question is on screen, and the app is reading it out."""
    here = Here()
    app = App(FakeAgent([SEND]), backend=Reads, spotter=here, detector=SpeechDetector())
    app.live.providers = {"qwen": app.live._factory}
    app.overlay = Overlay(app)
    await app.send("set_live_voice", on=True, voice_provider="qwen", voice_answers=True)
    await app.live._loading
    for _ in range(100):
        await app.live.listen(silence(20))
    await app.start()
    await until(app, "confirm")
    app.session._asked_grave = grave
    await app.live._connect()
    here.pieces = list(pieces)
    app.live.say(SAY_QUESTION, text, "打开记事本", app.session._confirmations.pending("c1"))
    await app.live._saying
    written = text if said is None else said
    await app.backend.says(*([LiveEvent("said", text=written)] if written else []), *[LiveEvent("audio", data=LOUD)] * seconds)
    assert not seconds or app.live._heard_of.reads_card
    return app, here


async def says(app, here, words, *calls, ms=300, amplitude=8000, cloud=None, ends=True):
    here.words = words
    for data in (tone(ms, amplitude), silence(600)):
        for i in range(0, len(data), 640):
            await app.live.listen(data[i:i + 640])
    if app.live._pending and app.live._pending[0].reads_card:
        await app.backend.says(LiveEvent("turn_done"))  # the reply that was spoken over
    heard = words if cloud is None else cloud
    await app.backend.says(*([LiveEvent("heard", text=heard)] if heard else []), *calls, *([LiveEvent("turn_done")] if ends else []))


def answered(app):
    return [e.fields["allow"] for e in app.of("voice_answer")]


def alerts(app):
    return [getattr(e.fields["text"], "code", e.fields["text"]) for e in app.of("voice_alert")]


def allow(words):
    return ear("answer", words, answer="allow")


@pytest.mark.parametrize("words", ["同意", "批准", "可以", "yes", "好", "好的", "ok"])
async def test_a_short_yes_over_the_question_being_read_out_counts_at_once(words):
    app, here = await read_out()
    await says(app, here, words, allow(words))
    assert answered(app) == [True] and not alerts(app)
    await until(app, "done")
    assert app.of("done")[0].fields["steps"] == 1
    await app.session.close()


@pytest.mark.parametrize("ms", [300, 900])
async def test_paying_sending_and_deleting_wait_until_the_question_was_read_out(ms):
    app, here = await read_out(grave=True)
    await says(app, here, "同意", allow("同意"), ms=ms)
    assert not answered(app) and app.session._open_question() is not None
    assert alerts(app) == [AFTER_READING.code]
    app.live._overlap.until = 0.0  # the app is silent now
    await says(app, here, "同意", allow("同意"), ms=ms)
    assert answered(app) == [True]
    await app.session.close()


async def test_a_yes_to_such_a_question_before_its_first_word_is_heard_waits_too():
    app, here = await read_out(grave=True, seconds=0)
    await says(app, here, "同意", allow("同意"), ms=700)
    assert not answered(app) and app.session._open_question() is not None
    assert alerts(app) == [AFTER_READING.code]
    await app.session.close()


async def test_a_question_nobody_judged_counts_as_one_of_them():
    app, here = await read_out(grave=True)
    seen = []
    send = app.session._to_the_app(seen.append)
    for fields, grave in (({}, True), ({"grave": True}, True), ({"grave": None}, True), ({"grave": False}, False)):
        send(Event("confirm", {"task": "t1", "id": "c1", "question": "Go on?", **fields}))
        assert app.session._voice_hands().grave() is grave
        assert "grave" not in seen[-1].fields  # the app is not told: it is no part of the protocol
    await app.session.close()


# Even when the voice model calls them a yes.
@pytest.mark.parametrize("here_, cloud", [
    ("嗯", "嗯"), ("嗯嗯", "嗯嗯"), ("", "嗯"), ("", "同意"), ("mm-hmm", "mm-hmm"), ("哦", "哦"), ("嗯", "嗯，可以"), ("文", "同意"),
    ("不同意", "同意"), ("同意", "同意吗？"), ("同意", "")])
async def test_a_hum_a_cough_and_unclear_sounds_allow_nothing(here_, cloud):
    app, here = await read_out()
    await says(app, here, here_, allow(cloud or "同意"), cloud=cloud)
    assert not answered(app) and app.session._open_question() is not None
    assert len(alerts(app)) == 1
    await app.session.close()


async def test_a_hum_the_model_calls_one_changes_nothing_and_says_nothing():
    app, here = await read_out()
    cuts = len(app.of("voice_cut"))
    await says(app, here, "嗯", ear("ack", "嗯"))
    assert not answered(app) and not alerts(app) and len(app.of("voice_cut")) == cuts  # the reading goes on
    await app.session.close()


@pytest.mark.parametrize("grave", [True, False])
@pytest.mark.parametrize("words", ["不要", "拒绝"])
async def test_a_no_counts_at_once_whatever_the_question(grave, words):
    app, here = await read_out(grave=grave)
    await says(app, here, words, ear("answer", words, answer="deny"))
    assert answered(app) == [False]
    await app.session.close()


@pytest.mark.parametrize("grave", [True, False])
async def test_a_stop_over_the_question_pauses_before_any_model_hears_it(grave):
    app, here = await read_out(grave=grave)
    here.words = "停"
    for data in (tone(300, 8000),):
        for i in range(0, len(data), 640):
            await app.live.listen(data[i:i + 640])
    assert app.session._arbiter.paused and not answered(app)
    await app.session.close()


# --- the app's own voice, or the user's same word -----------------------------------------------------------------------------
SAID_AT = [("请", 0.3), ("允", 0.45), ("许", 0.6), ("在", 0.9)]


async def over_the_same_word(began_after, pieces=SAID_AT, words="允许", local="允许", grave=False, text=READ_OUT, seconds=4):
    """The user, or an echo, says a word of the question ``began_after`` seconds after the reading began to be heard."""
    app, here = await read_out(grave=grave, pieces=pieces, text=text, seconds=seconds)
    began = app.live._played[app.live._heard_of.n].parts[0][1]
    clock = app.live._clock
    shift = began + began_after - clock()
    app.live._clock = lambda: clock() + shift
    await says(app, here, local, allow(words), cloud=words)
    return app


async def test_the_user_s_yes_counts_though_the_question_has_the_same_word():
    app = await over_the_same_word(1.8)
    assert answered(app) == [True] and not alerts(app)
    await app.session.close()


@pytest.mark.parametrize("why, options", [
    ("as the app says it", {"began_after": 0.5}), ("by slow speakers", {"began_after": 1.3}),
    ("not found in the audio", {"began_after": 1.8, "pieces": []}),
    ("found once of twice", {"began_after": 1.8, "text": "请允许，点允许按钮"}),
    ("said again just now", {"began_after": 3.2, "text": "请允许，点允许按钮", "pieces": [*SAID_AT, ("允", 2.8), ("许", 3.0)]}),
    ("too long to look through", {"began_after": 1.8, "seconds": 10}),
    ("a question to be read out first", {"began_after": 1.8, "grave": True})])
async def test_the_app_s_own_word_coming_back_allows_nothing_and_is_told(why, options):
    app = await over_the_same_word(**options)
    assert not answered(app), why
    assert alerts(app) == [SAME_AS_READ.code]
    await app.session.close()


# --- the app's own voice before its transcript is there ------------------------------------------------------------------------
async def read_as(said, pieces, text=READ_OUT, words="允许", began_after=0.5, grave=False, whole=True):
    """The app reads ``text`` out; ``said`` is what its transcript has when the word comes back."""
    app, here = await read_out(grave=grave, pieces=pieces, text=text, said=said)
    reading = app.live._played[app.live._heard_of.n]
    reading.whole = whole
    clock = app.live._clock
    shift = reading.parts[0][1] + began_after - clock()
    app.live._clock = lambda: clock() + shift
    await says(app, here, words, allow(words))
    return app


@pytest.mark.parametrize("said, why", [("", "late"), ("请", "not all there"), ("点新建前要问您", "written otherwise")])
async def test_the_app_s_own_yes_comes_back_before_its_transcript_and_allows_nothing(said, why):
    app = await read_as(said, SAID_AT)
    assert not answered(app) and alerts(app) == [SAME_AS_READ.code], why
    await app.session.close()


# The voice said the question in other words than it was given, so neither its text nor its transcript has the word yet.
@pytest.mark.parametrize("said", ["", "请您"])
@pytest.mark.parametrize("pieces, whole, counts", [
    (SAID_AT, True, False), ([], True, False), (SAID_AT, False, False), ([("请", 0.3), ("您", 0.5), ("看", 0.9)], True, True)])
async def test_a_question_said_in_other_words_is_looked_for_in_its_audio(said, pieces, whole, counts):
    app = await read_as(said, pieces, text="Click New in Notepad?", whole=whole)
    assert answered(app) == [True] * counts and alerts(app) == ([] if counts else [SAME_AS_READ.code])
    await app.session.close()


async def test_the_user_s_yes_counts_at_once_while_the_transcript_is_still_coming():
    app = await read_as("请", [], words="同意")
    assert answered(app) == [True] and not alerts(app)
    await app.session.close()


async def test_a_no_waits_for_no_transcript():
    app, here = await read_out(said="")
    await says(app, here, "不要", ear("answer", "不要", answer="deny"))
    assert answered(app) == [False]
    await app.session.close()


async def test_an_echo_after_the_speaker_was_away_allows_nothing():
    app, here = await read_out(pieces=SAID_AT)
    clock = app.live._clock
    app.live._no_device_since = clock()
    app.live._clock = lambda: clock() + 2.0  # no speaker for 2 s: every word is heard that much later than it was sent for
    app.live.feed(silence(20))  # it is back
    await asyncio.sleep(0.01)
    await says(app, here, "允许", allow("允许"))
    assert not answered(app) and alerts(app) == [SAME_AS_READ.code]
    await app.session.close()


async def test_a_no_said_while_the_app_s_audio_is_looked_through_wins():
    app, here = await read_out(pieces=SAID_AT)
    began = app.live._played[app.live._heard_of.n].parts[0][1]
    clock = app.live._clock
    shift = began + 1.8 - clock()
    app.live._clock = lambda: clock() + shift
    loop = asyncio.get_running_loop()

    def timed(_pcm, _rate):
        asyncio.run_coroutine_threadsafe(app.live.speech_start(), loop).result(2)  # the user speaks again
        return SAID_AT

    here.timed = timed
    await says(app, here, "允许", allow("允许"))
    assert not answered(app)
    await app.session.close()


# --- why an answer did not count ----------------------------------------------------------------------------------------------
async def quiet_now(app):
    app.live._overlap.until = 0.0
    await app.backend.says(LiveEvent("turn_done"))


# At a harmless question a yes needs to be as loud as any request (-34 dBFS), and its length says nothing. -30 dBFS here.
@pytest.mark.parametrize("grave, amplitude, code", [(False, 1500, None), (True, 1500, TOO_QUIET_EN.code), (False, 800, TOO_QUIET_EN.code)])
async def test_how_loud_a_yes_must_be_depends_on_the_question(grave, amplitude, code):
    app, here = await read_out(grave=grave)
    await quiet_now(app)
    await says(app, here, "yes", allow("yes"), ms=400, amplitude=amplitude)
    assert answered(app) == ([] if code else [True]) and alerts(app) == ([code] if code else [])
    await app.session.close()


@pytest.mark.parametrize("grave, here_, counts", [(False, "同", True), (True, "同", False), (False, "", False), (False, "同意等一下", False)])
async def test_a_yes_drawn_out_counts_at_a_harmless_question_if_this_computer_heard_no_more(grave, here_, counts):
    app, here = await read_out(grave=grave)
    await quiet_now(app)
    type(app.backend).transcript_in_pieces = True
    try:
        await says(app, here, here_, allow("同意"), ms=1500, cloud="同意")
    finally:
        del type(app.backend).transcript_in_pieces
    assert answered(app) == [True] * counts and alerts(app) == ([] if counts else [UNFINISHED_EN.code])
    await app.session.close()


async def test_a_hum_drawn_out_allows_nothing_at_a_harmless_question():
    app, here = await read_out()
    await quiet_now(app)
    type(app.backend).transcript_in_pieces = True
    try:
        await says(app, here, "嗯", allow("嗯"), ms=1500)
    finally:
        del type(app.backend).transcript_in_pieces
    assert answered(app) == []
    await app.session.close()


async def test_a_harmless_question_does_not_make_it_easier_to_go_on_after_a_pause():
    app, here = await read_out()
    await quiet_now(app)
    assert app.live._hands.pause()
    await says(app, here, "继续", ear("resume", "继续"), ms=700, amplitude=1500)  # -30 dBFS
    assert app.session._arbiter.paused
    await says(app, here, "继续", ear("resume", "继续"), ms=700)
    assert not app.session._arbiter.paused
    await app.session.close()


async def test_too_short_a_word_is_told_as_too_short():
    app, here = await read_out()
    await says(app, here, "嗯", allow("嗯"))
    assert alerts(app) == [TOO_BRIEF.code]
    await app.session.close()


@pytest.mark.parametrize("lost, grave, first", [("那个", False, [True]), ("那个", True, []), ("不要", False, [])])
async def test_a_word_lost_at_a_harmless_question_holds_back_no_yes_unless_it_was_a_no(lost, grave, first):
    app, here = await read_out(grave=grave)
    await quiet_now(app)
    app.live._reply_timeout_s = 0.02
    await says(app, here, lost, cloud="", ms=700, ends=False)
    async with asyncio.timeout(3):
        while app.live._pending:
            await asyncio.sleep(0.005)
    app.live._reply_timeout_s = 8.0
    await says(app, here, "同意", allow("同意"), ms=700)
    assert answered(app) == first
    await app.session.close()


@pytest.mark.parametrize("kind", ["unclear", "chat", "resume", None])
async def test_words_that_the_model_took_for_no_answer_are_told(kind):
    app, here = await read_out()
    await quiet_now(app)
    await says(app, here, "go for that", *([ear(kind, "go for that")] if kind else []), ms=900)
    assert not answered(app) and alerts(app) == [ANSWER_AGAIN.code]
    await app.session.close()


# What the model calls a mere sound of listening ("ack") though the words are a plain yes or no. A no is taken as one: it lets
# nothing happen. A yes is never taken on the app's own reading of it, but the bar says so.
@pytest.mark.parametrize("reading", [True, False])
@pytest.mark.parametrize("grave", [True, False])
@pytest.mark.parametrize("words, chinese", [("ok", False), ("yes", False), ("好的", True), ("同意", True)])
async def test_a_yes_that_the_model_calls_a_sound_allows_nothing_and_is_told(words, chinese, grave, reading):
    app, here = await read_out(grave=grave)
    if not reading:
        await quiet_now(app)
    await says(app, here, words, ear("ack", words), ms=900)
    code, zh = (AFTER_READING, NOT_ANSWERED[TOO_SOON][1]) if reading and grave else (ANSWER_AGAIN, ANSWER_AGAIN_ZH)
    assert not answered(app) and app.session._open_question() is not None and alerts(app) == [code.code]
    assert app.of("voice_alert")[0].fields["text"] == (zh if chinese else code)
    await quiet_now(app)
    await says(app, here, words, allow(words), ms=900)
    assert answered(app) == [True]
    await app.session.close()


@pytest.mark.parametrize("ms", [300, 900])
@pytest.mark.parametrize("reading", [True, False])
@pytest.mark.parametrize("grave", [True, False])
@pytest.mark.parametrize("words", ["不要", "不行", "no", "don't"])
async def test_a_no_that_the_model_calls_a_sound_is_a_no(words, grave, reading, ms):
    app, here = await read_out(grave=grave)
    if not reading:
        await quiet_now(app)
    await says(app, here, words, ear("ack", words), ms=ms)
    assert answered(app) == [False] and not alerts(app)
    await app.session.close()


@pytest.mark.parametrize("words", ["ok", "好的"])
async def test_a_short_yes_over_the_reading_that_the_model_calls_a_sound_is_told(words):
    app, here = await read_out()
    await says(app, here, words, ear("ack", words))
    assert not answered(app) and alerts(app) == [ANSWER_AGAIN.code]
    await app.session.close()


async def test_a_yes_called_a_sound_is_told_also_when_the_model_says_something():
    app, here = await read_out()
    await quiet_now(app)
    await says(app, here, "好的", ear("ack", "好的"), LiveEvent("said", text="嗯。"), LiveEvent("audio", data=LOUD), ms=900)
    assert not answered(app) and alerts(app) == [ANSWER_AGAIN.code]
    await app.session.close()


@pytest.mark.parametrize("here_, cloud", [("no way", "no"), ("不要停下来", "不要"), ("不要", "")])
async def test_a_no_called_a_sound_that_this_computer_heard_otherwise_answers_nothing_and_is_told(here_, cloud):
    app, here = await read_out()
    await quiet_now(app)
    await says(app, here, here_, ear("ack", cloud), ms=900, cloud=cloud)
    assert not answered(app) and alerts(app) == [UNFINISHED_EN.code]
    await app.session.close()


@pytest.mark.parametrize("words", ["嗯", "mm-hmm", "哦", "知道了", "I see", "嗯，不要紧"])
@pytest.mark.parametrize("grave", [True, False])
async def test_any_other_sound_of_listening_says_nothing(words, grave):
    app, here = await read_out(grave=grave)
    await quiet_now(app)
    await says(app, here, words, ear("ack", words), ms=900)
    assert not answered(app) and not alerts(app)
    await app.session.close()


async def test_words_that_only_this_computer_heard_are_told():
    app, here = await read_out()
    await quiet_now(app)
    await says(app, here, "同意", cloud="", ms=900)
    assert not answered(app) and alerts(app) == [ANSWER_AGAIN.code]
    await app.session.close()


async def test_no_reply_at_a_question_is_told_with_no_words_known():
    app, here = await read_out()
    await quiet_now(app)
    app.live._reply_timeout_s = 0.02
    await says(app, here, "", cloud="", ms=900, ends=False)
    async with asyncio.timeout(3):
        while app.live._pending:
            await asyncio.sleep(0.005)
    assert alerts(app) == [NO_REPLY_EN.code]
    await app.session.close()


async def test_a_yes_said_again_after_a_lost_one_counts_though_its_end_was_not_written_down():
    app, here = await read_out()
    await quiet_now(app)
    app.live._reply_timeout_s = 0.02
    await says(app, here, "同", cloud="", ms=700, ends=False)
    async with asyncio.timeout(3):
        while app.live._pending:
            await asyncio.sleep(0.005)
    app.live._reply_timeout_s = 8.0
    await says(app, here, "同意", allow("同意"), ms=700)
    assert answered(app) == [True]
    await app.session.close()
