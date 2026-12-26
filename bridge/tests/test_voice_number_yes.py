"""The yes to a number read back counts under the conditions of a yes to a step: loud enough, whole, and heard the same
here. It ends no pause but the one the question made, and a hold, a stop or a no after the question ends the offer."""

import asyncio

import pytest

from openskydive_bridge import live_gemini
from openskydive_bridge.arbiter import user_input
from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import (AS_ONE_EN, TOO_QUIET_EN, TOO_QUIET_ZH, UNDELIVERED_EN, UNDELIVERED_ZH, UNFINISHED_EN,
                                           UNFINISHED_ZH)
from openskydive_bridge.voice_numbers import ask_both, ask_whole, corrects_number, read_back

from .test_live_gemini import DONE, WORDS
from .test_live_gemini import call as calls
from .test_live_voice import SLOW, App, Steerable, call, ear
from .test_live_voice_answer import FakeQwen, asking
from .test_live_voice_clarify import Responds
from .test_live_voice_numbers import PAY, asked, once
from .test_local_words import FakeSpotter
from .test_voice_queue_order import OneByOne, until
from .test_voice_undelivered import Refusing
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


class Transcribes(Responds):
    """As Qwen and GPT Realtime: the whole transcript of a sentence comes once, after its end."""

    transcribes_committed_audio_only = True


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
    if calls:  # another number gets a yes of its own
        assert agent.steered == []
        await app.backend.says(LiveEvent("turn_done"))  # the question, said aloud
        await says(app, "yes", "yes")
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
    assert agent.steered == [] and holder(app) == "user_input"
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


# --- something else instead of an answer ------------------------------------------------------------------------------
@pytest.mark.parametrize("refused_yes", [False, True])
@pytest.mark.parametrize("words", ["use the blue one", "and tell her thanks", "用那一个蓝色的"])
async def test_a_change_with_no_number_is_not_sent_and_the_bar_says_so(words, refused_yes):
    app, agent = await asked()
    if refused_yes:
        await says(app, "yes", "yes", ear("ack", "yes"), loud=False)
    await says(app, words, words, ear("change", words))
    # Alone, "not her" would go to a task that knows of no payment. Said again, it is a change like any other.
    assert agent.steered == [] and PAY in alert(app) and words in alert(app) and holder(app) == "voice"
    await says(app, "continue", "continue", ear("resume", "continue"))
    assert holder(app) == "voice"
    await says(app, words, words, ear("change", words))
    assert len(agent.steered) == 1 and agent.steered[0].endswith(words) and "1500" not in agent.steered[0]
    await app.session.close()


@pytest.mark.parametrize("refused_yes", [None, [], [ear("ack", "yes")]], ids=["no yes", "no call for it", "ack"])
async def test_another_request_waits_alone_behind_the_task(refused_yes):
    app, agent = await asked()
    if refused_yes is not None:
        await says(app, "yes", "yes", *refused_yes, loud=False)
    await says(app, "open notes", "open notes", ear("request", "open notes"))
    assert agent.steered == [] and app.live._queued == ["open notes"] and PAY in alert(app)
    await says(app, "continue", "continue", ear("resume", "continue"))
    assert holder(app) is None and agent.steered == []
    await app.session.close()


@pytest.mark.parametrize("refused_yes", [False, True])
async def test_with_nothing_running_another_request_starts_alone(refused_yes):
    app = await asked_with_nothing_running()
    if refused_yes:
        await says(app, "yes", "yes", ear("ack", "yes"), loud=False)
    await says(app, "open notes", "open notes", ear("request", "open notes"))
    assert [e.fields["text"] for e in app.of("voice_request")] == ["open notes"]
    assert alert(app) == f"Not sent: \u201c{PAY}\u201d."
    await app.session.close()


