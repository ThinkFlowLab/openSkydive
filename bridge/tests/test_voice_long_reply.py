"""A reply that comes much faster than it plays: all of it goes to the player, and the bridge knows until when it is heard."""
import asyncio
import base64

import pytest

from openskydive_bridge import live_voice
from openskydive_bridge.fake_agent import FakeAgent
from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.speech_detect import SpeechDetector
from openskydive_bridge.voice_overlap import PLAYER_MAX_S, Overlap

from .test_live_voice import SLOW, App, FakeBackend, ear, kept_open
from .test_local_words import FakeSpotter
from .test_live_voice_answer import SEND, Overlay, FakeQwen, until
from .test_voice_activity import LOUD, QUIET, activity, hears

SPEECH, PAUSE = b"\x00\x10" * 24, b"\0\0" * 24  # 1 ms of a reply


class Clock:
    now = 100.0

    def __call__(self):
        return self.now


def played(app):
    return b"".join(base64.b64decode(e.fields["pcm"]) for e in app.of("voice_audio"))


async def more(app, clock, reply, *, packet_ms, speed=4):
    for start in range(0, len(reply), 48 * packet_ms):
        await app.backend.says(LiveEvent("audio", data=reply[start:start + 48 * packet_ms]))
        clock.now += packet_ms / 1000 / speed


async def replies(clock, reply, *, packet_ms, speed=4, **voice):
    """Voice on, one sentence said, and ``reply`` to it received at ``speed`` times the speed it is spoken at."""
    app = App(clock=clock, detector_factory=SpeechDetector, spotter=FakeSpotter("说一下今天的安排"), **voice)
    await app.voice_on()
    await app.speak("说一下今天的安排")
    await more(app, clock, reply, packet_ms=packet_ms, speed=speed)
    return app


@pytest.mark.parametrize("packet_ms", [20, 100, 400])
async def test_a_hum_far_into_a_long_reply_does_not_cut_it_and_a_sentence_does(packet_ms):
    clock = Clock()
    reply = (SPEECH * 3000 + PAUSE * 800) * 8  # 30.4 s: eight sentences with a pause after each
    app = await replies(clock, reply, packet_ms=packet_ms)
    await app.backend.says(LiveEvent("turn_done"))
    assert played(app) == reply
    clock.now = 100 + 28  # the last sentence is being said
    await hears(app, *[QUIET] * 100)  # the microphone opened long after voice was ready
    assert activity(app)[-1][0] == "speaking"
    cuts = len(app.of("voice_cut"))
    app.live._spotter.final = app.live._spotter.partial = "嗯"
    await hears(app, *[LOUD] * 4, *[QUIET] * 26)
    assert len(app.of("voice_cut")) == cuts
    app.live._spotter.final = app.live._spotter.partial = "换成上个月的记录"
    await hears(app, *[LOUD] * 40)
    assert len(app.of("voice_cut")) == cuts + 1
    await app.session.close()


async def test_the_app_s_own_words_near_the_end_of_a_long_reply_are_its_echo():
    clock = Clock()
    app = await replies(clock, (SPEECH * 3000 + PAUSE * 800) * 4, packet_ms=100)  # 15.2 s
    await app.backend.says(LiveEvent("said", text="它也是最大的城市。"), LiveEvent("turn_done"))
    clock.now = 100 + 14
    await app.speak("它也是最大的城市")
    await app.backend.says(ear("request", "它也是最大的城市"), LiveEvent("turn_done"))
    assert not app.of("voice_request")
    clock.now = 100 + 16  # the reply is over: the same words are the user's
    await app.speak("它也是最大的城市")
    await app.backend.says(ear("request", "它也是最大的城市"), LiveEvent("turn_done"))
    assert len(app.of("voice_request")) == 1
    await app.session.close()


async def test_nothing_of_the_old_reply_is_sent_to_the_player_after_a_cut():
    clock = Clock()
    app = await replies(clock, SPEECH * 10_000, packet_ms=100)
    await hears(app, *[QUIET] * 100)
    app.live._spotter.final = app.live._spotter.partial = "换成上个月的记录"
    await hears(app, *[LOUD] * 40)
    await more(app, clock, SPEECH * 10_000, packet_ms=100)
    after = [e.type for e in app.events[max(n for n, e in enumerate(app.events) if e.type == "voice_cut"):]]
    assert "voice_audio" not in after
    assert app.live._overlap.until == 0.0
    await app.session.close()


