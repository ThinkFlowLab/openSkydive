"""The voice model took a sentence and never answered it (user feedback of 12-24, #529 and #556): the person's words come
back to the screen to be checked and sent, and nothing runs by itself. No network, model or sound."""

import asyncio

import pytest

from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import CLARIFY_HELD, NO_REPLY_EN, NO_REPLY_ZH

from .test_live_voice import SLOW, App, FakeBackend, Steerable, ear
from .test_voice_line_drops import CHANGE, HUM, HeardHere, answered, say, until

REQUEST, NEXT = "打开计算器", "打开备忘录"


async def silent(*sentences, running, transcript="", meanwhile=lambda app: None):
    """A sentence is said, the model says it has it (and maybe its words), and then nothing more."""
    app = App(Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW), backend=FakeBackend,
              spotter=HeardHere(*sentences), reply_timeout_s=0.2)
    await app.voice_on()
    if running:
        await app.start()
    await say(app)
    await until(lambda: app.live._pending)
    deaf = app.backend
    if transcript:
        await deaf.says(LiveEvent("heard", text=transcript))
    meanwhile(app)
    await until(lambda: ("live_no_reply" in [name for name, _ in app.marks]) and app.live._turn is None)
    return app, deaf


def drafts(app):
    return [e.fields["text"] for e in app.of("voice_request") if not e.fields["submit"]]


def started(app):
    return [e.fields["text"] for e in app.of("voice_request") if e.fields["submit"]]


def alerts(app):
    return [e.fields["text"] for e in app.of("voice_alert")]


@pytest.mark.parametrize("transcript", [REQUEST, ""])
async def test_a_request_that_got_no_reply_is_put_in_the_box_and_not_started(transcript):
    app, _ = await silent(REQUEST, running=False, transcript=transcript)
    assert drafts(app) == [REQUEST] and started(app) == []
    assert "没有收到回复" in alerts(app)[-1]
    await app.session.close()


@pytest.mark.parametrize("transcript", [CHANGE, ""])
async def test_a_change_that_got_no_reply_pauses_the_task_and_is_told_with_its_words(transcript):
    app, _ = await silent(CHANGE, running=True, transcript=transcript)
    told = app.of("voice_intent")[-1].fields
    assert app.session._arbiter.holder == "voice" and not app.session._agent.steered
    # The panel offers the words of exactly this pair of events for review (overlayState.ts).
    assert (told["intent"], told["done"], told["heard"]) == ("pause", True, CHANGE)
    assert alerts(app)[-1] == f"{told['note']}: “{CHANGE}”"
    await app.session.close()


def flagged(**fields):
    def change(app):
        for name, value in fields.items():
            setattr(app.live._pending[0], name, value)
    return change


def the_apps_own_voice(app):
    app.live._echo = lambda turn: True


def another_request_starts(app):
    app.live._starting = lambda: True


def another_request_waits(app):
    app.live._deferred.append((99, app.live._task_epoch, NEXT, NEXT))


@pytest.mark.parametrize("meanwhile", [
    flagged(faint=True), flagged(handled=True), flagged(joined=True), flagged(called=True), flagged(withheld=True),
    flagged(intents=["pause"]), flagged(reply_bytes=640), the_apps_own_voice,
], ids=["faint", "handled", "joined", "called", "withheld", "held", "answered aloud", "echo"])
async def test_only_a_request_that_got_nothing_goes_in_the_box(meanwhile):
    app, _ = await silent(REQUEST, running=False, meanwhile=meanwhile)
    assert drafts(app) == [] and not [text for text in alerts(app) if "没有收到回复" in text]
    await app.session.close()


@pytest.mark.parametrize("meanwhile", [another_request_starts, another_request_waits])
async def test_with_another_request_on_its_way_the_words_are_told_and_not_put_in_the_box(meanwhile):
    app, _ = await silent(REQUEST, running=False, meanwhile=meanwhile)
    assert drafts(app) == [] and alerts(app)[-1] == f"{NO_REPLY_ZH}: “{REQUEST}”"
    await app.session.close()