async def test_a_change_the_task_does_not_take_is_told_as_that():
    app = App(Refusing([("Reading", "app.read()")] * 3, step_delay=SLOW), backend=Responds)
    await app.voice_on()
    await app.start()
    await app.speak()
    await app.backend.says(once(PAY), call("steer", text=PAY), LiveEvent("turn_done"), LiveEvent("turn_done"))
    await says(app, "no", "no", ear("ack", "no"))
    await says(app, "use the blue one", "use the blue one", ear("change", "use the blue one"))
    assert alert(app).startswith(UNDELIVERED_EN[:-1]) and holder(app) == "voice"
    await says(app, "continue", "continue", ear("resume", "continue"))
    assert holder(app) == "voice"
    await app.session.close()


async def test_the_words_not_sent_are_said_in_their_language():
    app = App(backend=Responds)
    await app.voice_on()
    await app.speak()
    await app.backend.says(once("给安娜转账1500"), call("start_task", text="给安娜转账1500"), LiveEvent("turn_done"),
                           LiveEvent("turn_done"))
    await says(app, "打开备忘录", "打开备忘录", ear("request", "打开备忘录"))
    assert alert(app) == "没有发送：“给安娜转账1500”。"
    await app.session.close()


async def test_a_corrected_number_is_asked_about_with_the_first_words():
    app = await asked_with_nothing_running()
    await says(app, "no, 1900", "no 1900", ear("request", "no, 1900"))
    assert app.of("voice_request") == [] and alert(app) == ask_both(f"{PAY}, no, 1900", False)
    await app.backend.says(LiveEvent("turn_done"))  # the question, said aloud
    await says(app, "yes", "yes")
    assert [e.fields["text"] for e in app.of("voice_request")] == [AS_ONE_EN.format(words=f"{PAY}, no, 1900")]
    await app.session.close()


@pytest.mark.parametrize("words, number", [
    ("no, 1900", True), ("对，五十", True), ("no 50", True), ("NO NINETEEN HUNDRED", True), ("no, fifty", True), ("$5", True),
    ("不对，五元", True), ("一百", True), ("-20", True),
    ("use the blue one", False), ("and tell her thanks", False), ("open notes", False), ("open page 2", False), ("-5", False),
    ("用那一个", False), ("那一行", False), ("打开百度", False), ("十分感谢", False), ("万一他不在", False), ("千万别发", False),
    ("", False)])
def test_what_says_another_number(words, number):
    assert corrects_number(words) is number


# --- a yes that waits for the end of its reply, and a request taken back -----------------------------------------------
ALLOW = ear("answer", "yes", answer="allow")


@pytest.mark.parametrize("yes", [ALLOW, ear("resume", "yes")], ids=["answer", "resume"])
async def test_a_yes_that_was_carried_out_is_not_asked_for_again_when_you_speak_on(yes):
    agent = Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW)
    app = App(agent, backend=Transcribes)
    await app.voice_on()
    await app.start()
    await app.speak()
    await app.backend.says(once(PAY), call("steer", text=PAY), LiveEvent("turn_done"), LiveEvent("turn_done"))
    app.live._spotter = FakeSpotter("yes")
    await speak_without_a_reply(app)
    await app.backend.says(LiveEvent("heard", text="yes"))
    assert len(agent.steered) == 1 and holder(app) is None
    told = len(app.of("voice_alert"))
    await app.backend.says(yes)
    app.live._spotter = FakeSpotter("thanks a lot for that")
    await app.live.speech_start()
    await app.backend.says(LiveEvent("turn_done"))
    assert len(app.of("voice_alert")) == told and len(agent.steered) == 1
    await app.session.close()


async def a_yes_whose_reply_never_ends(yes):
    app, agent = await asked()
    app.live._reply_timeout_s = 0.02
    app.live._spotter = FakeSpotter("yes")
    await speak_without_a_reply(app)
    await app.backend.says(LiveEvent("heard", text="yes"), yes)
    await asyncio.sleep(0.1)
    return app, agent


