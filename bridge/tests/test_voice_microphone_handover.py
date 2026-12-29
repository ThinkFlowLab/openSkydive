"""The microphone changes hands: what cloud voice does with a sentence that may have begun before it could hear."""

import asyncio
import json
import random
import threading
from array import array

import pytest

from openskydive_bridge import local_words
from openskydive_bridge.live_asr_chat import API_BASE_VARIABLE, CHAT_MODEL_VARIABLE, AsrChatLive
from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import CUT_CHAIN_S, HANDOVER_GAP_S, START_MISSED_EN, START_MISSED_ZH, UNDELIVERED_EN, says_again
from openskydive_bridge.speech_detect import SpeechDetector

from .test_live_asr_chat import ScriptedAsr, _chat_response, _mock_transport
from .test_live_voice import SLOW, App, FakeBackend, Steerable, _silero_stand_in, ear
from .test_live_voice_answer import asking
from .test_local_words import FakeSpotter, to_model
from .test_voice_activity import LOUD, QUIET, SPEECH_ENDS, activity, hears

TAIL = "delete the second note but open the first one"  # longer than a command: it would go to the model while it is said
WHOLE = f"do not {TAIL}"
SENTENCE = [LOUD] * 60 + [QUIET] * SPEECH_ENDS  # 1.2 s: longer than a click or a cough


async def opened(words, agent=None, spotter=None, **voice):
    app = App(agent, spotter=spotter or FakeSpotter(words), detector_factory=SpeechDetector, **voice)
    await app.voice_on()
    assert app.live._ready_spotter() is not None
    return app


def says(app, words):
    app.live._spotter.final = app.live._spotter.partial = words


async def answered(app, words):
    """The ear takes the sentence, if it was given one, for a request."""
    if app.backends and app.backend.on_event is not None:
        await app.backend.says(LiveEvent("heard", text=words), ear("request", words), LiveEvent("turn_done"))


def requests(app):
    return [e.fields["text"] for e in app.of("voice_request")]


def alerts(app):
    return [e.fields["text"] for e in app.of("voice_alert")]


@pytest.mark.parametrize("quiet", [0, 1, 10, 24])
async def test_a_sentence_already_under_way_as_the_microphone_opens_never_runs(quiet):
    app = await opened(TAIL)
    await hears(app, *[QUIET] * quiet, *SENTENCE)
    await answered(app, TAIL)
    assert requests(app) == [] and to_model(app) == []
    assert alerts(app) == [START_MISSED_EN]
    assert [e.fields for e in app.of("voice_intent")] == [
        {"intent": "start_task", "text": "", "heard": TAIL, "done": False, "note": START_MISSED_EN}]
    await app.session.close()


async def test_each_opening_of_the_microphone_starts_anew():
    app = await opened(TAIL)
    await hears(app, *[QUIET] * 40)
    await app.send("set_live_voice", on=False)
    await app.voice_on()
    await hears(app, *[QUIET] * 24, *SENTENCE)
    assert alerts(app) == [START_MISSED_EN]
    await app.session.close()


@pytest.mark.parametrize("again", [WHOLE, TAIL])
async def test_it_runs_once_it_is_said_again_however_soon(again):
    app = await opened(TAIL)
    await hears(app, *SENTENCE)
    says(app, again)
    await hears(app, *SENTENCE)
    await answered(app, again)
    assert requests(app) == [again]
    await app.session.close()


@pytest.mark.parametrize("before, words, again", [
    ("delete the second note", "do not delete the second note", True), ("Delete the second note.", "delete the second note", True),
    ("删除第二条", "不要删除第二条", True), ("open row 2", "please open row 2 now", True),
    ("send", "send it tomorrow", False), ("", "send it tomorrow", False), ("not", "delete it, not the other", False),
    ("delete the note", "delete the second note", False), ("the second note", "note the second", False), ("open row 2", "open row 3", False),
])
def test_only_the_same_words_together_and_in_order_are_a_repeat(before, words, again):
    assert says_again(words, before) is again


@pytest.mark.parametrize("quiet, runs", [(89, False), (90, True)])
async def test_with_no_quiet_heard_before_it_the_bridge_waits_for_more_than_a_pause(quiet, runs):
    app = App(spotter=FakeSpotter(WHOLE), detector_factory=SpeechDetector)
    await app.voice_on(voice_unheard=True)
    await hears(app, *[QUIET] * quiet, *SENTENCE)
    await answered(app, WHOLE)
    assert requests(app) == ([WHOLE] if runs else [])
    await app.session.close()


