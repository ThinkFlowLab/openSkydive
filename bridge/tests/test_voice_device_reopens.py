"""The microphone or speaker changed (headphones on or off) and the app opens the new one: voice stays on, and a sentence
with a hole in it never runs, as the lost words may have been "do not"."""

import pytest

from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import START_MISSED_EN, START_MISSED_ZH
from openskydive_bridge.speech_detect import SpeechDetector
from openskydive_bridge.voice_overlap import Overlap

from .test_live_voice import SLOW, App, Steerable
from .test_local_words import FakeSpotter, to_model
from .test_voice_activity import LOUD, QUIET, SPEECH_ENDS, hears
from .test_voice_microphone_handover import SENTENCE, TAIL, WHOLE, alerts, answered, requests, says

PAUSE_OVER = 90  # blocks of quiet: longer than a pause inside a sentence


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
    await hears(app, LOUD)
    assert ("live_device_reopens", {"speaking": True}) in app.marks and (app.live._backend is None) is with_model
    says(app, "and now the rest")
    await hears(app, *[LOUD] * 60, *[QUIET] * SPEECH_ENDS)
    await answered(app, "and now the rest")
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


@pytest.mark.parametrize("breath", [0, SPEECH_ENDS])
async def test_the_same_words_on_both_sides_of_the_gap_do_not_run(breath):
    words = "delete the second note"  # "delete the second note, [no, do not] delete the second note"
    app = await listening(words=words)
    await hears(app, *[LOUD] * 60)
    await app.send("voice_device_reopens")
    await hears(app, *[QUIET] * breath, *SENTENCE)
    await answered(app, words)
    assert requests(app) == []
    await app.session.close()


async def test_nor_do_the_words_of_a_sentence_refused_before_it():
    words = "delete the second note"
    app = App(spotter=FakeSpotter(words), detector_factory=SpeechDetector)
    await app.voice_on()
    await hears(app, *SENTENCE)  # under way as the microphone opened
    assert alerts(app) == [START_MISSED_EN]
    await app.send("voice_device_reopens")
    await hears(app, *SENTENCE)
    await answered(app, words)
    assert requests(app) == []
    await app.session.close()


async def test_a_queue_that_overflows_after_the_gap_keeps_it():
    app = await listening()
    app.live.lost_microphone()
    for _ in range(app.live._frames.maxsize):  # the pump is stuck
        app.live.feed(QUIET)
    await hears(app, QUIET)
    assert app.live.unheard and ("live_device_reopens", {"speaking": False}) in app.marks
    await app.session.close()


@pytest.mark.parametrize("quiet, runs", [(SPEECH_ENDS, False), (PAUSE_OVER - 1, False), (PAUSE_OVER, True)])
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
    await hears(app, QUIET)
    assert not app.session._arbiter.paused and ("live_device_reopens", {"speaking": False}) in app.marks
    await hears(app, *[QUIET] * PAUSE_OVER, *[LOUD] * 10)
    await app.send("voice_device_reopens")
    await hears(app, *[QUIET] * SPEECH_ENDS)
    assert app.live._hands.paused() and app.live._unsettled and len(alerts(app)) == 1
    await app.session.close()


@pytest.mark.parametrize("before", [True, False])
async def test_a_stop_next_to_the_gap_still_pauses(before):
    app = await listening(Steerable([("Reading", "app.read()")] * 200, step_delay=SLOW), words="stop" if before else "uh")
    await app.start()
    said = [LOUD] * 10
    if before:
        for block in said:
            app.live.feed(block)  # still waiting here as the device stops
        await app.send("voice_device_reopens")
    else:
        await hears(app, *said)
        await app.send("voice_device_reopens")
        await hears(app, LOUD)
        await app.send("resume", task="t1")
        assert not app.live._hands.paused()
        says(app, "stop")
    await hears(app, *said)
    assert app.live._hands.paused() and any(event == "live_cut_at_once" for event, _ in app.marks)
    await app.session.close()


async def test_a_full_queue_does_not_lose_the_gap():
    app = await listening()
    for _ in range(app.live._frames.maxsize):
        app.live._frames.put_nowait(QUIET)
    await app.send("voice_device_reopens")
    await hears(app, *[QUIET] * SPEECH_ENDS, *SENTENCE)
    assert app.live.on and to_model(app) == [] and ("live_device_reopens", {"speaking": False}) in app.marks
    await app.session.close()


def test_a_player_that_never_played_has_nothing_to_delay():
    overlap = Overlap()
    overlap.delay(0.0, 5.0)
    assert overlap.until == 0.0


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


@pytest.mark.parametrize("with_voice", [True, False])
async def test_with_voice_off_it_does_nothing(with_voice):
    app = App(with_voice=with_voice)
    await app.send("voice_device_reopens")
    assert app.marks == [] and (not with_voice or app.live._frames.empty())
    await app.session.close()