async def test_a_yes_that_the_person_is_asked_to_say_again_was_not_sent():
    app, agent = await a_yes_whose_reply_never_ends(ear("resume", "yes"))
    assert agent.steered == [] and holder(app) == "voice" and alert(app) == UNFINISHED_EN
    await says(app, "yes", "yes", ear("resume", "yes"))
    assert len(agent.steered) == 1 and holder(app) is None
    await app.session.close()


async def test_a_yes_that_was_sent_is_not_asked_for_again_though_its_reply_never_ended():
    app, agent = await a_yes_whose_reply_never_ends(ALLOW)
    assert len(agent.steered) == 1 and holder(app) is None
    assert [e.fields["text"] for e in app.of("voice_alert")] == [read_back(PAY)]
    await app.session.close()


@pytest.mark.parametrize("words, go_on", [("never mind", "continue"), ("算了", "继续")])
async def test_after_a_change_taken_back_at_the_question_continue_goes_on_at_the_first_try(words, go_on):
    app, agent = await asked()
    await says(app, words, words, ear("cancel_queued", words))
    assert agent.steered == [] and holder(app) == "voice"
    await says(app, go_on, go_on, ear("resume", go_on))
    assert agent.steered == [] and holder(app) is None
    await app.session.close()


async def test_a_yes_after_a_change_was_taken_back_sends_nothing():
    app, agent = await asked()
    await says(app, "算了", "算了", ear("cancel_queued", "算了"))
    await says(app, "yes", "yes", ALLOW)
    assert agent.steered == [] and holder(app) == "voice"
    await app.session.close()


async def test_a_request_taken_back_at_the_question_does_not_start():
    app = await asked_with_nothing_running()
    await says(app, "算了", "算了", ear("cancel_queued", "算了"))
    await says(app, "yes", "yes", ALLOW)
    assert app.of("voice_request") == []
    await app.session.close()


# --- the task ends while the yes is said ---------------------------------------------------------------------------------
class OneByOneSteered(OneByOne):
    def __init__(self):
        super().__init__()
        self.steered = []

    def steer(self, text):
        self.steered.append(text)
        return True


@pytest.mark.parametrize("queued", [[], ["open the calendar"]], ids=["nothing queued", "a request queued"])
@pytest.mark.parametrize("words, calls, told", [
    *(("yes", calls, True) for calls in ([ALLOW], [ear("ack", "yes")], [ear("change", "yes")], [ear("request", "yes")], [])),
    ("可以", [ear("ack", "可以")], True), ("what now", [ear("chat", "what now")], True)])
async def test_a_yes_said_as_the_task_ends_is_told_what_was_not_sent(words, calls, told, queued):
    agent = OneByOneSteered()
    app = App(agent, backend=Responds)
    await app.voice_on()
    await app.start()
    await until(lambda: len(agent.ends) == 1)
    await app.speak()
    await app.backend.says(once(PAY), call("steer", text=PAY), LiveEvent("turn_done"), LiveEvent("turn_done"))
    app.live._queued.extend(queued)
    app.live._spotter = FakeSpotter(words)
    await app.live.speech_start()
    await app.live.audio(LOUD, speech_s=0.3)
    await app.live.audio(LOUD, speech_s=0.6)
    agent.ends[0].set()
    await until(lambda: not app.session._running())
    await app.live.speech_end()
    await app.backend.says(LiveEvent("heard", text=words), *calls, LiveEvent("turn_done"))
    await asyncio.sleep(0.02)
    not_sent = f"Not sent: \u201c{PAY}\u201d."
    assert ([e.fields["text"] for e in app.of("voice_alert")].count(not_sent) == 1) is told
    assert agent.steered == [] and app.live._unchecked is None
    assert [e.fields["text"] for e in app.of("voice_request")] == queued
    await app.session.close()


# --- the question while an old answer is still heard, or a step waits on screen ---------------------------------------------
SOUND = LiveEvent("audio", data=b"\x00\x20" * 24000 * 10)  # 10 s


