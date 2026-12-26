"""A sentence lost while the agent asks to allow a step: the user is told, and their spoken yes after it does not allow the
step until what was lost is settled. Its buttons, and a spoken no, work as ever."""

import asyncio

import pytest

from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import ANSWER_SLOW_ZH, LOST_AT_QUESTION_ZH, LOST_KEPT, SAY_AGAIN_ZH

from .test_live_voice import ear as intent
from .test_live_voice_answer import asking, ear, until

CHANGE = "改成发给李四，不要发给张三"


class Here:
    """This computer's recognizer: the test says what it hears of the sentence being said."""

    words = ""

    def begin(self):
        pass

    def accept(self, _pcm):
        return self.words

    def finish(self):
        return self.words


async def at_a_question(**voice):
    app = await asking(**voice)
    app.live._spotter = Here()
    return app


async def said(app, words, *calls):
    app.live._spotter.words = words
    await app.speak()
    await app.backend.says(LiveEvent("heard", text=words), *calls, LiveEvent("turn_done"))


async def lost(app, words, how="dropped"):
    app.live._spotter.words = words
    await app.speak()
    if how == "dropped":
        await app.backend.says(LiveEvent("closed", reason="ConnectionClosedError"))
    else:
        async with asyncio.timeout(3):
            while app.live._pending:
                await asyncio.sleep(0.005)


def held_back(words):
    return f"{LOST_AT_QUESTION_ZH}: “{words}”"


def alerts(app):
    return [e.fields["text"] for e in app.of("voice_alert")]


def allowed(app):
    return [e.fields["allow"] for e in app.of("voice_answer")]


@pytest.mark.parametrize("how", ["dropped", "no reply"])
async def test_a_yes_after_a_lost_change_does_not_allow_the_step(how):
    app = await at_a_question()
    app.live._reply_timeout_s = 0.02 if how == "no reply" else 8.0
    await lost(app, CHANGE, how)
    for _ in range(2):
        await said(app, "可以", ear(True, "可以"))
    assert alerts(app)[0] == f"{SAY_AGAIN_ZH}: “{CHANGE}”" and alerts(app)[1:] == [held_back(CHANGE)] * 2
    assert not allowed(app) and app.session._open_question() is not None
    answer = app.of("voice_intent")[-1].fields
    assert (answer["intent"], answer["done"], answer["note"]) == ("answer", False, held_back(CHANGE))
    await app.session.close()


async def test_the_question_read_aloud_coming_back_with_no_reply_is_nothing_lost():
    app = await at_a_question()
    app.live._reply_timeout_s = 0.02
    app.live._app_said[0], app.live._overlap.until = "要发送这封回复给张三吗？", app.live._clock() + 5
    await lost(app, "发送这封回复给张三", "no reply")
    app.live._overlap.until = 0.0
    await said(app, "可以", ear(True, "可以"))
    assert allowed(app) == [True] and not alerts(app)
    await app.session.close()


async def test_a_correction_cut_short_to_the_apps_own_yes_is_lost_when_the_line_drops():
    """The cloud wrote only "可以", which the app had just said; this computer heard the whole correction."""
    app = await at_a_question()
    correction = "可以但是改成发给李四不要发给张三"
    app.live._app_said[0], app.live._overlap.until = "要发送吗？可以的话请说可以", app.live._clock() + 5
    app.live._spotter.words = correction
    await app.speak()
    await app.backend.says(LiveEvent("heard", text="可以"), LiveEvent("closed", reason="ConnectionClosedError"))
    app.live._overlap.until = 0.0
    await said(app, "可以", ear(True, "可以"))
    assert not allowed(app) and app.session._open_question() is not None
    assert alerts(app)[0] == f"{SAY_AGAIN_ZH}: “{correction}”"
    await app.session.close()


@pytest.mark.parametrize("here", ["可以", ""])
@pytest.mark.parametrize("speaks", [True, False])
async def test_a_correction_that_only_the_cloud_heard_whole_is_lost_when_the_line_drops(here, speaks):
    app = await at_a_question()
    correction = "可以但是改成发给李四不要发给张三"
    if speaks:
        app.live._app_said[0], app.live._overlap.until = "要发送吗？可以的话请说可以", app.live._clock() + 5
    app.live._spotter.words = here
    await app.speak()
    await app.backend.says(LiveEvent("heard", text=correction), LiveEvent("closed", reason="ConnectionClosedError"))
    app.live._overlap.until = 0.0
    await said(app, "可以", ear(True, "可以"))
    assert not allowed(app) and app.session._open_question() is not None
    assert alerts(app)[0] == f"{SAY_AGAIN_ZH}: “{correction}”"
    await app.session.close()


