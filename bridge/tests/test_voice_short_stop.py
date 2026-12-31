"""Speech under 0.6 s over the app's own voice, in any language: the next step waits until the cloud model has said what it
means. Synthetic PCM and a scripted model, no external services."""
import asyncio

import pytest

from openskydive_bridge import live_gemini
from openskydive_bridge.arbiter import user_input
from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.speech_detect import SpeechDetector

from .test_gpt_live_preview import LOUD, OLD, QUIET
from .test_live_voice import SLOW, App, Steerable, ear
from .test_live_voice_answer import asking
from .test_live_voice_clarify import Responds
from .test_live_voice_numbers import PAY, once
from .test_local_words import FakeSpotter, to_model
from .test_voice_owed_replies import REALTIME, RealtimeServer, begin, gemini_reply, voice
from .test_voice_owed_replies import Offline as Gemini
from .test_voice_short_speech import after_the_question, asking_which, short_speech

DONE = LiveEvent("turn_done")
REPLY = LiveEvent("audio", data=OLD * 250)  # five seconds, still playing in every test below


class Over:
    """An app whose reply plays while a task may run."""

    def __init__(self, **how):
        self.spotter = FakeSpotter("谢谢你")
        self.app = App(Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW), spotter=self.spotter,
                       detector=SpeechDetector(), **{"backend": Responds, **how})

    async def replies(self, running=True):
        await self.app.voice_on()
        for block in [QUIET] * 100:  # the microphone has heard the room before anybody speaks
            await self.app.live.listen(block)
        if running:
            await self.app.start()
        await self.app.speak()
        await self.model("谢谢你", "ack", REPLY)
        assert self.arbiter.free
        self.before = len(to_model(self.app))

    async def says(self, words, **how):
        await short_speech(self.app, self.spotter, words, **how)

    async def model(self, heard, kind, *more, **args):
        await self.app.backend.says(LiveEvent("heard", text=heard), ear(kind, heard, **args), *more, DONE)

    async def silent(self):
        """The time for an answer runs out."""
        await self.app.live._waiting

    @property
    def arbiter(self):
        return self.app.session._arbiter

    @property
    def cuts(self):
        return len(self.app.of("voice_cut"))

    @property
    def alerts(self):
        return [e.fields["text"] for e in self.app.of("voice_alert")]

    @property
    def sent(self):
        return [kind for kind, *_ in to_model(self.app)[self.before:]]


@pytest.fixture
async def over():
    made = []

    async def make(running=True, **how):
        made.append(Over(**how))
        await made[-1].replies(running)
        return made[-1]

    yield make
    for each in made:
        await each.app.session.close()


@pytest.mark.parametrize("words", ["halt", "HALT!", "стоп", "no", "不要", "嗯嗯", "warte", "لا", "רגע", "mm-hmm"])
async def test_a_short_word_over_a_reply_waits_for_the_model(over, words):
    talk = await over()
    cuts = talk.cuts
    await talk.says(words)
    assert not talk.arbiter.free
    assert (talk.sent[0], talk.sent[-1]) == ("speech_start", "speech_end")
    assert talk.cuts == cuts  # the voice plays on until the answer


async def test_an_ack_over_a_reply_lets_the_task_go_on(over):
    talk = await over()
    cuts = talk.cuts
    await talk.says("mm-hmm")
    await talk.model("mm-hmm", "ack")
    assert talk.arbiter.free
    assert (talk.cuts, talk.alerts) == (cuts, [])


@pytest.mark.parametrize("kind", ["pause", "stop", "unclear", "chat", "question", "change"])
async def test_any_other_answer_pauses_the_task_and_cuts_the_reply(over, kind):
    talk = await over(overlay=False)
    cuts = talk.cuts
    await talk.says("halt")
    await talk.model("halt", kind, **({"needs_which": True} if kind == "change" else {}))
    if kind == "change":
        await talk.app.backend.says(DONE)  # "which one?" was said
    assert talk.arbiter.holder == "voice" and talk.app.session._running()
    assert talk.cuts == cuts + 1