async def test_the_question_is_heard_alone_and_a_yes_over_it_counts_for_the_number():
    app = App(backend=Responds, spotter=FakeSpotter("what is the weather"))
    await app.voice_on()
    await speak_without_a_reply(app)
    await app.backend.says(LiveEvent("heard", text="what is the weather"), SOUND, LiveEvent("turn_done"))
    played = len(app.of("voice_audio"))
    assert played and not app.of("voice_request")
    cuts = len(app.of("voice_cut"))
    app.live._spotter = FakeSpotter(PAY)
    await speak_without_a_reply(app)  # over the old answer, which is cut
    assert len(app.of("voice_cut")) > cuts
    await app.backend.says(once(PAY), call("start_task", text=PAY), LiveEvent("turn_done"))
    assert len(app.of("voice_audio")) == played
    await app.backend.says(SOUND, LiveEvent("turn_done"))
    assert len(app.of("voice_audio")) > played
    app.live._spotter = FakeSpotter("yes")
    await speak_without_a_reply(app)
    await app.backend.says(LiveEvent("heard", text="yes"), ear("ack", "yes"), LiveEvent("turn_done"))
    assert [e.fields["text"] for e in app.of("voice_request")] == [PAY]
    await app.session.close()


async def test_a_yes_beside_a_step_that_waits_on_screen_is_for_neither():
    class Speaks(FakeQwen, Responds):
        pass

    app = await asking()
    app.live.providers = {"qwen": lambda: app.backends.append(Speaks()) or app.backends[-1]}
    await app.speak()
    await app.backend.says(once(PAY), call("steer", text=PAY), LiveEvent("turn_done"), LiveEvent("turn_done"))
    assert app.live._unchecked is not None and app.session._open_question() is not None
    await app.speak("yes")
    await app.backend.says(ALLOW, LiveEvent("turn_done"))
    assert app.of("voice_answer") == [] == app.of("voice_steer")
    assert app.of("voice_alert")[-1].fields["text"].code == "voiceSaid.twoQuestions" and app.live._unchecked is not None
    await app.session.close()


# --- a request after the question whose numbers this computer heard differently ------------------------------------------------
@pytest.mark.parametrize("words, local", [("no, 1900", "NO NINETEEN HUNDRED"), ("no, 50", "NO FIFTY"), ("对，五十", "对五十")])
async def test_a_corrected_number_that_both_heard_goes_through_after_a_yes(words, local):
    app, agent = await asked()
    await says(app, words, local, ear("change", words))
    assert agent.steered == []
    await app.backend.says(LiveEvent("turn_done"))  # the question, said aloud
    await says(app, "yes", "yes")
    assert len(agent.steered) == 1 and PAY in agent.steered[0] and words in agent.steered[0]
    assert holder(app) is None
    await app.session.close()


BOTH = ("no, 1900", "NO NINETEEN FIFTY", ask_both(f"{PAY}, no, 1900", False), AS_ONE_EN.format(words=f"{PAY}, no, 1900"))


@pytest.mark.parametrize("words, local, asks, sends, running", [
    (*BOTH, True), (*BOTH, False),
    ("set a timer for 5 minutes", "SET A TIMER FOR NINE MINUTES", ask_whole("set a timer for 5 minutes", False), "set a timer for 5 minutes", False)])
async def test_other_numbers_heard_here_are_asked_about_once_and_go_on_after_a_yes(words, local, asks, sends, running):
    app = (await asked())[0] if running else await asked_with_nothing_running()
    told = len(app.of("voice_alert"))
    await says(app, words, local, ear("change" if running else "request", words))
    alerts = [e.fields["text"] for e in app.of("voice_alert")[told:]]
    assert alerts[-1] == asks
    assert len(alerts) == 1 if sends != words else PAY in alerts[0] and len(alerts) == 2  # the first one is over
    assert not app.of("voice_steer") and not app.of("voice_request")
    await app.backend.says(LiveEvent("turn_done"))  # the question, said aloud
    await says(app, "yes", "yes", ear("ack", "yes"))
    sent = app.of("voice_steer") + app.of("voice_request")
    assert len(sent) == 1 and sent[0].fields["text"] == sends
    await app.session.close()
