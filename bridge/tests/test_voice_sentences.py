"""What cloud voice says of a sentence: in the language spoken, with the code of the same sentence for the page."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from openskydive_bridge import live_voice, voice_numbers
from openskydive_bridge.live_port import STEER, STOP, LiveEvent
from openskydive_bridge.messages import says

from .test_live_voice import App, ear


def said(event, field):
    return says(event.fields)[field]


@pytest.mark.parametrize(("english", "chinese"), [
    (live_voice.UNDELIVERED_EN, live_voice.UNDELIVERED_ZH), (live_voice.SAY_AGAIN, live_voice.SAY_AGAIN_ZH),
    (live_voice.WORD_PAUSED_EN, live_voice.WORD_PAUSED_ZH), (live_voice.CLARIFY_EN, live_voice.CLARIFY_ZH),
    (voice_numbers.read_back("pay 1500"), voice_numbers.read_back("付 1500")), (voice_numbers.heard_once("pay 1500"), voice_numbers.heard_once("付 1500")),
])
def test_both_languages_of_a_sentence_have_one_code(english, chinese):
    assert english != chinese and english.say == chinese.say


@pytest.mark.parametrize(("words", "text"), [("改成蓝色", "没听清，请再说一遍"), ("make it blue", "Didn't catch that request: say it again")])
async def test_a_notice_is_in_the_language_spoken_and_says_which_it_is(words, text):
    app = App()
    await app.voice_on()
    await app.speak(words)
    await app.backend.says(ear("unclear", words), LiveEvent("turn_done"))
    alert, note = app.of("voice_alert")[-1], app.of("voice_intent")[-1]
    assert alert.fields["text"] == note.fields["note"] == text
    assert said(alert, "text")["code"] == said(note, "note")["code"] == "voiceSaid.sayAgain"
    await app.session.close()


def test_the_words_of_a_lost_sentence_go_with_the_notice():
    for note, code in ((live_voice.UNDELIVERED_ZH, "undeliveredWords"), (live_voice.SAY_AGAIN, "sayAgainWords")):
        told = live_voice.quoting(note, "OPEN “IT”")
        assert told == f"{note}: “OPEN “IT””" and told.say == {"code": f"voiceSaid.{code}", "values": {"words": "OPEN “IT”"}}
    told = live_voice.quoting(live_voice.NO_REPLY_ZH, "打开")
    assert told == "没有收到回复，指令未执行: “打开”"
    assert told.say == {"code": "voiceSaid.quoting", "values": {"note": {"code": "voiceSaid.noReply", "values": {}}, "words": "打开"}}


@pytest.mark.parametrize("words", ["pay some", "付钱给他"])
def test_words_without_a_number_are_read_back_whole(words):
    assert words in voice_numbers.heard_once(words) and voice_numbers.heard_once(words).values == {"numbers": words}


async def test_what_was_not_done_says_so_with_a_code():
    app = App()
    live = app.live
    turn = SimpleNamespace(question="c1")
    assert [(done, note.code) for done, note in (await live._control(STOP), live._pause())] == [
        (False, "voiceSaid.noTask"), (False, "voiceSaid.nothingToPause")]
    done, note, submit = await live._apply(STEER, "", "make it blue", "make it blue")
    assert (done, note.code, submit) == (False, "voiceSaid.noTaskToChange", False)
    done, note = await live._answer_question(turn, None)
    assert (done, note.code) == (False, "voiceSaid.yesOrNoClick")
    done, note = await live._answer_question(turn, True)
    assert (done, note.code) == (False, "voiceSaid.noQuestion")
    live._hands = replace(live._hands, question=lambda: ("c2", "Send it?"))
    done, note = await live._answer_question(turn, True)
    assert (done, note.code) == (False, "voiceSaid.questionChanged")
    await app.session.close()


async def test_words_heard_with_no_call_are_not_said_to_be_unheard_while_a_task_runs():
    app = App()
    await app.voice_on()
    await app.start()
    await app.speak("open Notepad and write 456")
    await app.backend.says(LiveEvent("turn_done"))
    alert = app.of("voice_alert")[-1]
    assert app.session._arbiter.holder == "voice"
    assert said(alert, "text") == {"code": "voiceSaid.undeliveredWords", "values": {"words": "open Notepad and write 456"}}
    shown = live_voice.Message("voiceSaid.undeliveredWords", words="open Notepad")
    assert shown == "Heard “open Notepad” but it was not carried out. Paused: repeat it or press Resume."
    await app.session.close()


@pytest.mark.parametrize(("app_said", "told"), [
    ("请告诉我名字或位置", {"code": "voiceSaid.sayAgain", "values": {}}),
    ("", {"code": "voiceSaid.sayAgainWords", "values": {"words": "名字或位置"}}),
])
async def test_the_apps_own_words_are_not_quoted_as_the_users(app_said, told):
    app = App()
    await app.voice_on()
    await app.speak()
    turn = app.live._pending[0]
    app.live._app_said, turn.near_playback, turn.overlapped = {1: app_said}, True, True
    await app.backend.says(LiveEvent("heard", text="名字或位置"), LiveEvent("turn_done"))
    assert said(app.of("voice_alert")[-1], "text") == told
    await app.session.close()
