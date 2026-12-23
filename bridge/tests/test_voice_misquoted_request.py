"""Live tests, 2026-12-23: a spoken request was heard and the ear called the intent tool, and still no task began. The
ear's quote and the transcript are two hearings of one sentence, and ``grounded`` refuses the request when they differ.

A real difference (the ear quotes "deme.txt" where the transcript has "dmtxt") is rightly not run. But the run log then
said ``text_len`` 0, as if the ear had quoted nothing.

The transcripts are from those runs. The quotes are not: the run log does not keep them, so they are made up here."""
import asyncio

import pytest

from openskydive_bridge.voice_decide import NOT_GROUNDED, grounded, quote_edits, quote_gap
from openskydive_bridge.voice_numbers import read_back

from .test_early_start import early_app
from .test_live_voice import SLOW, App, LiveEvent, Steerable
from .test_live_voice_clarify import Responds
from .test_live_voice_numbers import PAY, once
from .test_voice_intent_tool import intent
from .test_voice_over_playback import asked_which

FILE_HEARD, FILE_QUOTED = "打开磁盘 , 创建 dmtxt , 并写入 hello world 。", "打开D盘，创建deme.txt，并写入hello world。"


async def said(transcript, quote):
    """The app after one sentence with no task running, and the ear's call for it."""
    app = App()
    await app.voice_on()
    await app.speak(transcript)
    await app.backend.says(intent("request", quote), LiveEvent("turn_done"))
    await app.session.close()
    return app


async def test_the_run_log_tells_a_quote_that_differs_from_no_quote():
    logged = []
    for quote in (FILE_QUOTED, ""):
        app = await said(FILE_HEARD, quote)
        (mark,) = [fields for name, fields in app.marks if name == "live_intent"]
        assert mark["why"] == NOT_GROUNDED and FILE_QUOTED not in str(app.marks)
        logged.append((mark["text_len"], mark["quote_edits"], mark["quote_gap"]))
    assert logged == [(len(FILE_QUOTED), 3, "words"), (0, 0, "empty")]  # D for 磁, and two letters more in the file name


@pytest.mark.parametrize("quote, transcript, edits", [
    ("打开记事本", "请 打开计时本。", 2), ("打开 记事本!", "请打开记事本。", 0),  # part of the transcript is enough
    ("不要删除报告", "删除报告", 2), ("one to thirty", "count 1 to 30", 0), ("记事本", "", 3),
    ("99 42", "算 99-42", 0)])  # refused, but only for its sign: no other character differs
def test_the_edits_are_counted_as_the_check_compares(quote, transcript, edits):
    assert quote_edits(quote, transcript) == edits


@pytest.mark.parametrize("quote, transcript, gap", [
    ("。", "打开记事本", "empty"), ("算 12 * 8", "算 12 * 7", "number"), ("删除报告", "不要打开报告", "words"),
    ("99 42", "算 25+18, 99-42", "sign"), ("算 12+7", "不要算 12+7", "negation"), ("？12", "2000？12", "number")])
def test_the_log_tells_what_kind_of_difference_it_was(quote, transcript, gap):
    assert not grounded(quote, transcript) and quote_gap(quote, transcript) == gap


def test_a_very_long_quote_is_counted_in_part():
    assert quote_edits("甲" * 100_000, "乙") == 500


@pytest.mark.parametrize("heard, quote, told", [
    (FILE_HEARD, FILE_QUOTED, "没听清，请再说一遍"), (FILE_HEARD, "", "没听清，请再说一遍"),
    ("open the notes", "open the boats", "Didn't catch that request: say it again")])
async def test_a_refused_request_asks_on_the_bar_to_say_it_again(heard, quote, told):
    app = await said(heard, quote)
    assert not app.of("voice_request")
    assert [e.fields["text"] for e in app.of("voice_alert")] == [told]  # once, in the language that was spoken


async def running(pause=None, **backend):
    """The app with a task running, or paused by voice or by the button."""
    app = App(Steerable([("Reading", "app.read()")] * 200, step_delay=SLOW), **backend)
    await app.voice_on()
    await app.start()
    if pause == "voice":
        await app.speak("请暂停")
        await app.backend.says(intent("pause", "请暂停"), LiveEvent("turn_done"))
    elif pause == "button":
        await app.send("pause", task="t1")
    app.told_before = len(app.of("voice_alert"))
    return app


def told_since(app):
    return [e.fields["text"] for e in app.of("voice_alert")][app.told_before:]


@pytest.mark.parametrize("pause", [None, "voice", "button"])
async def test_a_refused_change_to_a_task_is_told_once(pause):
    app = await running(pause)
    await app.speak("改成发给李四")
    await app.backend.says(intent("change", "改成发给张三"), LiveEvent("turn_done"))
    assert not app.of("voice_steer")
    assert len(told_since(app)) == 1
    await app.session.close()


async def test_a_refused_request_whose_first_words_began_a_task_is_told_once():
    app = await early_app()
    await app.say("Open Calculator and add 5")
    await app.finish("Open Calculator and add 5")
    await app.backend.says(LiveEvent("heard", text="Open Calculator and add 5."), intent("request", "Close the notes"),
                           LiveEvent("turn_done"))
    await asyncio.sleep(0.02)
    assert len(app.of("voice_alert")) == 1 and not app.session._running()
    await app.session.close()


