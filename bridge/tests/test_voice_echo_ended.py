"""Only what is still heard as the user begins to speak, or ended at most ``ECHO_TAIL_S`` before, can come back as the
app's echo. An earlier reply that ended long ago is not compared, even while the next one plays."""
import pytest

from openskydive_bridge.live_voice import ECHO_TAIL_S
from openskydive_bridge.voice_overlap import Overlap

from .test_live_voice import App, LiveEvent
from .test_voice_echo_by_content import said
from .test_voice_echo_only_played import DONE, LOUD, Clock, reply
from .test_voice_over_playback import ear

OPENED, CLOSED, AGAIN = "已打开计算器", "计算器已关闭", "再打开计算器"
PLAYED = 1.16  # one LOUD is heard this long after it came (``JITTER_S`` and 1 s)


async def app_on():
    app = App()
    await app.voice_on()
    app.live._clock = Clock()
    return app


async def tells(app, *events):
    """The app says something nobody asked it: it cuts nothing, and is queued behind what is still heard."""
    async def say(text):
        pass

    app.backend.say = say
    await app.live._say("tell them", None)
    await app.backend.says(*events, DONE)


async def requested(app, words=AGAIN, *before):
    """Whether ``words``, said now near the app's voice, are taken for the user's request."""
    await app.speak(words)
    assert app.live._turn.near_playback
    await app.backend.says(*before, ear("request", words), DONE)
    taken = [e.fields["text"] for e in app.of("voice_request")]
    await app.session.close()
    assert taken in ([], [words])
    return bool(taken)


async def test_a_request_like_a_reply_that_ended_long_ago_is_the_user_s():
    app = await app_on()
    await reply(app, said(OPENED), LOUD)
    app.live._clock.now += PLAYED + 5
    await reply(app, said(CLOSED), LOUD)
    app.live._clock.now += 0.5  # this one is being heard
    assert await requested(app)


@pytest.mark.parametrize("after, is_echo", [(0.1, True), (ECHO_TAIL_S - 0.05, True), (ECHO_TAIL_S + 0.05, False)])
async def test_a_reply_counts_until_shortly_after_its_end(after, is_echo):
    app = await app_on()
    await reply(app, said(OPENED), LOUD)
    app.live._clock.now += PLAYED + 0.05
    await reply(app, said(CLOSED), LOUD)
    app.live._clock.now += after - 0.05
    assert await requested(app) is not is_echo


async def test_the_reply_being_heard_is_still_an_echo():
    app = await app_on()
    await reply(app, said(CLOSED), LOUD)
    app.live._clock.now += PLAYED + 5
    await reply(app, said(OPENED), LOUD, LOUD)
    app.live._clock.now += 1.5
    assert not await requested(app)


@pytest.mark.parametrize("words", [OPENED, CLOSED])
async def test_of_two_replies_played_back_to_back_both_can_come_back(words):
    app = await app_on()
    await reply(app, said(OPENED), LOUD)
    await tells(app, said(CLOSED), LOUD)  # queued behind the first
    app.live._clock.now += PLAYED + 0.2
    assert not await requested(app, words)


async def test_text_that_comes_after_the_echo_of_its_sound_still_counts():
    app = await app_on()
    await reply(app, said(CLOSED), LOUD, any_order=True)
    app.live._clock.now += PLAYED + 5
    await reply(app, LOUD, any_order=True)
    app.live._clock.now += 0.5
    assert not await requested(app, AGAIN, said(OPENED))


async def test_a_reply_with_no_known_end_still_counts():
    app = await app_on()
    await reply(app, said(OPENED), LOUD)
    app.live._overlap.ends.clear()
    app.live._clock.now += PLAYED + 5
    await reply(app, said(CLOSED), LOUD)
    app.live._clock.now += 0.5
    assert not await requested(app)


@pytest.mark.parametrize("since, is_echo", [(0.3, True), (3.0, False)])
@pytest.mark.parametrize("cut", ["_cut_reply", "_stop_sound"])
async def test_a_reply_that_was_cut_ended_then(cut, since, is_echo):
    app = await app_on()
    await reply(app, said(OPENED), *[LOUD] * 10)
    app.live._clock.now += 1
    getattr(app.live, cut)()
    await reply(app, said(CLOSED), *[LOUD] * 4)
    app.live._clock.now += since
    assert await requested(app) is not is_echo


async def test_a_reply_held_back_while_the_speaker_was_gone_ends_later():
    app = await app_on()
    await reply(app, said(OPENED), LOUD)
    await tells(app, said(CLOSED), LOUD)
    app.live._clock.now += 0.5
    app.live.lost_microphone()
    app.live._clock.now += 4
    app.live.feed(b"\0" * 640)  # the device opened again: the rest of both is heard from here
    app.live._clock.now += 0.5
    assert not await requested(app)


def test_only_what_was_still_to_be_heard_is_delayed_or_cut():
    overlap, second = Overlap(), b"\x00\x10" * 24000
    overlap.playback(second, 0.0, 1)
    overlap.playback(second, 5.0, 2)
    overlap.delay(5.5, 7.5)
    assert overlap.ends == pytest.approx({1: 1.16, 2: 8.16}) and overlap.until == overlap.ends[2]
    overlap.cut(6.0)
    assert overlap.ends == pytest.approx({1: 1.16, 2: 6.0}) and overlap.until == 0.0
    overlap.playback(b"\0" * 48000, 9.0, 3)
    assert 3 not in overlap.ends  # nothing of it is heard yet