# --- a change or a request in under 0.6 s ------------------------------------------------------------------
def sent(app):
    return app.of("voice_steer") + [e for e in app.of("voice_request") if e.fields["submit"]]


@pytest.mark.parametrize("kind", ["change", "request"])
@pytest.mark.parametrize("more", [{}, {"needs_which": True}, {"complete": False}])
@pytest.mark.parametrize("words", ["嗯嗯", "halt", "HALT!", "rot", "蓝色", "أحمر"])
async def test_a_short_sound_taken_for_a_change_sends_nothing_and_asks_again(over, words, more, kind):
    talk = await over()
    cuts = talk.cuts
    await talk.says(words)
    await talk.model(words, kind, **more)
    assert not sent(talk.app) and not talk.app.live._queued
    assert talk.arbiter.holder == "voice" and talk.cuts == cuts + 1
    (said,) = talk.alerts
    assert words in said and ("请再说一遍" in said or "Repeat" in said)


async def test_continue_alone_does_not_go_on_after_a_short_change_and_the_change_said_again_does(over):
    talk = await over()
    await talk.says("rot")
    await talk.model("rot", "change")

    async def says(words, kind):
        talk.spotter.final = talk.spotter.partial = words
        await talk.app.speak()
        await talk.model(words, kind)

    await says("please go on", "resume")
    assert talk.arbiter.holder == "voice"
    await says("take the red one", "change")
    assert [e.fields["text"] for e in talk.app.of("voice_steer")] == ["take the red one"]
    await says("please go on", "resume")
    assert talk.arbiter.free


@pytest.mark.parametrize("who, holder", [("button", "pause_button"), ("mouse", "user_input"), ("voice", "voice")])
async def test_a_short_change_in_a_pause_sends_nothing_and_asks_again(over, who, holder):
    talk = await over()
    await pause_by(talk, who)
    await talk.says("rot")
    await talk.model("rot", "change")
    assert not sent(talk.app) and talk.arbiter.holder == holder and len(talk.alerts) == 1


async def test_a_short_change_answered_after_resume_sends_nothing_and_asks_again(over):
    talk = await over()
    await talk.says("rot")
    await talk.app.send("resume", task="t1")
    await talk.model("rot", "change")
    assert not sent(talk.app) and talk.arbiter.free and len(talk.alerts) == 1


async def test_a_short_answer_over_which_one_keeps_the_question_open():
    app, spotter = await asking_which()
    try:
        await short_speech(app, spotter, "rot")
        await app.backend.says(DONE)
        await app.backend.says(LiveEvent("heard", text="rot"), ear("change", "rot"), DONE)
        assert not sent(app) and app.session._arbiter.holder == "voice"
        await after_the_question(app, spotter, "红色那个", "change")
        assert [e.fields["text"] for e in sent(app)] == ["点那个按钮，红色那个"]
    finally:
        await app.session.close()


async def test_a_longer_sentence_that_was_refused_closes_which_one():
    app, spotter = await asking_which()
    try:
        await short_speech(app, spotter, "嗯")  # the question is open, and voice holds the task for its answer
        await app.backend.says(DONE)
        await app.backend.says(LiveEvent("heard", text="嗯"), ear("ack", "嗯"), DONE)
        await short_speech(app, spotter, "发给李四", blocks=40)
        await app.backend.says(LiveEvent("heard", text="发给李四"), ear("change", "删除文件"), DONE)
        await after_the_question(app, spotter, "把它保存一下", "change")
        assert [e.fields["text"] for e in sent(app)] == ["把它保存一下"]
    finally:
        await app.session.close()


@pytest.mark.parametrize("heard, quoted", [("rot bitte", "rot"), ("", "rot")])
async def test_the_panel_shows_only_what_was_heard_of_a_short_change(over, heard, quoted):
    talk = await over()
    await talk.says("rot")
    await talk.app.backend.says(*([LiveEvent("heard", text=heard)] if heard else []), ear("change", quoted), DONE)
    (refused,) = [e.fields for e in talk.app.of("voice_intent") if e.fields["intent"] == "steer"]
    assert (refused["heard"], refused["done"]) == (heard, False)
    assert not sent(talk.app) and talk.arbiter.holder == "voice"


