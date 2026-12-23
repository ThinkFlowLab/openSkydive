"""A yes or no under 0.6 s, said while the voice reads the card aloud. Synthetic PCM and a scripted voice, no external
services."""
import asyncio

import pytest

from openskydive_bridge import live_voice
from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import ANSWER_AGAIN
from openskydive_bridge.speech_detect import SpeechDetector

from .test_gpt_live_preview import LOUD, OLD, QUIET
from .test_live_voice import App, FakeAgent
from .test_live_voice import ear as heard_as
from .test_live_voice_answer import SEND, FakeQwen, Overlay, ear, until
from .test_local_words import FakeSpotter, to_model
from .test_voice_overlap import played

READING = "这一步要发送邮件，可以吗？"


async def reading_the_card(answers=True):
    """The card is open and the voice reads it aloud."""
    spotter = FakeSpotter("")
    app = App(FakeAgent([SEND]), backend=FakeQwen, spotter=spotter, detector=SpeechDetector())
    app.live.providers = {"qwen": app.live._factory}
    app.overlay = Overlay(app)
    await app.send("set_live_voice", on=True, voice_provider="qwen", voice_answers=answers)
    await app.live._loading
    for block in [QUIET] * 100:  # the microphone has heard the room before anybody speaks
        await app.live.listen(block)
    await app.start()
    await until(app, "confirm")
    await app.speak("现在怎么样")
    await app.backend.says(LiveEvent("said", text=READING), LiveEvent("audio", data=OLD))
    return app, spotter


async def say(app, spotter, words, loud=LOUD):
    """About 0.1 s of speech in which this computer hears ``words``, then the silence that ends the sentence."""
    spotter.final, spotter.partial = words, ""
    for block in [loud] * 4 + [QUIET] * 25:
        await app.live.listen(block)


async def after_reading(app, *events):
    """The voice has made all of the reading; then it hears the short sentence and replies to it."""
    await app.backend.says(LiveEvent("turn_done"))
    await handed_over(app)
    await app.backend.says(*events, LiveEvent("turn_done"))


async def handed_over(app):
    task = getattr(app.live, "_answering", None)
    if task is not None:
        await asyncio.wait_for(task, 1)  # as soon as the reading is made, not at the end of the longest wait


@pytest.mark.parametrize("words, allow", [("yes", True), ("可以的", True), ("no", False), ("跳过", False), ("不要", False)])
async def test_a_short_answer_over_the_reading_answers_the_card_and_ends_the_reading(words, allow):
    app, spotter = await reading_the_card()
    try:
        await say(app, spotter, words)
        await after_reading(app, LiveEvent("heard", text=words), ear(allow, words))
        assert [e.fields["allow"] for e in app.of("voice_answer")] == [allow]
        kinds = [e.type for e in app.events]
        assert kinds[kinds.index("voice_intent") - 1] == "voice_cut" and not app.of("voice_alert")
    finally:
        await app.session.close()


async def test_a_hum_costs_no_word_of_the_reading_and_leaves_the_card_open():
    app, spotter = await reading_the_card()
    try:
        cuts, sent = len(app.of("voice_cut")), len(to_model(app))
        await say(app, spotter, "嗯")
        assert len(to_model(app)) == sent  # nothing stops the voice while it still makes the reading
        await app.backend.says(LiveEvent("audio", data=OLD))
        assert played(app.events)[-1] == OLD
        await after_reading(app, LiveEvent("heard", text="嗯"), heard_as("ack", "嗯"))
        assert app.session._open_question() is not None and not app.of("voice_answer")
        assert len(app.of("voice_cut")) == cuts and not app.of("voice_alert")
    finally:
        await app.session.close()


@pytest.mark.parametrize("events", [
    [],  # the voice made no call for it
    [heard_as("unclear", "可以")],
    [ear(True, "可以吗")],  # words the user did not say
])
async def test_a_short_answer_that_does_not_count_is_said_on_the_bar_and_the_card_stays_open(events):
    app, spotter = await reading_the_card()
    try:
        await say(app, spotter, "可以")
        await after_reading(app, LiveEvent("heard", text="可以"), *events)
        assert app.session._open_question() is not None and not app.of("voice_answer")
        assert [e.fields["text"] for e in app.of("voice_alert")] == [ANSWER_AGAIN]
    finally:
        await app.session.close()


async def test_the_apps_own_words_coming_back_allow_nothing():
    app, spotter = await reading_the_card()
    try:
        await say(app, spotter, "可以吗")
        await after_reading(app, LiveEvent("heard", text="可以"), ear(True, "可以"))
        assert app.session._open_question() is not None and not app.of("voice_answer")
    finally:
        await app.session.close()


async def test_a_faint_short_yes_allows_nothing_and_a_faint_no_skips():
    for allow, words in ((True, "yes"), (False, "no")):
        app, spotter = await reading_the_card()
        try:
            await say(app, spotter, words, loud=b"\x00\x03" * 320)
            app.live._turn.clear_frames = 0
            await after_reading(app, LiveEvent("heard", text=words), ear(allow, words))
            assert [e.fields["allow"] for e in app.of("voice_answer")] == ([] if allow else [False])
        finally:
            await app.session.close()


async def test_a_short_answer_overtaken_by_the_next_sentence_is_said_to_be_lost():
    app, spotter = await reading_the_card()
    try:
        await say(app, spotter, "yes")
        await app.live.speech_start()
        await handed_over(app)
        assert ANSWER_AGAIN in [e.fields["text"] for e in app.of("voice_alert")]
        assert not app.of("voice_answer")
    finally:
        await app.session.close()


async def test_a_task_that_ends_while_a_short_answer_waits_leaves_nothing_open():
    app, spotter = await reading_the_card()
    try:
        sent = len(to_model(app))
        await say(app, spotter, "yes")
        await app.send("stop", task="t1")
        await handed_over(app)
        assert app.live._turn is None and len(to_model(app)) == sent
        assert not app.of("voice_answer") and not app.of("voice_alert")
    finally:
        await app.session.close()


async def test_voice_turned_off_while_a_short_answer_waits_says_and_sends_nothing():
    app, spotter = await reading_the_card()
    try:
        await say(app, spotter, "yes")
        backend, sent = app.backend, len(app.backend.sent)
        await app.live.turn_off()
        await handed_over(app)
        assert len(backend.sent) == sent and not app.of("voice_alert") and not app.of("voice_answer")
    finally:
        await app.session.close()


async def test_a_reading_that_never_ends_holds_the_answer_back_no_longer_than_the_wait(monkeypatch):
    monkeypatch.setattr(live_voice, "READING_WAIT_S", 0.05)
    app, spotter = await reading_the_card()
    try:
        sent = len(to_model(app))
        await say(app, spotter, "no")
        await handed_over(app)
        assert len(to_model(app)) > sent
    finally:
        await app.session.close()


async def test_with_answers_by_voice_off_short_speech_is_passed_over_as_before():
    app, spotter = await reading_the_card(answers=False)
    try:
        sent = to_model(app)
        await say(app, spotter, "yes")
        assert to_model(app) == sent and app.live._turn is None
    finally:
        await app.session.close()