@pytest.mark.parametrize("cloud", ["可以", "可以但是改成发给李四不要发给张三"])
@pytest.mark.parametrize("speaks", [True, False])
async def test_a_correction_that_the_ear_took_for_a_yes_before_the_line_dropped_does_not_settle_itself(cloud, speaks):
    app = await at_a_question()
    if speaks:
        app.live._app_said[0], app.live._overlap.until = "要发送吗？可以的话请说可以", app.live._clock() + 5
    app.live._spotter.words = "可以但是改成发给李四不要发给张三"
    await app.speak()
    await app.backend.says(LiveEvent("heard", text=cloud), ear(True, "可以"), LiveEvent("closed", reason="ConnectionClosedError"))
    app.live._overlap.until = 0.0
    await said(app, "可以", ear(True, "可以"))
    assert not allowed(app) and app.session._open_question() is not None
    await app.session.close()


@pytest.mark.parametrize("cloud, here", [
    ("Yes, please go ahead and send it.", "YES PLEASE GO AHEAD AND SEND"), ("Yes, please go ahead and send it.", ""),
    ("可以发送吧", "可以发送"),
])
async def test_a_yes_that_was_lost_counts_when_it_is_said_again_and_heard_the_same_way(cloud, here):
    app = await at_a_question()
    app.live._spotter.words = here
    await app.speak()
    await app.backend.says(LiveEvent("heard", text=cloud), LiveEvent("closed", reason="ConnectionClosedError"))
    app.live._spotter.words = here
    await app.speak()
    await app.backend.says(LiveEvent("heard", text=cloud), ear(True, cloud), LiveEvent("turn_done"))
    assert allowed(app)
    await app.session.close()


async def test_speech_too_faint_to_count_is_nothing_lost():
    app = await at_a_question()
    app.live._spotter.words = CHANGE
    await app.live.speech_start()
    await app.live.audio(b"\0" * 3200, speech_s=0.5)
    await app.live.speech_end()
    await app.backend.says(LiveEvent("closed", reason="ConnectionClosedError"))
    await said(app, "可以", ear(True, "可以"))
    assert allowed(app) == [True]
    await app.session.close()


async def test_a_no_after_a_lost_change_still_skips_the_step():
    app = await at_a_question()
    await lost(app, CHANGE)
    await said(app, "不要", ear(False, "不要"))
    assert allowed(app) == [False]
    await app.session.close()


async def test_the_button_still_allows_the_step_after_a_lost_change():
    app = await at_a_question()
    await lost(app, CHANGE)
    await said(app, "可以", ear(True, "可以"))
    await app.send("answer", task="t1", id="c1", allow=True)
    await until(app, "done")
    assert app.of("done")[0].fields["steps"] == 1
    await app.session.close()


@pytest.mark.parametrize("word, answers", [("可以", [True]), ("嗯", []), ("", [True])])
async def test_a_yes_said_again_after_it_was_lost_allows_the_step(word, answers):
    app = await at_a_question()
    await lost(app, word)
    await said(app, "可以", ear(True, "可以"))
    assert allowed(app) == answers
    await app.session.close()


async def test_a_short_word_lost_holds_back_one_yes_only():
    app = await at_a_question()
    await lost(app, "嗯")
    await said(app, "可以", ear(True, "可以"))
    await said(app, "可以", ear(True, "可以"))
    assert allowed(app) == [True] and alerts(app).count(held_back("嗯")) == 1
    await app.session.close()


@pytest.mark.parametrize("word", ["可以", "嗯", "不要"])
async def test_a_short_word_lost_after_a_change_does_not_take_its_place(word):
    app = await at_a_question()
    await lost(app, CHANGE)
    await lost(app, word)
    for _ in range(2):
        await said(app, "可以", ear(True, "可以"))
    assert not allowed(app) and alerts(app)[-1] == held_back(CHANGE)
    await app.session.close()