async def test_a_short_change_answered_after_its_task_ended_starts_nothing(over):
    talk = await over()
    await talk.says("rot")
    await talk.app.send("stop", task="t1")
    await talk.model("rot", "change")
    assert not sent(talk.app)


async def test_a_short_rest_said_as_its_task_begins_holds_that_task(over):
    talk = await over(running=False)
    talk.app.live._overlap.reset()
    await talk.app.speak()
    await talk.model("Open the Notes app", "request", REPLY)
    await talk.says("rot")
    await talk.app.send("start", task="t1", text="Open the Notes app", mode="act")
    await talk.model("rot", "change")
    assert len(sent(talk.app)) == 1 and talk.arbiter.holder == "voice"
    assert talk.app.live._unsettled and "say it again" in talk.alerts[-1]


async def test_the_answer_itself_is_heard_after_the_old_reply_is_cut(over):
    talk = await over()
    await talk.says("hä?")
    cuts, played = talk.cuts, len(talk.app.of("voice_audio"))
    await talk.app.backend.says(LiveEvent("audio", data=OLD), LiveEvent("heard", text="hä?"), ear("unclear", "hä?"), DONE)
    assert talk.cuts == cuts + 1  # as the answer begins, and never again
    assert len(talk.app.of("voice_audio")) == played + 1


async def test_an_ack_answered_with_a_word_aloud_keeps_the_old_reply(over):
    talk = await over()
    await talk.says("ok")
    cuts = talk.cuts
    await talk.model("ok", "ack", LiveEvent("audio", data=OLD))
    assert talk.cuts == cuts and talk.arbiter.free


async def test_no_answer_after_a_short_word_keeps_the_task_paused(over):
    talk = await over(reply_timeout_s=0.05)
    await talk.says("halt")
    await talk.silent()
    assert talk.arbiter.holder == "voice" and len(talk.alerts) == 1
    await talk.app.send("resume", task="t1")
    assert talk.arbiter.free


async def test_a_dropped_connection_keeps_the_task_paused_and_says_so_once(over):
    talk = await over(reply_timeout_s=0.05)
    await talk.says("halt")
    await talk.app.backend.says(LiveEvent("closed", reason="gone"))
    assert not talk.arbiter.free
    await talk.silent()
    assert talk.arbiter.holder == "voice" and len(talk.alerts) == 1
    await talk.app.send("resume", task="t1")
    assert talk.arbiter.free


async def test_a_sound_that_can_not_be_sent_keeps_the_task_paused(over):
    talk = await over()

    async def broken():
        raise ConnectionError("gone")

    talk.app.backend.speech_start = broken
    await talk.says("halt")
    await talk.silent()
    assert talk.arbiter.holder == "voice" and len(talk.alerts) == 1


async def test_a_sound_with_no_speech_in_it_lets_the_task_go_on(over):
    talk = await over()
    cuts = talk.cuts
    await talk.says("hm")
    await talk.app.backend.says(LiveEvent("progress", text="no_speech"), DONE)
    assert talk.arbiter.free and talk.cuts == cuts


async def test_a_reply_without_a_call_leaves_the_task_paused(over):
    talk = await over()
    cuts = talk.cuts
    await talk.says("halt")
    await talk.app.backend.says(LiveEvent("heard", text="halt"), DONE)
    assert talk.arbiter.holder == "voice" and talk.cuts == cuts + 1


async def goes_away(talk):
    await talk.app.backend.says(LiveEvent("going_away", reason="renew"))


async def another_that_gets_no_answer(talk):
    await talk.says("mm")


async def a_click_after_it(talk):
    await talk.app.live.speech_start()
    await talk.app.live.speech_cancel()