async def test_a_reply_too_long_to_wait_ends_early_is_logged_once_and_the_next_one_plays():
    clock = Clock()
    reply = SPEECH * int((PLAYER_MAX_S + 60) * 1000)  # 11.5 MB in 1200 packets
    app = await replies(clock, reply, packet_ms=200, speed=100)
    kept = played(app)
    assert reply.startswith(kept) and PLAYER_MAX_S - 1 < len(kept) / 48000 <= PLAYER_MAX_S + 3
    assert [fields for event, fields in app.marks if event == "live_reply_too_long"] == [{"kept_s": PLAYER_MAX_S}]
    assert 0 <= app.live._overlap.until - clock.now <= PLAYER_MAX_S
    clock.now = app.live._overlap.until
    await more(app, clock, SPEECH * 1000, packet_ms=200)
    assert len(played(app)) == len(kept) + 48000
    await app.session.close()


async def test_a_connection_is_not_closed_as_idle_while_its_reply_still_plays(monkeypatch):
    monkeypatch.setattr(live_voice, "KEEP_TICK_S", 0.01)
    clock = Clock()
    app = await replies(clock, SPEECH * 90_000, packet_ms=200, speed=10, idle=60.0)
    await app.backend.says(LiveEvent("turn_done"))
    cuts = len(app.of("voice_cut"))
    app.live._idle.cancel()
    clock.now = 100 + 80
    app.live._idle = asyncio.create_task(app.live._close_when_idle())
    await asyncio.sleep(0.12)
    assert not app.backend.closed and len(app.of("voice_cut")) == cuts
    clock.now = app.live._overlap.until + live_voice.ECHO_TAIL_S - 0.01  # its echo may still come
    await asyncio.sleep(0.05)
    assert not app.backend.closed
    clock.now += 0.01
    await asyncio.sleep(0.12)
    assert app.backend.closed
    await app.session.close()


async def test_a_kept_open_connection_is_renewed_only_once_its_reply_was_heard(monkeypatch):
    class Limited(FakeBackend):
        renew_after_s = 0.05

    clock = Clock()
    app = await kept_open(monkeypatch, backend=Limited)
    app.live._clock = clock
    first = app.backend
    app.live._overlap.until = clock.now + 1
    await asyncio.sleep(0.2)
    assert not first.closed and app.backend is first
    clock.now = app.live._overlap.until
    await asyncio.sleep(0.1)
    assert first.closed
    await app.session.close()


def test_exactly_the_limit_waits_and_one_packet_more_waits_for_the_rest_to_be_played():
    overlap, second = Overlap(), SPEECH * 1000
    room = PLAYER_MAX_S - 0.16  # the margin before the first sound
    assert overlap.playback(SPEECH * round(room * 1000), 0.0) and not overlap.full
    assert overlap.until == overlap.queued_until == PLAYER_MAX_S
    assert overlap.playback(second, 0.5) == b"" and overlap.full
    assert overlap.playback(PAUSE, 100.0) == b"" and overlap.full  # there is room, but words in between are gone
    assert overlap.playback(second, PLAYER_MAX_S) == second and not overlap.full


async def test_one_packet_longer_than_the_limit_is_left_out_and_logged():
    app = await replies(Clock(), SPEECH * 200_000, packet_ms=200_000)
    assert not app.of("voice_audio") and [event for event, _ in app.marks].count("live_reply_too_long") == 1
    await app.session.close()


class Reads(FakeQwen):
    async def say(self, text):
        self.sent.append(("say", text))


READING = SPEECH * 30_000


PAY = ("Pay the invoice", "app.element(6).click()")


async def reading(clock, steps=(SEND, PAY), backend=Reads):
    """A card is open and its question, 30 s long, is on its way; another card comes after it."""
    app = App(FakeAgent(list(steps)), backend=backend, clock=clock)
    app.live.providers = {"qwen": app.live._factory}
    app.overlay = Overlay(app)
    await app.send("set_live_voice", on=True, voice_provider="qwen", voice_answers=True)
    await app.live._connect()
    await app.start()
    await until(app, "confirm")
    await asyncio.sleep(0.02)
    return app


def said(app):
    return [sent[1] for sent in app.backend.sent if sent[0] == "say"]