class DeafToTails(SpeechDetector):
    """As the Silero model at a handover: what sounds in the first 0.4 s is the end of a word, and no speech to it."""

    def _voiced(self, block):
        return super()._voiced(block) and self._blocks >= 20


TONE, SOFT, FAN = b"\x00\x10" * 320, b"\x80\x00" * 320, b"\x00\x01" * 320  # -18, -48 and -42 dBFS


@pytest.mark.parametrize("room", [QUIET, FAN])
@pytest.mark.parametrize("tail, pause, runs", [
    (8, 35, False), (8, 50, False), (8, 75, False), (8, 91, True),  # "do not", then 0.7, 1, 1.5 and more than 1.8 s
    (2, 50, False), (1, 50, True),  # one block is a click
    (0, 30, True),
])
async def test_the_end_of_a_word_as_the_microphone_opens_is_no_quiet(tail, pause, runs, room):
    app = App(spotter=FakeSpotter(TAIL), detector_factory=DeafToTails)
    await app.voice_on()
    await hears(app, *[TONE] * tail, *[room] * pause, *[LOUD] * 60, *[room] * SPEECH_ENDS)
    await answered(app, TAIL)
    assert requests(app) == ([TAIL] if runs else [])
    assert alerts(app) == ([] if runs else [START_MISSED_EN])
    if not runs:  # it asks once: said again, it runs
        await hears(app, *[LOUD] * 60, *[room] * SPEECH_ENDS)
        await answered(app, TAIL)
        assert requests(app) == [TAIL]
    await app.session.close()


def noise(db, ms, seed=1):
    """Noise as loud as this (dBFS)."""
    rng = random.Random(seed)
    return array("h", [round(rng.gauss(0, 32768 * 10 ** (db / 20))) for _ in range(16 * ms)]).tobytes()


async def asked_again(*sounds, unheard=False):
    """Whether a sentence is refused after these sounds, which are cut into blocks wherever they fall."""
    app = App(spotter=FakeSpotter(TAIL), detector_factory=DeafToTails)
    await app.voice_on(**({"voice_unheard": True} if unheard else {}))
    pcm = b"".join(sounds)
    await hears(app, *[pcm[at:at + 640] for at in range(0, len(pcm) - 639, 640)], *SENTENCE)
    await app.session.close()
    return alerts(app) == [START_MISSED_EN]


@pytest.mark.parametrize("ms", [300, 500, 900, 1100, 1500, None])
@pytest.mark.parametrize("db", [-50, -42])
async def test_a_room_that_grows_quieter_once_noise_is_suppressed_is_no_end_of_a_word(ms, db):
    """Windows' voice capture leaves the noise as it is for about a second, then takes 12 dB off it."""
    ms = ms or 1700
    assert not await asked_again(noise(db, ms), noise(db - 12, 1700 - ms))


@pytest.mark.parametrize("ms", [200, 500, 1100, 1700])
async def test_the_end_of_a_word_is_heard_in_such_a_room_too(ms):
    assert await asked_again(noise(-28, 60), noise(-50, ms - 60), noise(-62, 1700 - ms))


async def test_a_noise_that_comes_on_and_stays_is_no_end_of_a_word():
    assert not await asked_again(bytes(32 * 200), noise(-38, 800))
    assert not await asked_again(bytes(32 * 400), noise(-38, 700), noise(-50, 500))


@pytest.mark.parametrize("offset", [0, 5, 10, 15])
@pytest.mark.parametrize("sound, asks", [
    (noise(-28, 20), False),  # a key
    (noise(-28, 20) + noise(-47, 40), False),  # with its echo in the room, or in the noise suppression
    (noise(-28, 30), True), (noise(-28, 40), True), (noise(-28, 60), True), (noise(-28, 200), True),
])
async def test_a_click_is_told_by_how_long_it_lasts_wherever_the_blocks_begin(offset, sound, asks):
    room = noise(-60, 1000)
    assert await asked_again(room[:32 * (100 + offset)], sound, room) is asks


@pytest.mark.parametrize("ms, asks", [(20, False), (25, True)])
async def test_as_the_microphone_opens_even_the_very_last_of_a_word_counts(ms, asks):
    """Later on, 25 ms is a click."""
    room = noise(-60, 1000)
    assert await asked_again(noise(-28, ms), room) is asks
    assert not await asked_again(room[:32 * 100], noise(-28, ms), room)