async def a_long_sentence_after_it(talk):
    talk.spotter.final = talk.spotter.partial = "please read the second row"
    await talk.app.speak()


async def nothing_more(talk):
    pass


async def only_the_words(talk):
    await talk.app.backend.says(LiveEvent("heard", text="halt"))


@pytest.mark.parametrize("after", [goes_away, another_that_gets_no_answer, a_click_after_it, a_long_sentence_after_it,
                                   nothing_more, only_the_words])
async def test_every_hold_ends_in_a_pause_the_bar_shows_and_resume_ends(over, after):
    talk = await over(reply_timeout_s=0.05)
    await talk.says("halt")
    await after(talk)
    async with asyncio.timeout(2):
        while talk.arbiter.holder == "voice_soft":
            await asyncio.sleep(0.01)
    assert talk.arbiter.holder == "voice"
    assert [e for e in talk.app.events if e.type in ("paused", "resumed")][-1].fields["resumable"]
    assert talk.alerts and len(talk.alerts) == len(set(talk.alerts))  # what was lost is said, each thing once
    await talk.app.send("resume", task="t1")
    assert talk.arbiter.free


@pytest.mark.parametrize("kind, goes_on", [("pause", True), ("chat", True), ("unclear", False)])
async def test_a_spoken_continue_ends_its_pause_unless_it_may_have_been_a_change(over, kind, goes_on):
    talk = await over()
    await talk.says("mm")
    await talk.model("mm", kind)
    talk.spotter.final = talk.spotter.partial = "please go on"
    await talk.app.speak()
    await talk.model("please go on", "resume")
    assert talk.arbiter.free is goes_on
    await talk.app.send("resume", task="t1")
    assert talk.arbiter.free


# --- several in a row ---------------------------------------------------------------------------------
async def test_several_acks_in_a_row_each_let_the_task_go_on(over):
    talk = await over()
    for _ in range(3):
        await talk.says("mm-hmm")
        assert not talk.arbiter.free
        await talk.model("mm-hmm", "ack")
        assert talk.arbiter.free


async def test_two_sounds_before_the_first_answer_wait_for_both(over):
    talk = await over()
    await talk.says("mm")
    await talk.says("mm-hmm")
    await talk.model("mm", "ack")
    assert not talk.arbiter.free
    await talk.model("mm-hmm", "ack")
    assert talk.arbiter.free


@pytest.mark.parametrize("kind", ["pause", "stop"])
async def test_a_stop_still_counts_when_a_hum_follows_before_its_answer(over, kind):
    talk = await over()
    await talk.says("halt")
    await talk.says("mm-hmm")
    await talk.model("halt", kind)
    await talk.model("mm-hmm", "ack")
    assert talk.arbiter.holder == "voice"


async def test_a_sound_the_model_gave_up_for_the_next_one_keeps_the_task_paused(over):
    talk = await over()
    await talk.says("halt")
    await talk.says("mm-hmm")
    await talk.app.backend.says(DONE)  # cut by the second
    await talk.model("mm-hmm", "ack")
    assert talk.arbiter.holder == "voice" and len(talk.alerts) == 1


@pytest.mark.parametrize("kind, aloud, holder", [
    ("question", True, None), ("chat", True, None),  # it asked nothing of the task, and was answered
    ("question", False, "voice"), ("unclear", True, "voice"), ("change", True, "voice")])
async def test_what_a_hum_cuts_short_still_pauses_the_task_unless_it_was_answered(over, kind, aloud, holder):
    talk = await over(overlay=False)
    await talk.says("wo?")
    await talk.says("mm-hmm")
    await talk.app.backend.says(LiveEvent("heard", text="wo?"), *([LiveEvent("audio", data=OLD)] if aloud else []),
                                ear(kind, "wer?"), DONE)
    await talk.model("mm-hmm", "ack")
    assert talk.arbiter.holder == holder


