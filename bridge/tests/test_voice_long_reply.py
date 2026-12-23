"""A reply that comes much faster than it plays: all of it goes to the player, and the bridge knows until when it is heard."""
import asyncio
import base64

import pytest

from openskydive_bridge import live_voice
from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.speech_detect import SpeechDetector
from openskydive_bridge.voice_overlap import PLAYER_MAX_S, Overlap

from .test_live_voice import App, FakeBackend, ear, kept_open
from .test_local_words import FakeSpotter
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
    await hears(app, QUIET)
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
    clock.now = app.live._overlap.until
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