async def closes(app, how):
    match how:
        case "stop":
            await app.send("stop", task="t1")
        case _:
            await app.send("answer", task="t1", id=app.of("confirm")[0].fields["id"], allow=how == "allow")
    await asyncio.sleep(0.02)


@pytest.mark.parametrize("how", ["allow", "skip", "stop"])
async def test_a_card_that_closes_ends_the_reading_of_its_question(how):
    clock = Clock()
    app = await reading(clock)
    await more(app, clock, READING, packet_ms=200)
    await app.backend.says(LiveEvent("turn_done"))
    before = len(app.events)
    await closes(app, how)
    assert any(e.type == "voice_cut" for e in app.events[before:]) and app.live._overlap.until <= clock.now
    await app.session.close()


async def test_the_next_question_is_read_at_once_and_a_yes_then_is_for_it():
    clock = Clock()
    app = await reading(clock)
    await more(app, clock, READING, packet_ms=200)
    await app.backend.says(LiveEvent("turn_done"))
    await closes(app, "allow")
    await until(app, "confirm", 2)
    await asyncio.sleep(0.02)
    first, second = app.of("confirm")
    assert [q.fields["question"] in text for q, text in zip((first, second), said(app))] == [True, True]
    await more(app, clock, SPEECH * 1000, packet_ms=200)
    assert app.live._overlap.until < clock.now + 1  # nothing of the first question is ahead of it
    await app.backend.says(LiveEvent("turn_done"))
    clock.now += 5
    await app.speak("可以的没问题")
    await app.backend.says(ear("answer", "可以的没问题", answer="allow"), LiveEvent("turn_done"))
    assert [e.fields["id"] for e in app.of("voice_answer")] == [second.fields["id"]]
    await app.session.close()


async def test_a_yes_over_the_reading_is_for_the_question_being_read():
    clock = Clock()
    app = await reading(clock)
    app.session._asked_grave = False
    await more(app, clock, READING, packet_ms=200)
    await app.backend.says(LiveEvent("said", text=app.of("confirm")[0].fields["question"]), LiveEvent("turn_done"))
    await app.speak("可以的没问题")
    await app.backend.says(ear("answer", "可以的没问题", answer="allow"), LiveEvent("turn_done"))
    assert [e.fields["id"] for e in app.of("voice_answer")] == [app.of("confirm")[0].fields["id"]]
    await app.session.close()


async def test_a_question_answered_before_its_reading_came_is_not_read():
    clock = Clock()
    app = await reading(clock)
    await closes(app, "allow")
    await more(app, clock, READING, packet_ms=200)
    assert not app.of("voice_audio")
    await app.session.close()


async def test_a_card_that_closes_with_no_other_after_it_leaves_an_answer_to_the_user_playing():
    clock = Clock()
    app = await reading(clock, steps=(SEND, ("Reading", "app.read()"), ("Reading", "app.read()")))
    app.session._agent._step_delay = SLOW  # it goes on for long after that card
    await app.backend.says(LiveEvent("turn_done"))
    await app.speak("what is in this message?")
    await more(app, clock, SPEECH * 10_000, packet_ms=200)
    before = len(app.of("voice_cut"))
    await closes(app, "allow")
    assert len(app.of("voice_cut")) == before and app.live._overlap.until > clock.now
    await app.session.close()


@pytest.mark.parametrize("after_s, allowed", [(0.3, 0), (0.6, 1)])
async def test_the_echo_of_a_reading_that_was_stopped_is_no_yes_to_the_next_card(after_s, allowed):
    clock = Clock()
    app = await reading(clock)
    await app.backend.says(LiveEvent("said", text="要发送这条消息吗？可以的没问题就说可以"))
    await more(app, clock, READING, packet_ms=200)
    await app.backend.says(LiveEvent("turn_done"))
    await closes(app, "allow")
    await until(app, "confirm", 2)
    await asyncio.sleep(0.02)
    await app.backend.says(LiveEvent("turn_done"))
    clock.now += after_s  # the speaker's last sound reaches the microphone a little later
    await app.speak("可以的没问题")
    await app.backend.says(ear("answer", "可以的没问题", answer="allow"), LiveEvent("turn_done"))
    assert len(app.of("voice_answer")) == allowed
    await app.session.close()


