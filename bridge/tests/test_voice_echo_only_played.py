"""Only a reply that this computer played can come back as the app's echo (the "said" events come for every reply, played
or not). One that was played counts whole: its text does not say when each word is spoken."""
import pytest

from openskydive_bridge.live_voice import APP_SAID_KEPT

from .test_live_voice import App, LiveEvent
from .test_live_voice_answer import asking
from .test_voice_echo_by_content import said
from .test_voice_over_playback import LOUD_REPLY, ear

LOUD = LiveEvent("audio", data=LOUD_REPLY)  # 1 s
DONE = LiveEvent("turn_done")
YES = ear("answer", "可以发送", answer="allow")
HELLO = "你好，有什么事？"
FILE = "附件是 quarterly-financial-report-final-version.docx。可以发送。收件人是王芳，标题是季度报告。"


class Clock:
    now = 100.0

    def __call__(self):
        return self.now


async def card():
    app = await asking()
    app.session._asked_grave = False  # what is an echo is asked here, not what waits until the app is silent
    app.live._clock = Clock()
    return app


async def reply(app, *events, any_order=False):
    """``any_order``: the model's text comes in no fixed order, as Gemini's."""
    await app.speak("你好")
    if any_order:
        app.backend.transcript_in_pieces = True
    await app.backend.says(ear("chat", "你好"), *events, DONE)


async def approves(app, *before):
    """Whether "可以发送" answers the card, ``before`` being what comes from the model ahead of its call."""
    await app.speak("可以发送")
    assert app.live._turn.near_playback
    app.live._turn.local_words = "可以发送"  # this computer heard the same, so text in pieces is taken as whole
    app.live._clock.now += 0.3  # the model answers after the sentence
    await app.backend.says(*before, YES, DONE)
    allowed = [e.fields["allow"] for e in app.of("voice_answer")]
    await app.session.close()
    return allowed == [True]


@pytest.mark.parametrize("own", [[said("好的，可以发送。")], [said("好的，可以发送。"), LOUD], [LOUD, said("好的，可以发送。")]])
async def test_a_yes_that_the_reply_to_it_repeats_answers_the_card(own):
    app = await card()
    await reply(app, said(HELLO), LOUD)
    app.live._clock.now += 0.5
    assert await approves(app, *own)


@pytest.mark.parametrize("sound", [True, False])
async def test_a_reply_that_was_not_played_makes_no_echo(sound):
    app = await card()
    await reply(app, said(HELLO), LOUD)  # heard
    app.live.sound = sound
    await reply(app, said("现在可以发送吗？"), *([] if sound else [LOUD]))  # small talk that is only written, or the sound off
    app.live.sound = True
    app.live._overlap.until = app.live._clock.now + 1
    assert await approves(app)


@pytest.mark.parametrize("events", [
    [said("可以发送吗？"), LOUD], [LOUD, said("可以发送吗？")], [said("可以"), LOUD, said("发送吗？"), LOUD]])
async def test_the_app_s_own_voice_approves_nothing(events):
    app = await card()
    await reply(app, *events)
    app.live._clock.now += 1.0
    assert not await approves(app)


async def test_the_reply_before_the_last_one_still_approves_nothing():
    app = await card()
    await reply(app, said("现在可以发送吗？"), LOUD)
    await reply(app, said(HELLO), LOUD)
    app.live._clock.now += 0.5
    assert not await approves(app)


async def test_a_reply_that_was_cut_approves_nothing_wherever_the_words_are():
    # Synthesized on a Mac, "可以发送" ends at 5.5 of 9.2 s: 60 % of the time for 73 % of the characters.
    app = await card()
    await app.speak("你好")
    await app.backend.says(ear("chat", "你好"), said(FILE), *[LOUD] * 5)
    app.live._clock.now += 4.0
    await app.backend.says(*[LOUD] * 4, DONE)
    app.live._clock.now += 1.6
    assert not await approves(app)


@pytest.mark.parametrize("late", [[said("现在可以发送吗？")], [said("现在可以"), said("发送吗？")], [said("现在可以发送吗？"), LOUD]])
@pytest.mark.parametrize("early", [[], [said("邮件写好了。")]])
async def test_the_text_of_a_played_reply_that_comes_after_its_echo_approves_nothing(early, late):
    app = await card()
    await reply(app, *early, LOUD, LOUD, any_order=True)
    app.live._clock.now += 1.5  # the echo begins while it plays, and its text comes for the sentence after it
    assert not await approves(app, *late)


async def test_with_text_in_no_order_other_words_said_near_the_app_s_voice_still_answer():
    app = await card()
    await reply(app, said(HELLO), LOUD, any_order=True)
    app.live._clock.now += 0.5
    assert await approves(app, said("好的。"))


async def test_the_reply_to_an_ended_task_or_an_earlier_sentence_is_neither_played_nor_an_echo():
    for later in ("a task ended", "the next sentence began"):
        app = App()
        await app.voice_on()
        app.live._clock = Clock()
        await app.speak("你好")
        if later == "a task ended":
            app.live.forget()
        else:
            await app.live.speech_start()
        await app.backend.says(said("你好"), LOUD)
        app.live._turn.near_playback = True
        assert not app.of("voice_audio") and not app.live._echoes(app.live._turn, "你好")
        await app.session.close()


async def test_a_reply_whose_sound_is_no_longer_known_counts_as_played():
    app = App()
    await app.voice_on()
    app.live._clock = Clock()
    await app.live.speech_start()
    turn = app.live._turn
    turn.near_playback = True
    app.live._app_said = {8: "可以发送", 9: "你好"}
    app.live._sounds(8, float("inf"))
    assert not app.live._echoes(turn, "可以发送") and app.live._echoes(turn, "你好")
    for other in range(20, 20 + APP_SAID_KEPT):
        app.live._sounds(other, float("inf"))
    assert app.live._echoes(turn, "可以发送") and len(app.live._sounded) == APP_SAID_KEPT
    app.live._sounds(20, 5.0)
    app.live._sounds(20, 9.0)
    assert app.live._sounded[20] == 5.0
    await app.session.close()
