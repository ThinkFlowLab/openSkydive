"""Only words of the app's voice that this computer played can come back as its echo (the "said" events come for every
reply, played or not)."""
import pytest

from openskydive_bridge.reply_sound import MARGIN_S, SENTENCES_KEPT, ReplySound

from .test_live_voice import App, LiveEvent
from .test_live_voice_answer import asking
from .test_voice_echo_by_content import said
from .test_voice_over_playback import LOUD_REPLY, ear

LOUD = LiveEvent("audio", data=LOUD_REPLY)  # 1 s
DONE = LiveEvent("turn_done")
YES = ear("answer", "可以发送", answer="allow")
LONG = "我先打开邮件，填好收件人和标题，再检查一遍正文，然后可以发送。"


class Clock:
    now = 100.0

    def __call__(self):
        return self.now


async def card():
    app = await asking()
    app.live._clock = Clock()
    return app


async def reply(app, *events):
    await app.speak("你好")
    await app.backend.says(ear("chat", "你好"), *events, DONE)


async def approves(app, *before):
    """Whether "可以发送" answers the card, ``before`` being what the model's reply to it says first."""
    await app.speak("可以发送")
    assert app.live._turn.near_playback
    app.live._clock.now += 0.3  # the model answers after the sentence
    await app.backend.says(*before, YES, DONE)
    allowed = [e.fields["allow"] for e in app.of("voice_answer")]
    await app.session.close()
    return allowed == [True]


async def test_a_yes_that_the_reply_to_it_repeats_answers_the_card():
    for own in ([said("好的，可以发送。")], [said("好的，可以发送。"), LOUD], [LOUD, said("好的，可以发送。")]):
        app = await card()
        await reply(app, said("你好，有什么事？"), LOUD)
        app.live._clock.now += 0.5
        assert await approves(app, *own)


async def test_a_reply_that_was_not_played_makes_no_echo():
    app = await card()
    await reply(app, said("你好，有什么事？"), LOUD)  # heard
    app.live.sound = False
    await reply(app, said("现在可以发送吗？"), LOUD)  # with the sound off
    app.live._overlap.until = app.live._clock.now + 1
    assert await approves(app)


async def test_a_reply_with_no_audio_at_all_makes_no_echo():
    app = await card()
    await reply(app, said("现在可以发送吗？"))  # Gemini's small talk is written and never played
    app.live._overlap.until = app.live._clock.now + 1
    assert await approves(app)


@pytest.mark.parametrize(("heard_s", "yes"), [(0.0, True), (2.0, True), (4.6, False), (6.0, False), (6.4, False)])
async def test_a_reply_that_is_cut_is_an_echo_only_as_far_as_it_was_played(heard_s, yes):
    app = await card()
    await reply(app, said(LONG), *[LOUD] * 6)
    app.live._clock.now += 0.16 + heard_s
    assert await approves(app) is yes


@pytest.mark.parametrize("events", [
    [said("可以发送吗？"), LOUD], [LOUD, said("可以发送吗？")], [said("可以"), LOUD, said("发送吗？"), LOUD]])
async def test_the_app_s_own_voice_still_approves_nothing(events):
    app = await card()
    await reply(app, *events)
    app.live._clock.now += 1.0
    assert not await approves(app)


async def test_what_was_heard_before_a_task_ended_or_the_line_closed_is_still_an_echo():
    for end in ("forget", "_close"):
        app = App()
        await app.voice_on()
        app.live._clock = Clock()
        await reply(app, said("你好，" + LONG), *[LOUD] * 6)
        app.live._clock.now += 0.5
        result = getattr(app.live, end)()
        if result is not None:
            await result
        (text,) = app.live._reply_sound.heard(app.live._app_said, app.live._clock.now + 9)
        assert text.startswith("你好") and "可以发送" not in text
        await app.session.close()


async def test_the_reply_to_an_ended_task_or_an_earlier_sentence_is_neither_played_nor_heard():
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
        assert not app.of("voice_audio") and app.live._reply_sound.heard(app.live._app_said, 900.0) == [""]
        await app.session.close()


# --- how far a reply was played --------------------------------------------------------------------------------
TEXT = "0123456789"


def sound(*parts, now=100.0):
    """Replies to sentence 1 of (characters, seconds, played), one after the other."""
    replies, start, ends = ReplySound(), 0, now
    for characters, seconds, played in parts:
        replies.said(1, start)
        replies.audio(1, start, seconds)
        if played:
            ends += seconds
            replies.played(1, now, ends)
        replies.done(1)
        start += characters
    return replies


@pytest.mark.parametrize(("by", "heard"), [
    (99.9, ""), (100.0, "01"), (102.0, "012345"), (103.9, TEXT), (104.0, TEXT), (200.0, TEXT)])
def test_a_reply_of_five_seconds_is_heard_up_to_a_second_after_where_it_was(by, heard):
    assert MARGIN_S == 1.0 and sound((10, 5.0, True)).heard({1: TEXT}, by) == [heard]


def test_a_cut_ends_what_is_heard_and_a_second_one_changes_nothing():
    replies = sound((10, 5.0, True))
    replies.cut(101.0)
    replies.cut(103.0)
    assert replies.heard({1: TEXT}, 200.0) == ["0123"]


def test_a_reply_that_the_model_has_not_finished_counts_whole_once_it_sounds():
    replies = ReplySound()
    replies.said(1, 0)
    replies.audio(1, 0, 5.0)
    assert replies.heard({1: TEXT}, 100.0) == [""]
    replies.played(1, 100.0, 105.0)
    assert replies.heard({1: TEXT}, 100.0) == [TEXT]


def test_audio_after_a_cut_goes_on_from_where_the_reply_is():
    replies = ReplySound()
    replies.said(1, 0)
    replies.audio(1, 0, 4.0)
    replies.played(1, 100.0, 104.0)
    replies.cut(100.5)
    replies.audio(1, 0, 2.0)
    replies.played(1, 101.0, 103.0)
    replies.audio(1, 0, 4.0)
    replies.done(1)
    assert replies.heard({1: TEXT}, 200.0) == ["0123456"]


def test_only_the_second_reply_to_a_sentence_was_played():
    assert sound((5, 1.0, False), (5, 1.0, True)).heard({1: TEXT}, 200.0) == ["56789"]
    assert sound((5, 1.0, True), (5, 1.0, True)).heard({1: TEXT}, 200.0) == [TEXT]


def test_the_second_reply_may_come_in_pieces_and_be_cut():
    replies = sound((4, 1.0, False))
    for start in (4, 6):
        replies.said(1, start)
    replies.audio(1, 10, 4.0)
    replies.played(1, 100.0, 104.0)
    replies.done(1)
    replies.cut(101.0)
    assert replies.heard({1: TEXT}, 200.0) == ["456"]


def test_words_with_no_known_sound_count_as_heard():
    replies = sound((10, 1.0, False))
    assert replies.heard({None: "a", 7: "b", 1: TEXT}, 200.0) == ["a", "b", ""]
    for sentence in range(2, 2 + SENTENCES_KEPT):
        replies.said(sentence, 0)
    assert replies.heard({1: TEXT, 2: TEXT}, 200.0) == [TEXT, ""]
    replies.done(99)