async def test_the_soft_start_of_a_sentence_is_no_end_of_a_word_before_it():
    app = App(spotter=FakeSpotter(WHOLE), detector_factory=DeafToTails)
    await app.voice_on()
    await hears(app, *[QUIET] * 22)
    app.live._detector._blocks = 15  # it takes the first 0.1 s of the sentence for no speech
    await hears(app, *[TONE] * 5, *SENTENCE)
    assert alerts(app) == []
    await hears(app, *[QUIET] * 20, *SENTENCE)  # nor before the next one
    assert alerts(app) == []
    await app.session.close()


async def test_the_end_of_a_word_is_forgotten_once_the_microphone_is_turned_off():
    app = App(spotter=FakeSpotter(WHOLE), detector_factory=DeafToTails)
    await app.voice_on()
    await hears(app, *[TONE] * 8, *[QUIET] * 10)
    await app.send("set_live_voice", on=False)
    await app.voice_on()
    await hears(app, *[QUIET] * 40, *SENTENCE)
    assert alerts(app) == []
    await app.session.close()


async def test_the_end_of_a_word_said_softly_is_no_quiet_either():
    app = App(spotter=FakeSpotter(TAIL), detector_factory=DeafToTails)
    await app.voice_on()
    await hears(app, *[SOFT] * 8, *[QUIET] * 50, *SENTENCE)
    assert alerts(app) == [START_MISSED_EN]
    await app.session.close()


@pytest.mark.parametrize("quiet", [30, 100, 500])
async def test_a_sound_later_on_is_no_end_of_a_word_that_it_opened_in(quiet):
    app = App(spotter=FakeSpotter(WHOLE), detector_factory=DeafToTails)
    await app.voice_on()
    await hears(app, *[QUIET] * quiet)
    app.live._detector._blocks = 0  # it takes a key pressed now for no speech
    await hears(app, *[TONE] * 6, *[QUIET] * 40, *SENTENCE)
    assert alerts(app) == []
    await app.session.close()


async def test_nor_is_it_quiet_when_the_device_opens_again():
    app = App(spotter=FakeSpotter(TAIL), detector_factory=DeafToTails)
    await app.voice_on()
    await hears(app, *[QUIET] * 40, *SENTENCE)
    await app.send("voice_device_reopens")
    says(app, "open the last one")
    await hears(app, *[TONE] * 10, *[QUIET] * 82, *SENTENCE)
    assert alerts(app) == [START_MISSED_EN]
    await app.session.close()


async def test_a_sound_between_two_sentences_refuses_nothing():
    app = App(spotter=FakeSpotter(WHOLE), detector_factory=DeafToTails)
    await app.voice_on()
    await hears(app, *[QUIET] * 40, *SENTENCE)
    app.live._detector._blocks = 0  # deaf again: it takes the next sound for no speech
    await hears(app, *[TONE] * 8, *[QUIET] * 40, *SENTENCE)
    assert alerts(app) == []
    await app.session.close()


async def test_turned_on_with_no_word_of_it_a_moment_of_quiet_is_enough():
    app = App(spotter=FakeSpotter(WHOLE), detector_factory=SpeechDetector)
    app.live.turn_on()
    await hears(app, *[QUIET] * 25, *SENTENCE)
    await answered(app, WHOLE)
    assert requests(app) == [WHOLE]
    await app.session.close()


@pytest.mark.parametrize("gap, unheard", [(HANDOVER_GAP_S, False), (HANDOVER_GAP_S + 0.125, True)])
async def test_a_long_gap_between_the_microphones_counts_as_no_quiet_heard(gap, unheard):
    app = await opened(WHOLE)
    app.live._ready_at = 100.0
    app.live._clock = lambda: 100.0 + gap
    await hears(app, QUIET)
    assert app.live.unheard is unheard
    await app.session.close()


@pytest.mark.parametrize("after, refused", [(CUT_CHAIN_S, 9), (CUT_CHAIN_S + 0.125, 8)])
async def test_the_rest_of_a_cut_sentence_begins_within_ten_seconds_of_it(after, refused):
    app = await opened("one")
    for n in range(9):
        says(app, f"words of sentence {n}")
        app.live._clock = lambda at=100.0 + n * after / 8: at
        await hears(app, *SENTENCE)
    assert alerts(app).count(START_MISSED_EN) == refused
    await app.session.close()