async def test_a_change_whose_task_ends_during_the_wait_is_not_lost():
    app = App(Steerable([("Reading", "app.read()")], step_delay=0.3), spotter=HeardHere(CHANGE), reply_timeout_s=1.0)
    await app.voice_on()
    await app.start()
    await say(app)
    await until(lambda: app.live._pending)
    app.live._hands.release_soft_hold()  # the step under way ends the task
    await until(lambda: app.of("done") and "live_no_reply" in [name for name, _ in app.marks])
    assert drafts(app) == [CHANGE] and started(app) == []
    await app.session.close()


async def test_every_sentence_said_during_the_silence_comes_back_once():
    app = App(spotter=HeardHere(REQUEST, REQUEST, NEXT), reply_timeout_s=0.5)
    await app.voice_on()
    for _ in range(3):
        await say(app)
        await until(lambda: app.live._pending and app.live._pending[-1].spoken)
    await until(lambda: "live_no_reply" in [name for name, _ in app.marks])
    assert drafts(app) == [f"{REQUEST}，{NEXT}"] and started(app) == []
    await app.session.close()


async def test_a_request_said_over_the_apps_voice_comes_back_too():
    app, _ = await silent(REQUEST, running=False, meanwhile=flagged(overlapped=True))
    assert drafts(app) == [REQUEST]
    await app.session.close()


async def test_a_change_to_a_finished_task_is_told_and_not_joined_to_a_new_request():
    app = App(spotter=HeardHere(CHANGE, NEXT), reply_timeout_s=0.5)
    await app.voice_on()
    await say(app)
    await until(lambda: app.live._pending)
    app.live.forget()  # the task that it was for ends
    await say(app)
    await until(lambda: "live_no_reply" in [name for name, _ in app.marks])
    assert drafts(app) == [NEXT] and CHANGE in alerts(app)[-1] and NEXT in alerts(app)[-1]
    await app.session.close()


async def test_the_apps_own_voice_over_a_task_is_not_offered_as_a_change():
    app, _ = await silent(CHANGE, running=True, meanwhile=the_apps_own_voice)
    assert app.session._arbiter.holder == "voice" and alerts(app) == []
    await app.session.close()


async def test_english_words_are_told_in_english():
    app, _ = await silent("OPEN THE CALCULATOR", running=False)
    assert alerts(app)[-1] == f"{NO_REPLY_EN}: “OPEN THE CALCULATOR”"
    await app.session.close()


@pytest.mark.parametrize("told", ["failed", "connect_failed"])
async def test_a_reason_already_told_is_not_told_again(told):
    app, _ = await silent(REQUEST, running=False, meanwhile=flagged(**{told: True}))
    assert alerts(app) == [] and drafts(app) == []
    await app.session.close()


async def test_after_which_one_the_question_stays_and_no_words_are_offered():
    app, _ = await silent(CHANGE, running=True, meanwhile=flagged(asked=True))
    assert app.of("voice_intent")[-1].fields["note"] == CLARIFY_HELD and alerts(app) == []
    await app.session.close()


async def test_a_sound_with_no_words_over_a_task_keeps_it_paused_without_quoting_anything():
    app, _ = await silent("", running=True)
    assert app.session._arbiter.holder == "voice" and alerts(app) == []
    assert app.of("voice_intent")[-1].fields["heard"] == ""
    await app.session.close()


async def test_a_reply_that_comes_after_all_starts_nothing():
    app, deaf = await silent(REQUEST, running=False, transcript=REQUEST)
    await deaf.on_event(ear("request", REQUEST))
    await deaf.on_event(LiveEvent("turn_done"))
    await asyncio.sleep(0.02)
    assert started(app) == []
    await app.session.close()


async def test_the_next_sentence_is_taken_as_usual():
    app, _ = await silent(REQUEST, NEXT, running=False)
    await say(app)
    await answered(app, NEXT, ear("request", NEXT))
    assert started(app) == [NEXT]
    await app.session.close()


@pytest.mark.parametrize("sound", ["", HUM])
async def test_a_noise_or_a_hum_puts_nothing_in_the_box(sound):
    app, _ = await silent(sound, running=False)
    assert drafts(app) == [] and alerts(app) == []
    await app.session.close()