@pytest.mark.parametrize("spoken, quote, told", [
    ("打开计算器然后加五", "关闭备忘录", "没听清，请再说一遍"),
    ("Open Calculator and add 5", "Close the notes", "Didn't catch that request: say it again")])
async def test_a_task_begun_early_whose_sentence_has_no_transcript_is_told_once(spoken, quote, told):
    app = await early_app()
    await app.say(spoken)
    await app.finish(spoken)
    assert app.of("voice_request")
    await app.backend.says(intent("request", quote), LiveEvent("turn_done"))
    await asyncio.sleep(0.02)
    assert [e.fields["text"] for e in app.of("voice_alert")] == [told] and not app.session._running()
    await app.session.close()


async def spoken_over(app, then, kind):
    """A refused change, and the next sentence begun before its reply ended."""
    await app.speak("改成发给李四")
    await app.backend.says(intent("change", "改成发给张三"))
    await app.live.speech_start()
    await app.live.audio(b"\0" * 3200)
    await app.backend.says(LiveEvent("turn_done"))
    await app.backend.says(LiveEvent("heard", text=then))
    await app.live.speech_end()
    await app.backend.says(intent(kind, then), LiveEvent("turn_done"))


@pytest.mark.parametrize("pause", [None, "voice", "button"])
@pytest.mark.parametrize("then, kind", [("嗯", "ack"), ("暂停", "pause"), ("用深色主题", "change")])
async def test_a_refused_change_that_is_spoken_over_is_told_once(pause, then, kind):
    app = await running(pause)
    await spoken_over(app, then, kind)
    assert len([text for text in told_since(app) if "再说一遍" in text or "李四" in text]) == 1, told_since(app)
    await app.session.close()


async def test_a_refused_change_is_told_when_its_task_ends_before_its_reply():
    app = await running()
    await app.speak("改成发给李四")
    await app.backend.says(intent("change", "改成发给张三"))
    await app.send("stop", task="t1")
    await app.live.speech_start()
    await app.live.audio(b"\0" * 3200)
    await app.backend.says(LiveEvent("turn_done"), LiveEvent("heard", text="嗯"))
    await app.live.speech_end()
    await app.backend.says(intent("ack", "嗯"), LiveEvent("turn_done"))
    assert told_since(app) == ["没听清，请再说一遍"]
    await app.session.close()


async def test_a_pause_that_the_ear_took_for_a_change_asks_for_nothing_again():
    app = await running()
    await app.speak("停一下")
    await app.backend.says(intent("change", "停止下载"), LiveEvent("turn_done"))
    assert app.session._arbiter.paused and told_since(app) == []
    await app.session.close()


async def test_the_apps_own_voice_refused_asks_for_nothing_again():
    app = App()
    await asked_which(app)
    told = len(app.of("voice_alert"))
    await app.speak("位置")  # begins while the app's question still plays, which has this word
    await app.backend.says(LiveEvent("turn_done"), intent("request", "删除文件"), LiveEvent("turn_done"))
    assert not app.of("voice_request") and len(app.of("voice_alert")) == told
    await app.session.close()


async def test_of_two_refused_changes_the_bar_keeps_what_it_says_of_the_newer():
    app = await running()
    await app.speak("改成发给李四")
    await app.backend.says(intent("change", "改成发给张三"))
    await app.live.speech_start()
    await app.live.audio(b"\0" * 3200)
    await app.backend.says(LiveEvent("turn_done"), LiveEvent("heard", text="换成蓝色的"))
    await app.live.speech_end()
    await app.backend.says(intent("change", "换成红色的"), LiveEvent("turn_done"))
    assert "任务已暂停" in told_since(app)[-1] and "换成蓝色的" in told_since(app)[-1]
    await app.session.close()


async def test_a_refused_change_is_told_when_the_noise_over_it_is_taken_back():
    app = await running()
    await app.speak("改成发给李四")
    await app.backend.says(intent("change", "改成发给张三"))
    await app.send("pause", task="t1")
    await app.live.speech_start()
    app.live._turn.local = True  # not sent yet, so the detector can take it back
    await app.backend.says(LiveEvent("turn_done"))
    await app.live.speech_cancel()
    assert told_since(app) == ["没听清，请再说一遍"]
    await app.session.close()


async def test_a_question_back_stays_on_the_bar_after_a_refused_change():
    app = await running()
    await app.speak("改成发给李四")
    await app.backend.says(intent("change", "改成发给张三"))
    await app.live.speech_start()
    await app.live.audio(b"\0" * 3200)
    await app.backend.says(LiveEvent("turn_done"), LiveEvent("heard", text="点那个按钮"))
    await app.live.speech_end()
    await app.backend.says(intent("change", "点那个按钮", needs_which=True), LiveEvent("turn_done"))
    told = told_since(app)
    assert told[0] == "没听清，请再说一遍" and "哪一个" in told[-1] and len(told) == 2
    await app.session.close()


async def test_a_number_read_back_stays_on_the_bar_after_a_refused_change():
    app = await running(backend=Responds)
    await app.speak("改成发给李四")
    await app.backend.says(intent("change", "改成发给张三"))
    await app.live.speech_start()
    await app.live.audio(b"\0" * 3200)
    await app.backend.says(LiveEvent("turn_done"), once(PAY))
    await app.live.speech_end()
    await app.backend.says(intent("change", PAY), LiveEvent("turn_done"), LiveEvent("turn_done"))
    assert told_since(app) == ["没听清，请再说一遍", read_back(PAY)]
    await app.session.close()