async def test_a_holding_word_cuts_the_reply_though_the_hum_before_it_was_an_ack(over):
    talk = await over()
    cuts = talk.cuts
    await talk.says("mm-hmm")
    for block in [LOUD] * 4:
        await talk.app.live.listen(block)
    await talk.model("mm-hmm", "ack")
    assert talk.cuts == cuts
    talk.spotter.final = "停"
    for block in [QUIET] * 25:
        await talk.app.live.listen(block)
    assert talk.cuts == cuts + 1 and talk.arbiter.holder == "voice"


async def test_a_short_yes_over_a_number_read_back_still_confirms_it(over):
    talk = await over(running=False)
    talk.app.live._overlap.reset()
    await talk.app.speak()
    await talk.app.backend.says(once(PAY), ear("request", PAY), DONE, REPLY, DONE)
    assert not talk.app.of("voice_request")
    await talk.says("yes")
    await talk.model("yes", "ack")
    assert [e.fields["text"] for e in talk.app.of("voice_request")] == [PAY]


# --- a pause this sound did not make --------------------------------------------------------------------
async def pause_by(talk, who):
    if who == "button":
        await talk.app.send("pause", task="t1")
    elif who == "mouse":
        assert talk.arbiter.signal(user_input("Paused: you used the mouse or keyboard"))
    else:
        assert talk.app.session._voice_hands().pause()


@pytest.mark.parametrize("during", [False, True])
@pytest.mark.parametrize("kind", ["ack", "resume", "unclear", None])
@pytest.mark.parametrize("who, holder", [("button", "pause_button"), ("mouse", "user_input"), ("voice", "voice")])
async def test_a_sound_never_ends_a_pause_it_did_not_make(over, who, holder, kind, during):
    talk = await over(reply_timeout_s=0.05)
    if during:
        await talk.says("weiter")
    await pause_by(talk, who)
    if not during:
        await talk.says("weiter")
    if kind is None:
        await talk.silent()
    else:
        await talk.model("weiter", kind)
    assert talk.arbiter.holder == holder


# --- Resume or Stop pressed before the answer --------------------------------------------------------------
@pytest.mark.parametrize("kind", ["ack", "unclear", "chat", None])
async def test_a_late_answer_does_not_undo_resume(over, kind):
    talk = await over(reply_timeout_s=0.05)
    await talk.says("halt")
    await talk.app.send("resume", task="t1")
    assert talk.arbiter.free
    if kind is None:
        await talk.silent()
    else:
        await talk.model("halt", kind)
    assert talk.arbiter.free


async def test_a_stop_that_the_model_understood_still_pauses_after_resume(over):
    talk = await over()
    await talk.says("halt")
    await talk.app.send("resume", task="t1")
    await talk.model("halt", "stop")
    assert talk.arbiter.holder == "voice" and talk.app.session._running()


@pytest.mark.parametrize("kind", ["ack", "stop", "unclear", None])
async def test_a_late_answer_does_nothing_to_the_task_after_a_stopped_one(over, kind):
    talk = await over(reply_timeout_s=0.05)
    await talk.says("halt")
    await talk.app.send("stop", task="t1")
    await talk.app.send("start", task="t2", text="Read the page", mode="act")
    if kind is None:
        await talk.silent()
    else:
        await talk.model("halt", kind)
    assert talk.app.session._running() and talk.arbiter.free
    assert not talk.app.of("voice_request")


async def test_turning_voice_off_ends_the_hold(over):
    talk = await over()
    await talk.says("mm-hmm")
    await talk.app.send("set_live_voice", on=False)
    assert talk.arbiter.free


# --- the app asks something -------------------------------------------------------------------------------
@pytest.mark.parametrize("words, kind, answer", [
    ("угу", "answer", {"answer": "allow"}), ("OK", "answer", {"answer": "allow"}), ("да", "ack", {}), ("да", "unclear", {})])