async def test_talk_in_the_room_does_not_keep_refusing_for_ever():
    app = await opened("and then she said")
    now = app.live._clock()
    app.live._clock = lambda: now
    for n in range(20):
        says(app, f"and then she said {n} things more")
        await hears(app, *[LOUD] * 60)
        now += 1.2
        await hears(app, *[QUIET] * SPEECH_ENDS)
        now += 0.6
    refused = [text for text in alerts(app) if text == START_MISSED_EN]
    assert 1 <= len(refused) <= 7
    await app.session.close()


# How long each start is, spoken; what follows it is the request that must not run alone.
STARTS = {"do not": 0.35, "please don't": 0.5, "whatever you do, do not": 1.2}


@pytest.mark.parametrize("start", STARTS)
@pytest.mark.parametrize("pause", [0.3, 0.7, 1.0, 1.5])
async def test_a_paused_sentence_never_runs_without_its_start_whenever_the_microphone_opens(start, pause):
    """Dictation lets go in silence, and this microphone opens ``gap`` seconds later. The start is said from then on."""
    ran = []
    for gap in (0.1, 0.3, 0.5, 0.6, 1.0, 2.0):
        for begins in (n / 10 for n in range(round((gap + 0.6) * 10))):
            ends = begins + STARTS[start]
            if ends <= gap <= HANDOVER_GAP_S:
                continue  # all of it in a gap this short: neither microphone was open, and the bridge cannot know
            app = await opened("")  # a start without its first sounds has no words
            opening = app.live._clock()
            app.live._ready_at = opening - gap
            sound = [LOUD if begins <= t < ends or ends + pause <= t < ends + pause + 1.2 else QUIET
                     for t in (gap + 0.02 * n for n in range(round((ends + pause + 2.4) * 50)))]
            for n, block in enumerate(sound):
                if gap + 0.02 * n > ends + pause:
                    says(app, TAIL)
                app.live._clock = lambda at=opening + 0.02 * n: at
                app.live.feed(block)
                while not app.live._frames.empty():
                    await asyncio.sleep(0)
            await asyncio.sleep(0)
            if len(to_model(app)) and begins < gap + 0.5:
                ran.append((gap, begins))
            await app.session.close()
    assert ran == []


async def test_a_sentence_after_a_moment_of_quiet_runs():
    app = await opened(WHOLE)
    await hears(app, *[QUIET] * 25, *SENTENCE)
    await answered(app, WHOLE)
    assert requests(app) == [WHOLE] and alerts(app) == []
    await app.session.close()


async def test_a_whole_sentence_said_while_the_model_connects_reaches_it_from_its_start():
    connected = asyncio.Event()

    class Slow(FakeBackend):
        async def open(self, instructions, tools, on_event):
            await connected.wait()
            await super().open(instructions, tools, on_event)

    app = await opened(WHOLE, backend=Slow)
    await hears(app, *[QUIET] * 25, *[LOUD] * 30)
    connected.set()
    await hears(app, *[LOUD] * 30, *[QUIET] * SPEECH_ENDS)
    said = to_model(app)
    assert said[0] == ("speech_start",) and sum(piece[1] for piece in said if piece[0] == "audio") >= 60 * len(LOUD)
    await app.session.close()


async def test_the_rest_of_it_after_a_breath_never_runs_either():
    app = await opened("delete the second note")
    await hears(app, *SENTENCE)
    says(app, "but open the first one")
    await hears(app, *SENTENCE)
    await answered(app, "but open the first one")
    assert requests(app) == [] and to_model(app) == []
    await app.session.close()


async def test_the_local_ear_with_a_chat_server_gets_only_the_sentence_heard_from_its_start():
    asr, asked = ScriptedAsr([WHOLE]), []
    intent = {"id": "c1", "function": {"name": "intent", "arguments": json.dumps({"kind": "request", "evidence": WHOLE})}}
    transport = _mock_transport([_chat_response(calls=[intent])], asked)
    app = await opened(TAIL, backend=lambda: AsrChatLive({API_BASE_VARIABLE: "http://127.0.0.1:8000/v1", CHAT_MODEL_VARIABLE: "local-vlm"},
                                                         asr_factory=lambda: asr, transport=transport))
    await hears(app, *SENTENCE)
    assert (asr.chunks, asked, requests(app), alerts(app)) == ([], [], [], [START_MISSED_EN])
    says(app, WHOLE)
    await hears(app, *SENTENCE)
    async with asyncio.timeout(2):
        while not requests(app):
            await asyncio.sleep(0.01)
    assert requests(app) == [WHOLE] and len(asked) == 1 and len(asr.chunks[0]) >= 60 * len(LOUD)
    await app.session.close()