@pytest.mark.parametrize("at_s, allowed", [(4, 0), (15, 0), (20.4, 0), (21, 1)])
async def test_the_app_s_own_words_late_in_a_waiting_reply_allow_no_card(at_s, allowed):
    clock = Clock()
    app = await reading(clock)  # the card stays open while the user asks about it
    await app.backend.says(LiveEvent("turn_done"))
    await app.speak("what is in this message?")
    await app.backend.says(LiveEvent("said", text="这是给安娜的回复，内容可以的没问题"))
    began = clock.now
    await more(app, clock, SPEECH * 20_000, packet_ms=100)
    await app.backend.says(LiveEvent("turn_done"))
    clock.now = began + at_s
    await app.speak("可以的没问题")
    await app.backend.says(ear("answer", "可以的没问题", answer="allow"), LiveEvent("turn_done"))
    assert len(app.of("voice_answer")) == allowed
    await app.session.close()


async def test_a_card_that_closes_once_its_question_was_heard_out_cuts_nothing():
    clock = Clock()
    app = await reading(clock)
    await more(app, clock, SPEECH * 1000, packet_ms=200)
    await app.backend.says(LiveEvent("turn_done"))
    clock.now, cuts = app.live._overlap.until, len(app.of("voice_cut"))
    await closes(app, "allow")
    assert len(app.of("voice_cut")) == cuts
    await app.session.close()


@pytest.mark.parametrize("made", ["whole", "half"])
@pytest.mark.parametrize("backend", [Reads, FakeQwen])
@pytest.mark.parametrize("after_s, allowed", [(0.3, 0), (0.6, 1), (4, 1), (8, 1)])
async def test_a_new_card_ends_an_answer_about_the_one_before(backend, made, after_s, allowed):
    clock = Clock()
    app = await reading(clock, backend=backend)
    if backend is Reads:
        await app.backend.says(LiveEvent("turn_done"))
    await app.speak("what is in this message?")
    await app.backend.says(LiveEvent("said", text="这是给安娜的回复，内容可以的没问题"))
    await more(app, clock, SPEECH * 10_000, packet_ms=100)
    if made == "whole":
        await app.backend.says(LiveEvent("turn_done"))
    await closes(app, "allow")
    await until(app, "confirm", 2)
    await asyncio.sleep(0.02)
    assert app.events[-1].type == "voice_cut" or backend is Reads
    assert app.live._overlap.until <= clock.now
    if made == "half":
        heard = len(played(app))
        await app.backend.says(LiveEvent("audio", data=SPEECH * 1000), LiveEvent("turn_done"))
        assert len(played(app)) == heard
    elif backend is Reads:
        assert app.of("confirm")[1].fields["question"] in said(app)[-1]  # the new one is read
        await app.backend.says(LiveEvent("turn_done"))
    assert not app.of("voice_alert") and "interrupt" not in repr(app.backend.sent)
    clock.now += after_s
    await app.speak("可以的没问题")
    await app.backend.says(ear("answer", "可以的没问题", answer="allow"), LiveEvent("turn_done"))
    assert [e.fields["id"] for e in app.of("voice_answer")] == [app.of("confirm")[1].fields["id"]] * allowed
    await app.session.close()


async def test_a_change_whose_reply_a_new_card_silences_is_still_passed_on():
    app = await reading(Clock(), backend=FakeQwen)
    await app.speak("send it to Bob instead")
    await app.backend.says(LiveEvent("audio", data=SPEECH * 1000))
    await closes(app, "allow")
    await until(app, "confirm", 2)
    await app.backend.says(ear("change", "send it to Bob instead"), LiveEvent("turn_done"))
    assert [e.fields["text"] for e in app.of("voice_steer")] == ["send it to Bob instead"]
    await app.session.close()


async def test_a_reading_that_still_arrives_after_its_card_closed_is_not_heard_though_no_card_follows():
    clock = Clock()
    app = await reading(clock, steps=(SEND, ("Reading", "app.read()"), ("Reading", "app.read()")))
    app.session._agent._step_delay = SLOW  # it goes on for long after that card
    await more(app, clock, SPEECH * 1000, packet_ms=200)
    await closes(app, "allow")
    heard = len(played(app))
    await more(app, clock, READING, packet_ms=200)
    assert heard == 48_000 and len(played(app)) == heard and len(app.of("confirm")) == 1
    await app.session.close()