async def test_a_short_sound_over_a_question_allows_nothing(over, words, kind, answer):
    app = await asking()
    app.live._spotter, app.live._detector = FakeSpotter(), SpeechDetector()
    try:
        for block in [QUIET] * 100:
            await app.live.listen(block)
        app.live._play_audio(REPLY.data)
        await short_speech(app, app.live._spotter, words)
        await app.backend.says(LiveEvent("heard", text=words), ear(kind, words, **answer), DONE)
        assert not [e for e in app.of("voice_answer") if e.fields["allow"]]
        assert app.session._open_question() is not None
    finally:
        await app.session.close()


# --- no task ------------------------------------------------------------------------------------------------
async def test_with_nothing_to_hold_a_short_sound_stays_on_this_machine(over):
    talk = await over(running=False)
    cuts = talk.cuts
    await talk.says("mm-hmm")
    assert (talk.sent, talk.cuts, talk.alerts) == ([], cuts, [])
    assert talk.app.live._turn is None


async def test_no_picture_goes_with_a_short_sound(over):
    talk = await over()
    talk.app.live._hands.may_show = lambda: True

    async def picture():
        return b"jpeg"

    talk.app.live._hands.picture = picture
    await talk.says("halt")
    await asyncio.sleep(0)
    assert not [s for s in talk.app.backend.sent if s[0] == "frame"]


# --- a request that waits for its rest -----------------------------------------------------------------------
FIRST = "Write an email to Anna and tell her that"


@pytest.mark.parametrize("kind", ["ack", "unclear", "chat", "request", "change", None])
async def test_a_hum_does_not_complete_a_cut_off_request(over, kind):
    talk = await over(running=False)
    talk.app.live._overlap.reset()
    await talk.app.speak()
    await talk.model(FIRST, "request", REPLY, complete=False)
    assert talk.app.live._half.words == FIRST
    await talk.says("mm")
    await talk.app.backend.says(LiveEvent("heard", text="mm"), *([ear(kind, "mm", complete=True)] if kind else []), DONE)
    assert not [e for e in talk.app.of("voice_request") if e.fields["submit"]]
    assert talk.app.live._half.words == FIRST
    assert not [s for s in talk.app.backend.sent if s[0] == "tool_result" and s[2].startswith("joined")]
    talk.app.live._overlap.reset()
    talk.spotter.final = talk.spotter.partial = "I will be late tomorrow"
    await talk.app.speak()
    await talk.model("I will be late tomorrow", "change", complete=True)
    assert [e.fields["text"] for e in talk.app.of("voice_request") if e.fields["submit"]] == [f"{FIRST} I will be late tomorrow"]


@pytest.mark.parametrize("kind", ["unclear", "change"])
async def test_longer_words_over_a_reply_still_complete_it(over, kind):
    talk = await over(running=False)
    talk.app.live._overlap.reset()
    await talk.app.speak()
    await talk.model("Write an email", "request", REPLY, complete=False)
    await talk.says("to Anna", blocks=40)
    await talk.model("to Anna", kind, complete=True)
    assert [e.fields["text"] for e in talk.app.of("voice_request") if e.fields["submit"]] == ["Write an email to Anna"]


@pytest.mark.parametrize("kind", ["ack", "unclear", "chat", "change", None])
async def test_a_hum_adds_nothing_to_a_request_on_its_way(over, kind):
    talk = await over(running=False)
    talk.app.live._overlap.reset()
    await talk.app.speak()
    await talk.model("Open the Notes app", "request", REPLY)
    talk.app.live._incomplete.add(talk.app.live._started_by[0])  # the ear took it for cut off, and Run was pressed
    await talk.says("mm")
    assert talk.sent
    await talk.app.backend.says(LiveEvent("heard", text="mm"), *([ear(kind, "mm", complete=True)] if kind else []), DONE)
    await talk.app.send("start", task="t1", text="Open the Notes app", mode="act")
    await asyncio.sleep(0)
    assert not talk.app.of("voice_steer") and talk.app.live._rest_on_start is None
    assert [e.fields["text"] for e in talk.app.of("voice_request") if e.fields["submit"]] == ["Open the Notes app"]


