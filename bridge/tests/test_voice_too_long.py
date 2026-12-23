"""One sentence that goes on: up to ``MAX_SPEECH_S`` it goes to the model whole. Past that none of it runs, and what the
user goes on saying stays on this computer: as a sentence of its own it would replace the first part, and Gemini would
lose both (2026-12-23). A "stop" in it is still heard."""

from dataclasses import replace

import pytest

from openskydive_bridge.arbiter import voice_pause
from openskydive_bridge.live_gemini import GeminiLive
from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import (MAX_KEPT_HERE_S, MAX_SPEECH_S, START_MISSED_EN, TOO_LONG_EN, TOO_LONG_ZH,
                                           UNREPORTED_REPLY_USD, _Turn)
from openskydive_bridge.speech_detect import SpeechDetector

from .fake_gemini_live import Call, gemini
from .test_live_voice import SLOW, App, Steerable
from .test_live_voice_answer import asking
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


async def test_a_long_request_reaches_gemini_whole_and_runs_once():
    seconds = 34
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
    assert requests(app) == [] and alerts(app) == [TOO_LONG_EN]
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
    (told,) = alerts(app)
    assert told.startswith(note)
    await app.session.close()


async def test_in_a_pause_it_is_told_too():
    app, clock = await listening(running=True)
    app.session._arbiter.signal(voice_pause(), running=True)
    await hears(app, clock, talk(OVER) + [QUIET] * SPEECH_ENDS)
    assert len(alerts(app)) == 1 and app.live._unsettled
    await app.session.close()


async def test_the_bar_says_it_once_however_long_the_room_is_loud():
    app, clock = await listening()
    await hears(app, clock, talk(OVER + 2 * MAX_KEPT_HERE_S + 5))
    assert alerts(app) == [TOO_LONG_EN]
    await app.session.close()


async def test_a_short_sentence_just_after_it_is_not_called_too_long():
    app, clock = await listening()
    await hears(app, clock, talk(OVER) + [QUIET] * 30 + talk(3) + [QUIET] * SPEECH_ENDS)
    assert alerts(app) == [TOO_LONG_EN, START_MISSED_EN]
    await app.session.close()


@pytest.mark.parametrize("resumed", [False, True])
async def test_a_task_that_goes_on_in_a_loud_room_can_be_stopped_as_soon_as_before(resumed):
    spotter = FakeSpotter(WORDS)
    app, clock = await listening(running=resumed, spotter=spotter)
    await hears(app, clock, talk(5))
    await (app.send("resume", task="t1") if resumed else app.start())
    assert app.live._runs_freely()
    spotter.final = spotter.partial = f"{WORDS} stop"  # in one sentence with the talk, it is no command
    await hears(app, clock, talk(MAX_KEPT_HERE_S - 6))
    assert app.live._runs_freely()
    await hears(app, clock, talk(3))
    assert app.live._hands.paused()
    await app.session.close()


async def test_resumed_in_a_room_that_stays_loud_the_task_is_paused_again_and_the_bar_says_so():
    app, clock = await listening(running=True, spotter=FakeSpotter(WORDS))
    await hears(app, clock, talk(OVER))
    await app.send("resume", task="t1")
    assert app.live._runs_freely() and len(alerts(app)) == 1
    await hears(app, clock, talk(MAX_KEPT_HERE_S))
    assert app.live._hands.paused() and len(alerts(app)) == 2
    await app.session.close()


@pytest.mark.parametrize("source", ["user_input", "button"])
async def test_a_task_paused_by_hand_leaves_a_sentence_its_full_length(source):
    app, clock = await listening(running=True)
    app.session._arbiter.signal(replace(voice_pause(), source=source), running=True)
    await hears(app, clock, talk(MAX_KEPT_HERE_S + 5))
    assert app.session._arbiter.holder == source and not app.live._turn.withheld
    await app.session.close()


async def test_reaching_the_spending_cap_with_it_leaves_the_task_paused():
    app, clock = await listening(running=True, cap=UNREPORTED_REPLY_USD)
    await hears(app, clock, talk(OVER))
    assert not app.live.on and app.live._hands.paused()
    await app.session.close()


async def test_a_reply_after_it_is_billed_when_the_model_does_not_say_its_cost():
    app, clock = await listening()
    await hears(app, clock, talk(OVER) + [QUIET] * 100 + talk(3) + [QUIET] * SPEECH_ENDS)
    await app.backend.says(LiveEvent("turn_done"))
    assert app.live.spent_usd == pytest.approx(2 * UNREPORTED_REPLY_USD)
    await app.session.close()


@pytest.mark.parametrize("seconds, told", [(MAX_KEPT_HERE_S + 5, []), (OVER, [TOO_LONG_EN])])
async def test_at_a_card_a_loud_room_leaves_the_answer_to_the_button(seconds, told):
    clock = [0.0]
    app = await asking()
    app.live._detector, app.live._clock = SpeechDetector(), lambda: clock[0]
    await hears(app, clock, [QUIET] * SPEECH_ENDS + talk(seconds))
    assert alerts(app) == told and not app.live._hands.paused()
    await app.send("answer", task="t1", id=app.of("confirm")[0].fields["id"], allow=True)
    await until(lambda: app.of("done"))
    assert app.of("done")[0].fields["steps"] == 1, "the allowed step ran"
    await app.session.close()


async def test_a_sentence_after_a_pause_at_the_limit_is_never_dropped_in_silence():
    app, clock = await listening()
    await hears(app, clock, talk(MAX_SPEECH_S - 0.2) + [QUIET] * 40 + talk(3) + [QUIET] * SPEECH_ENDS)
    assert alerts(app) == [TOO_LONG_EN, START_MISSED_EN]
    await app.session.close()


@pytest.mark.parametrize("pause, runs_on", [(0.48, True), (0.5, False)])  # half a second of quiet ends a sentence
async def test_only_what_follows_with_no_pause_is_the_rest_of_it(pause, runs_on):
    app, _ = await listening()
    assert app.live._runs_on(_Turn(2, began=1.0 + pause), _Turn(1, broken_off=True, ended=1.0)) is runs_on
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
