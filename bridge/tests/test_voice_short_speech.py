"""Speech under 0.6 s over the app's own voice: a hum while "which one?" is asked. Synthetic PCM and a scripted voice, no
external services."""
import pytest

from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import CLARIFY_HELD, _Turn
from openskydive_bridge.speech_detect import SpeechDetector

from .test_gpt_live_preview import LOUD, OLD, QUIET
from .test_live_voice import SLOW, App, Steerable, ear
from .test_live_voice_clarify import Responds
from .test_local_words import FakeSpotter


class Reads(Responds):
    """A voice that can also read a text aloud."""

    async def say(self, text):
        self.sent.append(("say", text))


async def short_speech(app, spotter, words, blocks=4):
    """About 0.1 s of speech in which this computer hears ``words``, then the silence that ends the sentence."""
    spotter.final, spotter.partial = words, ""
    for block in [LOUD] * blocks + [QUIET] * 25:
        await app.live.listen(block)


async def asking_which(running=True):
    """"Click that button" was said, over a running task or not, and the voice is asking which one."""
    spotter = FakeSpotter("点那个按钮")
    app = App(Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW), backend=Reads, spotter=spotter,
              detector=SpeechDetector())
    await app.voice_on()
    for block in [QUIET] * 100:  # the microphone has heard the room before anybody speaks
        await app.live.listen(block)
    if running:
        await app.start()
    await app.speak("点那个按钮")
    await app.backend.says(ear("change" if running else "request", "点那个按钮", needs_which=True), LiveEvent("turn_done"), LiveEvent("audio", data=OLD))
    return app, spotter


@pytest.mark.parametrize("hum", ["嗯", "mm-hmm", "好的"])
async def test_a_hum_while_which_one_is_asked_leaves_the_task_held(hum):
    app, spotter = await asking_which()
    try:
        cuts = len(app.of("voice_cut"))
        await short_speech(app, spotter, hum)
        assert app.session._arbiter.paused
        await app.backend.says(LiveEvent("audio", data=OLD), LiveEvent("turn_done"))
        assert app.session._arbiter.paused and len(app.of("voice_cut")) == cuts
        notes = [e.fields["note"] for e in app.of("voice_intent") if e.fields["intent"] == "pause"]
        assert notes == [CLARIFY_HELD]
    finally:
        await app.session.close()


@pytest.mark.parametrize("hum", ["嗯", ""])
async def test_after_the_hum_a_spoken_continue_goes_on_as_it_does_without_one(hum):
    app, spotter = await asking_which()
    try:
        if hum:
            await short_speech(app, spotter, hum)
        await app.backend.says(LiveEvent("turn_done"))
        if hum:
            await app.backend.says(LiveEvent("heard", text=hum), ear("ack", hum), LiveEvent("turn_done"))
        app.live._overlap.until = 0.0
        spotter.final = spotter.partial = "继续"
        await app.speak("继续")
        await app.backend.says(ear("resume", "继续"), LiveEvent("turn_done"))
        assert not app.session._arbiter.paused
    finally:
        await app.session.close()


@pytest.mark.parametrize("changed, waiting, paused", [
    ({}, True, True),
    ({"held": False}, True, False),  # said while nothing was held
    ({"task_epoch": -1}, True, False),  # said in a task that has ended
    ({"handled": True}, True, False),  # what it said was done
    ({}, False, False),  # its reply is over: its end has decided
])
async def test_only_an_open_question_of_this_task_holds_it_under_a_hum(changed, waiting, paused):
    app, _ = await asking_which()
    try:
        live = app.live
        asked = _Turn(1, **{"held": True, "asked": True, "spoken": True, "task_epoch": live._task_epoch, **changed})
        live._pending.clear()
        if waiting:
            live._pending.append(asked)
        live._keep_held_for(asked)
        live._keep_held_for(None)
        assert app.session._arbiter.holder == ("voice" if paused else "voice_soft")
    finally:
        await app.session.close()


async def after_the_question(app, spotter, words, kind):
    """The question is over; the user says ``words``, which the voice takes for ``kind``."""
    app.live._overlap.until = 0.0
    spotter.final = spotter.partial = words
    await app.speak(words)
    await app.backend.says(ear(kind, words), LiveEvent("turn_done"))