async def test_it_is_told_in_the_language_it_was_said_in():
    app = await opened("删除第二条备忘录")
    await hears(app, *SENTENCE)
    assert alerts(app) == [START_MISSED_ZH]
    await app.session.close()


async def test_a_noise_as_the_microphone_opens_says_nothing():
    app = await opened("")
    await hears(app, *[LOUD] * 5, *[QUIET] * 60)
    assert alerts(app) == [] and app.of("voice_intent") == []
    await app.session.close()


async def test_a_sentence_right_after_a_sound_with_no_words_may_be_its_rest_and_is_refused_once():
    """The recognizer has no words for a cut "do not", as it has none for a cough."""
    app = await opened("")
    await hears(app, *[LOUD] * 15, *[QUIET] * 35)
    says(app, TAIL)
    await hears(app, *SENTENCE)
    await answered(app, TAIL)
    assert requests(app) == [] and alerts(app) == [START_MISSED_EN]
    says(app, WHOLE)
    await hears(app, *SENTENCE)
    await answered(app, WHOLE)
    assert requests(app) == [WHOLE]
    await app.session.close()


@pytest.mark.parametrize("fails_at", ["accept", "finish"])
async def test_it_is_told_too_when_the_recognizer_fails_on_it(fails_at, monkeypatch):
    def broken(*_):
        raise RuntimeError("broken")

    spotter = FakeSpotter(TAIL)
    monkeypatch.setattr(spotter, fails_at, broken)
    app = await opened("", spotter=spotter)
    await hears(app, *SENTENCE)
    assert alerts(app) == [START_MISSED_EN] and to_model(app) == []
    await app.session.close()


async def test_without_the_recognizer_it_stays_here_too_and_is_told():
    app = App(detector_factory=SpeechDetector)
    await app.voice_on()
    await hears(app, *SENTENCE)
    assert to_model(app) == [] and alerts(app) == [START_MISSED_EN]
    await app.session.close()


async def test_said_over_a_running_task_it_keeps_the_task_paused():
    app = await opened("delete the second row", Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW))
    await app.start()
    await hears(app, *SENTENCE)
    assert app.session._arbiter.paused and app.session._agent.steered == [] and to_model(app) == []
    assert alerts(app) == [UNDELIVERED_EN]
    await app.session.close()


async def test_a_stop_in_it_still_pauses_at_once():
    app = await opened("stop", Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW))
    await app.start()
    await hears(app, *[LOUD] * 5)
    assert app.session._arbiter.holder == "voice"
    await app.session.close()


async def test_the_bar_hears_listening_only_once_a_sentence_would_be_taken_whole():
    app = await opened("")
    await hears(app, *[QUIET] * 25)
    assert activity(app) == []
    await hears(app, QUIET)
    assert activity(app) == [("listening", "")]
    await app.session.close()


async def test_voice_is_not_on_until_its_microphone_may_open(monkeypatch):
    """The bar's dictation keeps the microphone while the local models load."""
    monkeypatch.setattr(local_words, "available", lambda: True)
    ready = threading.Event()
    app = App(require_local=True, detector=_silero_stand_in(), spotter_factory=lambda: FakeSpotter() if ready.wait(2) else None)
    app.live.keep_open = frozenset({"gemini"})
    await app.send("set_live_voice", on=True)
    await asyncio.sleep(0.05)  # its connection opens meanwhile
    assert app.backends and [e.fields for e in app.of("live_voice")] == [
        {"voice_provider": "gemini", "on": False, "connected": False, "spent_usd": 0.0, "reason": "", "loading": True}]
    ready.set()
    await app.live._loading
    await asyncio.sleep(0)
    said = [e.type for e in app.events if e.type in ("live_voice", "voice_ready")]
    assert said == ["live_voice", "live_voice", "voice_ready"] and app.of("live_voice")[1].fields["on"] is True
    await app.session.close()


async def test_a_sentence_without_its_start_at_a_card_leaves_the_task_to_the_card():
    app = await asking()
    await app.live.speech_start(cut_in=True)
    await app.live.audio(LOUD)
    await app.live.speech_end()
    assert app.live._last_cut is not None and not app.live._hands.paused()
    await app.session.close()
