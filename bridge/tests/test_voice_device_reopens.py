"""The microphone or speaker changed (headphones on or off) and the app opens the new one: voice stays on, and a sentence
with a hole in it never runs, as the lost words may have been "do not"."""

import pytest

from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import START_MISSED_EN, START_MISSED_ZH
from openskydive_bridge.speech_detect import SpeechDetector

from .test_live_voice import SLOW, App, Steerable
from .test_local_words import FakeSpotter, to_model
from .test_voice_activity import LOUD, QUIET, SPEECH_ENDS, hears
from .test_voice_microphone_handover import SENTENCE, TAIL, WHOLE, alerts, answered, requests, says

PAUSE_OVER = 91  # blocks of quiet: longer than a pause inside a sentence


async def listening(agent=None, words=WHOLE):
    app = App(agent, spotter=FakeSpotter(words), detector_factory=SpeechDetector)
    await app.voice_on()
    await hears(app, *[QUIET] * SPEECH_ENDS)
    return app


@pytest.mark.parametrize("words, with_model, note", [
    ("click it", False, START_MISSED_EN), ("点那个", False, START_MISSED_ZH), (WHOLE, True, START_MISSED_EN)])
async def test_a_sentence_with_a_hole_in_it_never_runs(words, with_model, note):
    app = await listening(words=words)
    await hears(app, *[LOUD] * 10)
    assert bool(to_model(app)) is with_model
    await app.send("voice_device_reopens")
    await hears(app, *[LOUD] * 60, *[QUIET] * SPEECH_ENDS)
    await answered(app, words)
    assert requests(app) == [] and ("speech_end",) not in [s for b in app.backends for s in b.sent]
    assert alerts(app) == [note] and app.live.on
    await app.session.close()


async def test_the_rest_of_it_after_a_breath_does_not_run_either():
    app = await listening(words="click it")
    await hears(app, *[LOUD] * 10)
    await app.send("voice_device_reopens")
    says(app, TAIL)
    await hears(app, *[QUIET] * SPEECH_ENDS, *SENTENCE)
    await answered(app, TAIL)
    assert requests(app) == []
    await app.session.close()


@pytest.mark.parametrize("quiet, runs", [(SPEECH_ENDS, False), (PAUSE_OVER, True)])
async def test_a_sentence_after_the_change_runs_once_its_start_was_surely_heard(quiet, runs):
    app = await listening()
    await app.send("voice_device_reopens")
    await hears(app, *[QUIET] * quiet, *SENTENCE)
    await answered(app, WHOLE)
    assert requests(app) == ([WHOLE] if runs else [])
    await app.session.close()


async def test_a_task_is_paused_only_when_the_user_was_speaking():
    app = await listening(Steerable([("Reading", "app.read()")] * 200, step_delay=SLOW))
    await app.start()
    await app.send("voice_device_reopens")
    assert not app.session._arbiter.paused
    await hears(app, *[QUIET] * PAUSE_OVER, *[LOUD] * 10)
    await app.send("voice_device_reopens")
    assert app.live._hands.paused()
    await hears(app, *[QUIET] * SPEECH_ENDS)
    assert app.live._hands.paused() and app.live._unsettled and len(alerts(app)) == 1
    await app.session.close()


@pytest.mark.parametrize("after, later", [(1.0, 1.5), (60.0, 0.0)])
async def test_only_a_reply_still_waiting_for_the_new_speaker_plays_later(after, later):
    now = [100.0]
    app = App(detector_factory=SpeechDetector, clock=lambda: now[0])
    await app.voice_on()
    await app.speak("what is a row")
    await app.backend.says(LiveEvent("audio", data=LOUD * 150))  # 2 s at 24 kHz
    ends = app.live._overlap.until
    now[0] += after
    await app.send("voice_device_reopens")
    now[0] += 1.5
    await hears(app, QUIET, QUIET)
    assert app.live._overlap.until == app.live._overlap.queued_until == pytest.approx(ends + later)
    await app.session.close()


async def test_with_voice_off_it_does_nothing():
    app = App()
    await app.send("voice_device_reopens")
    assert not app.of("live_voice")
    await app.session.close()
