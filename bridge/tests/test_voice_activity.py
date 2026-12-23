"""What the bar is told of cloud voice as it happens: listening, hearing (with the words so far), thinking, speaking."""

import asyncio

from openskydive_bridge.arbiter import voice_pause, voice_soft_hold
from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import _Turn
from openskydive_bridge.speech_detect import SpeechDetector

from .test_live_voice import App
from .test_local_words import FakeSpotter
from .test_protocol import EVENTS

LOUD, QUIET = b"\xff\x3f" * 320, b"\0" * 640
SPEECH_ENDS = 26  # blocks of quiet: 500 ms, and one more
BEFORE_SPEECH = [QUIET] * SPEECH_ENDS  # what a microphone hears first, or the sentence may have begun before it


def activity(app):
    return [(e.fields["state"], e.fields["text"]) for e in app.of("voice_activity")]


async def hears(app, *blocks):
    for block in blocks:
        app.live.feed(block)
        while not app.live._frames.empty():
            await asyncio.sleep(0)
    await asyncio.sleep(0.02)


async def listening(words, **voice):
    app = App(spotter=FakeSpotter(words), detector_factory=SpeechDetector, **voice)
    await app.voice_on()
    await hears(app, *BEFORE_SPEECH)
    return app


async def test_it_says_listening_then_the_words_as_they_are_heard_then_thinking_then_speaking():
    app = await listening("open the calculator for me")
    assert activity(app) == [("listening", "")]
    await hears(app, *[LOUD] * 5)
    assert activity(app)[-1] == ("hearing", "open the calculator for me")
    await hears(app, *[QUIET] * SPEECH_ENDS)
    assert activity(app)[-1] == ("thinking", "")
    await app.backend.says(LiveEvent("audio", data=LOUD * 8))
    await hears(app, QUIET)
    assert activity(app)[-1] == ("speaking", "")
    await app.backend.says(LiveEvent("turn_done"))
    await asyncio.sleep(0.3)  # what was queued has been played
    await hears(app, QUIET)
    assert activity(app)[-1] == ("listening", "")
    await app.session.close()


async def test_speaking_is_over_the_moment_the_sound_is():
    app = await listening("", clock=lambda: 100.0)
    app.live._overlap.until = 100.0
    await hears(app, QUIET)
    assert activity(app) == [("listening", "")]
    await app.session.close()


async def test_an_unchanged_state_is_said_once():
    app = await listening("")
    await hears(app, *[QUIET] * 40)
    assert activity(app) == [("listening", "")]
    await app.session.close()


async def test_turned_on_again_it_says_listening_again():
    app = await listening("")
    await app.send("set_live_voice", on=False)
    await app.voice_on()
    await hears(app, *BEFORE_SPEECH)
    assert activity(app) == [("listening", ""), ("listening", "")]
    await app.session.close()


async def test_only_the_end_of_a_long_sentence_is_sent():
    app = await listening("start " + "word " * 40 + "the end")
    await hears(app, *[LOUD] * 5)
    shown = activity(app)[-1][1]
    assert shown.endswith("the end") and len(shown) == 80
    await app.session.close()


async def test_it_says_whether_continue_would_resume_a_pause():
    app = await listening("wait")
    assert app.of("voice_activity")[-1].fields["resumes"] is False  # nothing is paused
    await app.start()
    await hears(app, *[LOUD] * 5, *[QUIET] * SPEECH_ENDS)
    said = app.of("voice_activity")
    assert app.session._arbiter.holder == "voice" and said[-1].fields["resumes"] is True
    app.live._unsettled.append(_Turn(app.live._turns, task_epoch=0))  # a change was lost: "continue" alone is refused
    await hears(app, QUIET)
    assert app.of("voice_activity")[-1].fields["resumes"] is False
    await app.session.close()


async def test_it_does_not_offer_continue_while_an_earlier_sentence_is_undecided():
    app = await listening("wait")
    await app.start()
    await hears(app, *[LOUD] * 5)
    assert app.session._arbiter.holder == "voice"
    app.live._spotter.partial = app.live._spotter.final = "wait let me think about that other table for now"
    await hears(app, *[LOUD] * 5, *[QUIET] * SPEECH_ENDS)
    last = app.of("voice_activity")[-1].fields
    assert (last["state"], last["resumes"]) == ("thinking", False)
    app.live._spotter.partial = app.live._spotter.final = "continue"
    await hears(app, *[LOUD] * 5)
    last = app.of("voice_activity")[-1].fields
    assert (last["state"], last["resumes"]) == ("hearing", False)  # begun over it: this one alone does not resume
    await app.session.close()


async def test_a_sentence_that_goes_nowhere_is_not_shown_as_heard():
    app = await listening("open the calculator")
    await hears(app, *[LOUD] * 5)
    assert activity(app)[-1] == ("hearing", "open the calculator")
    app.live._spotter.fails = True
    await hears(app, LOUD)
    assert activity(app)[-1] == ("listening", "")
    await app.session.close()


def test_the_reasons_the_bar_knows_are_the_arbiters():
    said = {event["reason"] for event in EVENTS if event["type"] == "paused"}
    assert {voice_soft_hold().reason, voice_pause().reason} <= said