@pytest.mark.parametrize("hums", [["嗯"], ["嗯", "mm-hmm"]])
async def test_the_answer_after_a_hum_goes_with_what_it_answers(hums):
    app, spotter = await asking_which()
    try:
        for hum in hums:
            await short_speech(app, spotter, hum)
        await app.backend.says(LiveEvent("turn_done"))
        for hum in hums:
            await app.backend.says(LiveEvent("heard", text=hum), ear("ack", hum), LiveEvent("turn_done"))
        await after_the_question(app, spotter, "红色那个", "change")
        (sent,) = app.of("voice_steer")
        assert sent.fields["text"] == "点那个按钮，红色那个"
    finally:
        await app.session.close()


async def test_a_hum_after_the_question_that_the_voice_calls_one_keeps_it_open_too():
    app, spotter = await asking_which()
    try:
        await app.backend.says(LiveEvent("turn_done"))
        await after_the_question(app, spotter, "嗯", "ack")
        await after_the_question(app, spotter, "红色那个", "change")
        assert [e.fields["text"] for e in app.of("voice_steer")] == ["点那个按钮，红色那个"]
    finally:
        await app.session.close()


@pytest.mark.parametrize("word", ["停", "wait"])
async def test_a_holding_word_over_the_question_acts_at_once_and_closes_it(word):
    app, spotter = await asking_which()
    try:
        cuts = len(app.of("voice_cut"))
        await short_speech(app, spotter, word)
        assert app.session._arbiter.paused and len(app.of("voice_cut")) == cuts + 1
        await app.backend.says(LiveEvent("turn_done"))
        await after_the_question(app, spotter, "把它保存一下", "change")
        assert [e.fields["text"] for e in app.of("voice_steer")] == ["把它保存一下"]
    finally:
        await app.session.close()


async def test_another_sentence_after_the_question_still_closes_it():
    app, spotter = await asking_which()
    try:
        await app.backend.says(LiveEvent("turn_done"))
        await after_the_question(app, spotter, "今天天气不错", "chat")
        await after_the_question(app, spotter, "把它保存一下", "change")
        assert [e.fields["text"] for e in app.of("voice_steer")] == ["把它保存一下"]
    finally:
        await app.session.close()


async def test_a_change_after_the_app_has_read_something_aloud_goes_alone():
    app, spotter = await asking_which()
    try:
        await app.backend.says(LiveEvent("turn_done"))
        app.live._overlap.until = 0.0
        await app.send("resume", task="t1")  # pressed: the user goes on without an answer
        await app.live._say("Read this question to them aloud", None)
        await app.backend.says(LiveEvent("audio", data=OLD), LiveEvent("turn_done"))
        await after_the_question(app, spotter, "改成发给李四", "change")
        assert [e.fields["text"] for e in app.of("voice_steer")] == ["改成发给李四"]
    finally:
        await app.session.close()


@pytest.mark.parametrize("over", [True, False])
@pytest.mark.parametrize("request_", ["Stop the timer", "暂停视频", "打开计算器"])
async def test_with_nothing_running_a_request_after_a_hum_goes_alone(request_, over):
    app, spotter = await asking_which(running=False)
    try:
        if over:
            await short_speech(app, spotter, "嗯")
            await app.backend.says(LiveEvent("turn_done"))
        else:
            await app.backend.says(LiveEvent("turn_done"))
            await after_the_question(app, spotter, "嗯", "ack")
        await after_the_question(app, spotter, request_, "request")
        assert [e.fields["text"] for e in app.of("voice_request")] == [request_]
    finally:
        await app.session.close()


async def test_a_change_after_resume_and_a_hum_goes_alone():
    app, spotter = await asking_which()
    try:
        await app.backend.says(LiveEvent("turn_done"))
        await app.send("resume", task="t1")
        await after_the_question(app, spotter, "嗯", "ack")
        await after_the_question(app, spotter, "改成发给李四", "change")
        assert [e.fields["text"] for e in app.of("voice_steer")] == ["改成发给李四"]
    finally:
        await app.session.close()


@pytest.mark.parametrize("hum", ["", "嗯"])
async def test_a_holding_word_in_the_answer_pauses_the_task_with_or_without_a_hum_before_it(hum):
    app, spotter = await asking_which()
    try:
        if hum:
            await short_speech(app, spotter, hum)
        await app.backend.says(LiveEvent("turn_done"))
        if hum:
            await app.backend.says(LiveEvent("heard", text=hum), ear("ack", hum), LiveEvent("turn_done"))
        await after_the_question(app, spotter, "Stop the timer", "change")
        assert [e.fields["text"] for e in app.of("voice_steer")] == ["点那个按钮，Stop the timer"]
        assert app.session._arbiter.paused
    finally:
        await app.session.close()
