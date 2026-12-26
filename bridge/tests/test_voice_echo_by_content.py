"""The user's decision (2026-12-22): echo is told by what it says, not by when it is said. Speech heard while the app
plays audio, or just after, that is a part of what the app itself just said is its echo and is dropped. Anything
else is the user's own speech and is handled as usual, even said over the app's voice; a "停" always pauses."""
import pytest

from openskydive_bridge.live_voice import CLARIFY_ZH
from openskydive_bridge.voice_decide import echoes

from .test_live_voice import App, LiveEvent
from .test_live_voice_answer import asking
from .test_voice_over_playback import LOUD_REPLY, ear


def said(text):
    return LiveEvent("said", text=text)


async def replied(app, text):
    """The app's voice says ``text`` in its reply to a sentence of the user's."""
    await app.speak("你好")
    await app.backend.says(ear("chat", "你好"), said(text), LiveEvent("audio", data=LOUD_REPLY), LiveEvent("turn_done"))


async def asked_which(app, question=CLARIFY_ZH):
    await app.voice_on()
    await app.speak("点那个按钮")
    await app.backend.says(ear("request", "点那个按钮", needs_which=True), said(question),
                           LiveEvent("audio", data=LOUD_REPLY))


# --- the rule: a part of what the app said, folded as the other checks fold words ------------------------------
@pytest.mark.parametrize("heard, app_said", [
    ("位置", CLARIFY_ZH), ("颜色或位置。", CLARIFY_ZH), ("好的", "好的，正在打开计算器。"), ("好。", "好的，我来做。"),
    ("繼續", "好，我继续。"), ("OK", "ok, opening it."), ("Opening it", "OK, opening it."),
])
def test_words_the_app_just_said_are_its_echo(heard, app_said):
    assert echoes(heard, "", [app_said])


@pytest.mark.parametrize("heard, app_said", [
    ("红色那个", CLARIFY_ZH), ("打开计算器", "好的，正在打开记事本。"), ("可以", "要我点发送吗？"), ("", CLARIFY_ZH),
    ("位置", ""), ("位置在左边", CLARIFY_ZH),
])
def test_other_words_are_the_users(heard, app_said):
    assert not echoes(heard, "", [app_said])


# Live, 2026-12-22: the ear's own reply fed back to it at -10 dB (GPT Realtime, Gemini Live; synthesized speech). The
# echo often comes back with a character or two misheard; the user's words over it keep three or more in a row.
@pytest.mark.parametrize("heard, app_said", [
    ("请告诉我要点哪个按钮,比如它的名字和位置。", "请告诉我要点哪个按钮，比如它的名字或位置。"),
    ("请你在屏幕上点选具体的那个按钮,告诉我它的名字和位置。", "请你在屏幕上点选具体的那个按钮，告诉我它的名字或位置。"),
    ("目上點選它", "请告诉我要点哪个按钮，或者在屏幕上点选它。"),
    ("在題目上點選", "你想点的是哪个按钮？请在屏幕上点选。"),
    ("你要点哪一个按钮？", "请问您要点哪一个按钮？"),
    ("您 想 点 哪 个 按 钮 ?", "请问您想点哪个按钮?"),
])
def test_the_app_s_words_misheard_by_a_character_or_two_are_its_echo(heard, app_said):
    assert echoes(heard, "", [app_said])


@pytest.mark.parametrize("heard, app_said", [
    ("紅色那個,請直接說出名字或位置。", "你要点的是哪个按钮？请直接说出名字或位置。"),
    ("红色那个,请直接按选或者说出它的名字。", "你要点的是哪个按钮？请直接点选或者说出它的名字。"),
    ("紅色那個", "你想点的是哪个按钮？请在屏幕上点一下你要的那个。"),
    ("那一个", "你要点哪一个？"),
])
def test_the_user_s_words_over_the_app_s_voice_are_theirs(heard, app_said):
    assert not echoes(heard, "", [app_said])


def test_what_this_computer_heard_tells_echo_the_cloud_transcript_garbled():
    # Windows test, 2026-12-22: the echo of "…位置" came back from the ear as "体を".
    assert echoes("体を", "位置", [CLARIFY_ZH])
    assert not echoes("体を", "", [CLARIFY_ZH])


# --- in the app -----------------------------------------------------------------------------------------------
async def test_the_echo_of_the_question_s_tail_is_dropped():
    app = App()
    try:
        await asked_which(app)
        await app.speak("位置")  # begins while the question still plays
        await app.backend.says(LiveEvent("turn_done"), ear("request", "位置"), LiveEvent("turn_done"))
        assert not app.of("voice_request")
    finally:
        await app.session.close()


async def test_a_yes_echoed_from_the_app_s_own_reply_approves_nothing():
    app = await asking()
    try:
        await replied(app, "好的，请在屏幕上确认。")
        app.live._overlap.until = app.live._clock() + 5  # the ear is speaking
        await app.speak("好的")
        await app.backend.says(ear("answer", "好的", answer="allow"), LiveEvent("turn_done"))
        assert not app.of("voice_answer") and app.session._open_question() is not None
    finally:
        await app.session.close()


@pytest.mark.parametrize("after", [0.05, 0.3])
async def test_a_quick_answer_to_which_one_that_is_not_the_app_s_words_goes_with_it(after):
    app = App()
    try:
        await asked_which(app)
        await app.backend.says(LiveEvent("turn_done"))
        app.live._overlap.until = app.live._clock() - after  # the question ended just before
        await app.speak("红色那个")
        await app.backend.says(ear("request", "红色那个"), LiveEvent("turn_done"))
        (request,) = app.of("voice_request")
        assert request.fields["text"].startswith("点那个按钮") and "红色那个" in request.fields["text"]
    finally:
        await app.session.close()


async def test_a_request_said_over_the_app_s_voice_is_handled():
    app = App()
    try:
        await app.voice_on()
        await replied(app, "好的，正在打开记事本。")
        app.live._overlap.until = app.live._clock() + 5
        await app.speak("打开计算器")
        await app.backend.says(ear("request", "打开计算器"), LiveEvent("turn_done"))
        assert [e.fields["text"] for e in app.of("voice_request")] == ["打开计算器"]
    finally:
        await app.session.close()


async def test_a_yes_said_over_the_app_s_voice_answers_the_card():
    app = await asking()
    app.session._asked_grave = False  # a question about sending waits: test_voice_answers_while_read_out
    try:
        await replied(app, "要我点发送吗？")
        app.live._overlap.until = app.live._clock() + 5
        await app.speak("可以")
        await app.backend.says(ear("answer", "可以", answer="allow"), LiveEvent("turn_done"))
        assert [e.fields["allow"] for e in app.of("voice_answer")] == [True]
    finally:
        await app.session.close()


async def test_the_app_s_own_words_said_well_after_it_spoke_are_the_user_s():
    app = App()
    try:
        await app.voice_on()
        await replied(app, "好的，正在打开计算器。")
        app.live._overlap.until = app.live._clock() - 2
        await app.speak("打开计算器")
        await app.backend.says(ear("request", "打开计算器"), LiveEvent("turn_done"))
        assert [e.fields["text"] for e in app.of("voice_request")] == ["打开计算器"]
    finally:
        await app.session.close()