async def test_every_longer_sentence_lost_is_kept_until_it_is_settled():
    app = await at_a_question()
    talk = "今天的天气真不错啊"
    await lost(app, talk)
    await lost(app, CHANGE)
    await said(app, talk, intent("chat", talk))
    await said(app, "可以", ear(True, "可以"))
    assert not allowed(app) and alerts(app)[-1] == held_back(CHANGE)
    await app.session.close()


async def test_more_lost_sentences_than_are_kept_still_hold_a_yes_back():
    app = await at_a_question()
    sentences = [f"把第{n}个字改成别的颜色" for n in "一二三四五六七八九十"]
    for sentence in sentences:
        await lost(app, sentence)
    kept = [turn.local_words for turn in app.live._lost_at[1]]
    await said(app, "可以", ear(True, "可以"))
    assert kept == sentences[:LOST_KEPT] and not allowed(app)
    await app.session.close()


async def test_a_yes_that_may_be_unfinished_does_not_use_up_the_one_held_back():
    app = await at_a_question()
    await lost(app, "嗯")
    app.backend.transcript_in_pieces = True
    app.live._spotter.words = "可以"
    await app.live.speech_start()
    app.live._turn.speech_s = 5.0  # far too long for its words: more of them may come
    await app.live.audio(b"\0" * 3200)
    await app.live.speech_end()
    app.backend.transcript_in_pieces = True
    await app.backend.says(LiveEvent("heard", text="可以"), ear(True, "可以"), LiveEvent("turn_done"))
    assert not allowed(app) and alerts(app)[-1] == ANSWER_SLOW_ZH
    await said(app, "可以", ear(True, "可以"))
    assert not allowed(app) and alerts(app)[-1] == held_back("嗯")
    await said(app, "可以", ear(True, "可以"))
    assert allowed(app) == [True]
    await app.session.close()


async def test_a_sentence_that_got_a_question_back_is_not_lost_when_the_line_drops():
    app = await at_a_question()
    vague = "不对点那个按钮"
    app.live._spotter.words = vague
    await app.speak()
    await app.backend.says(LiveEvent("heard", text=vague), intent("change", vague, needs_which=True),
                           LiveEvent("closed", reason="ConnectionClosedError"))
    await said(app, "可以", ear(True, "可以"))
    assert allowed(app) == [True] and not any(a.startswith(SAY_AGAIN_ZH) for a in alerts(app))
    await app.session.close()


async def test_a_change_lost_after_a_short_word_takes_its_place():
    app = await at_a_question()
    await lost(app, "嗯")
    await lost(app, CHANGE)
    for _ in range(2):
        await said(app, "可以", ear(True, "可以"))
    assert not allowed(app) and alerts(app)[-1] == held_back(CHANGE)
    await app.session.close()


@pytest.mark.parametrize("kind, answers", [("chat", [True]), ("question", [True]), ("ack", [True]), ("unclear", [])])
async def test_lost_words_said_again_settle_it_once_the_voice_model_understood_them(kind, answers):
    app = await at_a_question()
    talk = "今天的天气真不错啊"
    await lost(app, talk)
    await said(app, talk, intent(kind, talk))
    await said(app, "可以", ear(True, "可以"))
    assert allowed(app) == answers
    await app.session.close()


@pytest.mark.parametrize("again", [(), (intent("change", "删除所有文件"),)])
async def test_a_change_said_again_that_did_not_get_through_settles_nothing(again):
    app = await at_a_question()
    await lost(app, CHANGE)
    await said(app, CHANGE, *again)
    await said(app, "可以", ear(True, "可以"))
    assert not allowed(app)
    await app.session.close()


async def test_a_lost_request_said_again_and_queued_settles_it():
    app = await at_a_question()
    await lost(app, "然后打开备忘录")
    await said(app, "然后打开备忘录", intent("request", "然后打开备忘录"))
    await said(app, "可以", ear(True, "可以"))
    assert allowed(app) == [True]
    await app.session.close()


async def test_the_next_question_takes_a_yes_again():
    app = await at_a_question(steps=(("Send the reply", "app.element(5).click()"), ("Send it again", "app.element(5).click()")))
    await lost(app, CHANGE)
    await said(app, "可以", ear(True, "可以"))
    await app.send("answer", task="t1", id="c1", allow=True)
    await until(app, "confirm", 2)
    await said(app, "可以", ear(True, "可以"))
    assert allowed(app) == [True]
    await app.session.close()