# --- each voice's real adapter -------------------------------------------------------------------------------
async def realtime(provider, kind, ended):
    """A question over a running task is answered aloud; "halt" is said over that answer."""
    server = RealtimeServer(REALTIME[provider])
    server.words = ["做到哪了", "halt"]
    app = await voice(provider, server.ear, running=True)
    app.live._detector = SpeechDetector()
    for block in [QUIET] * 100:
        await app.live.listen(block)
    await begin(app, "做到哪了")
    await app.live.speech_end()
    await server.answer("做到哪了", "ack" if ended else "question")
    if ended:
        await server.finish()
    app.live._heard_of = app.live._pending[0] if app.live._pending else None
    app.live._play_audio(REPLY.data)
    if not ended:
        app.live._pending[0].reply_bytes = len(REPLY.data)
    await short_speech(app, app.spotter, "halt")
    held = not app.session._arbiter.free
    await server.answer("halt", kind)
    await server.finish()
    await asyncio.sleep(0.02)
    return app, held


@pytest.mark.parametrize("ended", [True, False], ids=["reply sent", "reply on its way"])
@pytest.mark.parametrize("kind, holder", [("ack", None), ("stop", "voice"), ("unclear", "voice")])
@pytest.mark.parametrize("provider", REALTIME)
async def test_each_realtime_voice_decides_a_short_sound(provider, kind, holder, ended):
    app, held = await realtime(provider, kind, ended)
    assert held
    assert app.session._arbiter.holder == holder and app.session._running()
    assert not app.live._pending
    await app.session.close()


@pytest.mark.parametrize("provider", REALTIME)
async def test_a_question_whose_answer_is_cut_by_a_hum_does_not_pause_the_task(provider):
    app, _ = await realtime(provider, "ack", ended=False)
    assert app.session._arbiter.free and not app.of("voice_alert")
    await app.session.close()


@pytest.mark.parametrize("kind, holder", [("ack", None), ("stop", "voice"), ("unclear", "voice")])
async def test_gemini_decides_a_short_sound(kind, holder, monkeypatch):
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.0)
    ear_ = Gemini({"GEMINI_API_KEY": "k"})
    app = await voice("gemini", ear_, running=True)
    app.live._detector = SpeechDetector()
    for block in [QUIET] * 100:
        await app.live.listen(block)
    await begin(app, "谢谢你")
    await app.live.speech_end()
    await gemini_reply(ear_, "谢谢你", "c1", "ack")
    assert app.session._arbiter.free
    app.live._play_audio(REPLY.data)
    await short_speech(app, app.spotter, "halt")
    assert not app.session._arbiter.free
    await gemini_reply(ear_, "halt", "c2", kind)
    await asyncio.sleep(0.02)
    assert app.session._arbiter.holder == holder and app.session._running()
    await app.session.close()


@pytest.mark.parametrize("words, resumed, holder", [("halt", False, "voice"), ("", False, "voice"), ("halt", True, None)])
async def test_a_dropped_qwen_line_says_once_why_nothing_came_of_it(words, resumed, holder):
    app, _ = await realtime("qwen", "ack", True)
    app.live._play_audio(REPLY.data)
    await short_speech(app, app.spotter, words)
    if resumed:
        await app.send("resume", task="t1")
    before = len(app.of("voice_alert"))
    await app.live._backend.emit(LiveEvent("closed", reason="gone"))
    await app.live._waiting
    (alert,) = app.of("voice_alert")[before:]
    assert "Qwen" in alert.fields["text"]
    assert app.session._arbiter.holder == holder
    await app.session.close()


# --- the app's own voice --------------------------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["request", "change", "resume", "unclear"])
async def test_the_apps_own_voice_starts_and_changes_nothing(over, kind):
    talk = await over()
    talk.app.live._app_said[None] = "好的，正在打开"
    await talk.says("好的")
    await talk.model("好的", kind)
    assert talk.arbiter.holder == "voice" and talk.alerts
    assert not talk.app.of("voice_request") and talk.app.session._agent.steered == []
