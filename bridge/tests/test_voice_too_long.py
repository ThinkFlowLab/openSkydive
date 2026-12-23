"""One sentence that goes on: up to ``MAX_SPEECH_S`` it goes to the model whole. Past that none of it runs, and what the
user goes on saying stays on this computer: as a sentence of its own it would replace the first part, and Gemini would
lose both (2026-12-23). A "stop" in it is still heard."""

import pytest

from openskydive_bridge.arbiter import voice_pause
from openskydive_bridge.live_gemini import GeminiLive
from openskydive_bridge.live_voice import MAX_KEPT_HERE_S, MAX_SPEECH_S, TOO_LONG_EN, TOO_LONG_ZH
from openskydive_bridge.speech_detect import SpeechDetector

from .fake_gemini_live import Call, gemini
from .test_live_voice import SLOW, App, Steerable
from .test_local_words import FakeSpotter
from .test_voice_activity import LOUD, QUIET, SPEECH_ENDS
from .test_voice_replaced_sentence import until

WORDS = "open the calculator and add these"
BLOCK_S = 0.02
OVER = round(MAX_SPEECH_S + 4)


def alerts(app):
    return [event.fields["text"] for event in app.of("voice_alert")]


def requests(app):
    return [event.fields["text"] for event in app.of("voice_request")]


async def listening(running=False, **voice):
    clock = [0.0]
    app = App(Steerable([("Reading", "app.read()")] * 200, step_delay=SLOW), detector=SpeechDetector(),
              clock=lambda: clock[0], **voice)
    await app.voice_on(voice_provider="gemini")
    if running:
        await app.start()
    await hears(app, clock, [QUIET] * SPEECH_ENDS)
    return app, clock


async def hears(app, clock, blocks):
    for block in blocks:
        await app.live.listen(block)
        clock[0] += BLOCK_S


def talk(seconds):
    return [LOUD] * round(seconds / BLOCK_S)


@pytest.mark.parametrize("seconds", [34, MAX_SPEECH_S - 1])
async def test_a_long_request_reaches_gemini_whole_and_runs_once(seconds):
    async with gemini(lambda turn: [Call("intent", {"kind": "request", "evidence": WORDS})]) as server:
        server.transcribe = lambda _: WORDS
        app, clock = await listening()
        app.live.providers = {"gemini": lambda: GeminiLive({"GEMINI_API_KEY": "k"}, url=server.url)}
        await app.voice_on(voice_provider="gemini")
        await hears(app, clock, [QUIET] * SPEECH_ENDS + talk(seconds) + [QUIET] * SPEECH_ENDS)
        await until(lambda: requests(app))
        (turn,) = server.last.turns
        assert len(turn.audio) >= seconds * 32000 and requests(app) == [WORDS] and alerts(app) == []
        await app.session.close()


async def test_past_the_limit_nothing_runs_and_the_bar_says_why():
    app, clock = await listening()
    await hears(app, clock, talk(OVER) + [QUIET] * SPEECH_ENDS)
    sent = [s for backend in app.backends for s in backend.sent]
    assert ("speech_end",) not in sent and sent.count(("speech_start",)) == 1, "the rest is no sentence of its own"
    assert requests(app) == [] and set(alerts(app)) == {TOO_LONG_EN}
    assert app.live._turn is None and app.live.on and app.live.spent_usd > 0
    await app.session.close()


async def test_a_sentence_of_just_the_limit_goes_on():
    app, clock = await listening()
    await hears(app, clock, talk(1))
    turn, clock[0] = app.live._turn, app.live._speech_started + MAX_SPEECH_S
    await app.live.listen(LOUD)
    assert app.live._turn is turn and not turn.withheld
    clock[0] += 0.01
    await app.live.listen(LOUD)
    assert turn.withheld and turn.spoken
    await app.session.close()


@pytest.mark.parametrize("quiet, sent", [(24, 0), (25, 1)])
async def test_after_a_loud_slow_line_only_a_sentence_heard_from_its_start_is_sent(quiet, sent):
    app, clock = await listening()
    await hears(app, clock, talk(1))
    app.live._fell_behind()
    clock[0] = app.live._speech_started + MAX_KEPT_HERE_S + 0.01
    await hears(app, clock, [LOUD] + [QUIET] * quiet + talk(3) + [QUIET] * SPEECH_ENDS)
    assert [s for backend in app.backends for s in backend.sent].count(("speech_end",)) == sent
    await app.session.close()


async def test_the_next_sentence_goes_to_the_model():
    app, clock = await listening()
    await hears(app, clock, talk(OVER) + [QUIET] * 100 + talk(3) + [QUIET] * SPEECH_ENDS)
    assert app.backend.sent.count(("speech_end",)) == 1
    await app.session.close()


@pytest.mark.parametrize("words, note", [(WORDS, TOO_LONG_EN), ("打开计算器然后把这些数加起来", TOO_LONG_ZH)])
async def test_over_a_running_task_it_stays_paused_and_continue_alone_does_not_go_on(words, note):
    app, clock = await listening(running=True, spotter=FakeSpotter(words))
    await hears(app, clock, talk(MAX_SPEECH_S - 1))
    assert not app.live._hands.paused()
    await hears(app, clock, talk(2))
    assert app.live._hands.paused(), "held at once, not when the user stops"
    await hears(app, clock, talk(3) + [QUIET] * SPEECH_ENDS)
    assert app.live._hands.paused() and app.session._agent.steered == [] and app.live._unsettled
    assert alerts(app) and all(told.startswith(note) for told in alerts(app))
    await app.session.close()


async def test_in_a_pause_it_is_told_too():
    app, clock = await listening(running=True)
    app.session._arbiter.signal(voice_pause(), running=True)
    await hears(app, clock, talk(OVER) + [QUIET] * SPEECH_ENDS)
    assert alerts(app) and app.live._unsettled
    await app.session.close()


async def loud_past_the_limit(app, clock):
    await hears(app, clock, talk(OVER))


async def loud_on_a_slow_line(app, clock):
    await hears(app, clock, talk(1))
    app.live._fell_behind()
    await hears(app, clock, talk(OVER))


@pytest.mark.parametrize("loud", [loud_past_the_limit, loud_on_a_slow_line])
@pytest.mark.parametrize("running", [False, True])
async def test_in_a_loud_room_a_stop_still_pauses_the_task(loud, running):
    spotter = FakeSpotter(WORDS)
    app, clock = await listening(running=running, spotter=spotter)
    await loud(app, clock)
    if running:
        await app.send("resume", task="t1")
    else:
        await app.start()
    assert not app.live._hands.paused()
    spotter.final = spotter.partial = "stop"
    await hears(app, clock, talk(MAX_KEPT_HERE_S + 1))
    assert app.live._hands.paused()
    await app.session.close()
