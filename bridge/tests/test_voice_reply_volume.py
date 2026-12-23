"""A hum over a reply lowers what is heard during the hum, never the part of the reply that is heard after it. A model
sends a reply faster than it plays, so most of what arrives during the hum is for later."""

import base64

import pytest

from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.speech_detect import SpeechDetector
from openskydive_bridge.voice_overlap import DUCK_AHEAD_S, Overlap

from .test_live_voice import App
from .test_local_words import FakeSpotter
from .test_voice_activity import LOUD, QUIET

LEVEL, RATE = 4096, 24000


def tone(seconds):
    return LEVEL.to_bytes(2, "little") * round(seconds * RATE)


def levels(pcm):
    return list(memoryview(pcm).cast("h"))


async def test_a_hum_never_lowers_a_later_part_of_the_reply():
    now = [100.0]
    spotter = FakeSpotter("what is a row")
    app = App(spotter=spotter, clock=lambda: now[0], detector=SpeechDetector())
    await app.voice_on()
    await app.speak()
    await app.backend.says(LiveEvent("audio", data=tone(3)))
    now[0] += 1
    spotter.final = spotter.partial = "mm-hmm"
    for i, block in enumerate([LOUD] * 10 + [QUIET] * 25):
        await app.live.listen(block)
        now[0] += 0.02
        if i in (12, 20, 28):  # the model goes on sending while the hum is checked
            await app.backend.says(LiveEvent("audio", data=tone(1)))
    heard = b"".join(base64.b64decode(e.fields["pcm"]) for e in app.of("voice_audio"))
    assert levels(heard) == levels(tone(6))
    await app.session.close()


@pytest.mark.parametrize("words, lowered", [(False, LEVEL // 8), (True, LEVEL // 64)])
def test_audio_sent_as_it_plays_is_lowered_during_the_hum_and_back_after_it(words, lowered):
    overlap, now = Overlap(), 10.0
    overlap.playback(tone(0.02), now)
    overlap.start(now)
    overlap.pending_words = words
    for _ in range(40):
        now += 0.02
        assert set(levels(overlap.playback(tone(0.02), now))) == {lowered}
    overlap.checking = False
    assert set(levels(overlap.playback(tone(0.02), now + 0.02))) == {LEVEL}


@pytest.mark.parametrize("stall", [0.08, 0.1, 0.2])
def test_a_stalled_line_that_catches_up_leaves_each_frame_lowered_at_one_level(stall):
    overlap, now = Overlap(), 10.0
    for _ in range(round(stall / 0.02)):  # the frames of the stall come together
        overlap.playback(tone(0.02), now)
    overlap.start(now)
    for _ in range(40):
        now += 0.02
        assert set(levels(overlap.playback(tone(0.02), now))) == {LEVEL // 8}


@pytest.mark.parametrize("ahead", [n / 100 for n in range(0, 60, 3)])
def test_a_frame_never_has_two_levels(ahead):
    overlap, now = Overlap(), 10.0
    overlap.playback(tone(ahead + 0.01), now)
    overlap.start(now)
    assert len(set(levels(overlap.playback(tone(0.02), now)))) == 1


def test_one_long_piece_is_lowered_only_where_it_plays_now():
    overlap, now = Overlap(), 10.0
    overlap.playback(tone(0.02), now)
    overlap.start(now)
    sound = levels(overlap.playback(tone(2), now))
    low = sum(s == LEVEL // 8 for s in sound)
    assert sound == [LEVEL // 8] * low + [LEVEL] * (len(sound) - low)
    assert low / RATE == pytest.approx(DUCK_AHEAD_S - 0.18, abs=0.02)  # 0.16 s of jitter and 0.02 s are ahead of it
