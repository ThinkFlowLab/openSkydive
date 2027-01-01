"""The speaker button: what Cloud voice says aloud, and that muted it says nothing and asks nothing aloud."""

import asyncio

import pytest

from openskydive_bridge.live_port import ONE_HEARING, LiveEvent
from openskydive_bridge.live_voice import NO_YES_WORD, ON_SCREEN, SAID_MOST, SAY_RESULT, Ledger, _language
from openskydive_bridge.messages import Message
from openskydive_bridge.protocol import Event

from .test_live_voice import SLOW, App, FakeAgent, Steerable, call
from .test_live_voice_clarify import Responds

PCM = LiveEvent("audio", data=b"\1\7" * 400)


PAY = "TRANSFER ONE THOUSAND FIVE HUNDRED TO ANNA"


class Says(Responds):
    async def say(self, text):
        self.sent.append(("say", text))


def said(app):
    return [s[1] for s in app.backend.sent if s[0] == "say"]


async def until(ready, most=3.0):
    async with asyncio.timeout(most):
        while not ready():
            await asyncio.sleep(0.005)


async def finished(**voice):
    """A task that ended by itself, with its answer."""
    app = App(FakeAgent([("Reading", "app.read()")]), backend=Says)
    await app.voice_on(**voice)
    await app.live._connect()
    await app.start()
    await until(lambda: app.of("done"))
    await asyncio.sleep(0.02)
    return app


async def test_the_result_is_said_when_a_task_ends_and_its_reply_can_ask_for_nothing():
    app = await finished()
    assert said(app) == [SAY_RESULT.format(text=app.of("done")[0].fields["summary"], language=_language("Export this report"))]
    await app.backend.says(PCM, call("start_task", text="delete everything"), LiveEvent("turn_done"))
    assert app.of("voice_audio") and not app.of("voice_request") and app.live._turn is None and not app.live._pending
    assert not app.of("voice_intent") and not app.of("voice_alert")  # and the user is not told of a lost request
    await app.session.close()


async def test_muted_the_result_is_neither_asked_for_nor_played():
    app = await finished(voice_sound=False)
    assert said(app) == []
    await app.backend.says(PCM)
    assert not app.of("voice_audio")
    await app.session.close()


async def test_muting_cuts_what_is_being_said_and_the_sound_can_come_back():
    app = await finished()
    await app.backend.says(PCM)
    before = len(app.of("voice_audio")), len(app.of("voice_cut"))
    await app.send("voice_sound", on=False)
    await app.backend.says(PCM)
    assert (len(app.of("voice_audio")), len(app.of("voice_cut"))) == (before[0], before[1] + 1)
    await app.send("voice_sound", on=True)
    await app.backend.says(PCM)
    assert len(app.of("voice_audio")) > before[0]
    await app.session.close()


async def test_a_voice_is_heard_until_it_is_muted():
    app = App(backend=Says)
    app.live.turn_on()  # with no word about the sound
    await app.live._connect()
    app.live.say(SAY_RESULT, "Done", "Export it")
    await until(lambda: said(app))
    await app.session.close()


async def test_only_muting_a_voice_that_is_on_cuts_it():
    app = await finished()
    cuts = len(app.of("voice_cut"))
    await app.send("voice_sound", on=True)
    assert len(app.of("voice_cut")) == cuts
    await app.live.turn_off("")
    cuts = len(app.of("voice_cut"))
    await app.send("voice_sound", on=False)
    assert len(app.of("voice_cut")) == cuts and not app.live.sound
    await app.session.close()


async def test_one_thing_is_said_at_a_time_and_nothing_once_the_connection_is_gone():
    app = await finished()
    first = app.live._turn
    app.live.say(SAY_RESULT, "Another", "Export it")
    app.live._turn = None  # its reply is still owed
    app.live.say(SAY_RESULT, "A third", "Export it")
    await asyncio.sleep(0.02)
    assert len(said(app)) == 1
    app.live._pending.clear()
    app.live.say(SAY_RESULT, "A fourth", "Export it")
    await asyncio.sleep(0.02)
    assert len(said(app)) == 2 and app.live._turn.n == first.n + 1
    app.live._turn, backend = None, app.live._backend
    app.live._pending.clear()
    app.live.say(SAY_RESULT, "A fifth", "Export it")
    app.live._backend = None
    await asyncio.sleep(0.02)
    assert app.live._turn is None and len(said(app)) == 2
    app.live._backend = backend
    await app.session.close()


async def test_a_result_that_would_pass_the_cap_is_not_said(tmp_path):
    app = App(FakeAgent([("Reading", "app.read()")]), backend=Says, cap=0.01)
    app.live._ledger = Ledger(tmp_path / "spend.jsonl")
    app.live._ledger.add(0.004)
    await app.voice_on()
    await app.live._connect()
    await app.start()
    await until(lambda: not app.live.on)
    assert said(app) == []
    await app.session.close()


async def test_the_user_speaking_over_the_result_cuts_it():
    app = await finished()
    await app.backend.says(PCM)
    cuts = len(app.of("voice_cut"))
    await app.live.speech_start()
    assert len(app.of("voice_cut")) == cuts + 1
    await app.session.close()


async def test_nothing_is_said_while_the_user_speaks_or_after_a_stop():
    app = App(Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW), backend=Says)
    await app.voice_on()
    await app.live._connect()
    await app.start()
    await app.send("stop", task="t1")
    await asyncio.sleep(0.02)
    assert said(app) == []  # it did not end by itself
    await app.live.speech_start()
    app.live.say(SAY_RESULT, "Done", "Export it")
    await asyncio.sleep(0.02)
    assert said(app) == []
    await app.session.close()


async def test_what_the_voice_says_while_a_task_is_paused_is_no_lost_instruction():
    app = App(Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW), backend=Says)
    await app.voice_on()
    await app.live._connect()
    await app.start()
    assert app.live._hands.pause()
    app.live.say(SAY_RESULT, "Read me", "Export it")
    await until(lambda: said(app))
    await app.backend.says(PCM, LiveEvent("turn_done"))
    assert app.live._turn is None and app.session._arbiter.paused and not app.of("voice_alert")
    await app.session.close()


async def test_a_voice_that_cannot_read_out_says_nothing():
    app = App(FakeAgent([("Reading", "app.read()")]), backend=Responds)
    await app.voice_on()
    await app.live._connect()
    await app.start()
    await until(lambda: app.of("done"))
    await asyncio.sleep(0.02)
    assert not app.live._pending and app.live._turn is None
    await app.session.close()


async def test_muted_an_unclear_request_is_asked_on_screen_and_the_task_stays_held():
    agent = Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW)
    app = App(agent, backend=Says)
    await app.voice_on(voice_sound=False)
    await app.start()
    await app.speak("点那个按钮")
    # The ear says the change does not name its thing (RFC v2: ``needs_which``, no word patterns).
    await app.backend.says(LiveEvent("call", call_id="c1", name="intent",
                                     args={"kind": "change", "evidence": "点那个按钮", "needs_which": True}),
                           LiveEvent("turn_done"))
    assert agent.steered == [] and app.session._arbiter.paused and app.live._turn is None
    assert app.of("voice_alert") and not any(s[0] == "respond" for s in app.backend.sent)
    await app.session.close()


@pytest.mark.parametrize("fields, asked", [({}, 1), ({"voice_sound": False}, 0)])
async def test_a_step_that_waits_for_an_ok_is_asked_aloud_and_on_screen_or_muted_on_screen_only(fields, asked):
    app = App(FakeAgent([("Send the message", "app.element(1).click()")]), backend=Says)
    await app.voice_on(**fields)
    await app.live._connect()
    await app.start()
    await until(lambda: app.of("confirm"))
    await asyncio.sleep(0.02)
    assert len(said(app)) == asked and all(app.of("confirm")[0].fields["question"] in text for text in said(app))
    await app.session.close()


async def test_a_question_is_read_out_in_the_language_the_task_was_asked_in():
    app = App(FakeAgent([("Send the message", "app.element(1).click()")]), backend=Says)
    await app.voice_on()
    await app.live._connect()
    await app.send("start", task="t1", text="把消息发出去", mode="act")
    await until(lambda: said(app))
    assert "in Chinese" in said(app)[0]
    await app.session.close()


async def test_a_question_that_a_spoken_yes_cannot_answer_says_where_to_answer_it():
    app = App(FakeAgent([("Send the message", "app.element(1).click()")]), backend=Says)
    await app.voice_on()
    await app.live._connect()
    await app.start()
    await until(lambda: said(app))
    assert said(app)[0].endswith(ON_SCREEN)
    await app.session.close()


async def test_a_key_in_a_result_does_not_reach_the_voice(monkeypatch):
    key = "AQ" + "x7" * 20
    monkeypatch.setenv("GEMINI_API_KEY", key)
    app = await finished()
    app.live._turn = None
    app.live._pending.clear()
    app.live.say(SAY_RESULT, "z" * (SAID_MOST - 10) + key, "Export it")  # cut at SAID_MOST, half the key would be left
    await until(lambda: len(said(app)) == 2)
    assert key[:6] not in said(app)[1]
    await app.session.close()


@pytest.mark.parametrize(("request_text", "spoken"), [
    ("打开计算器", "Chinese"), ("電卓をひらいてください", "Japanese"), ("계산기를 열어 줘", "Korean"),
    ("Ouvre la calculatrice", "the user speaks"), ("Open the calculator", "the user speaks"),
    ("Type 明天下午三点开会 into Notepad", "the user speaks")])
def test_it_speaks_the_language_of_the_request(request_text, spoken):
    assert spoken in _language(request_text)


async def heard_once(**voice):
    agent = Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW)
    app = App(agent, backend=Says)
    await app.voice_on(**voice)
    await app.start()
    await app.speak()
    await app.backend.says(LiveEvent("heard", text=PAY, reason=ONE_HEARING), call("steer", text=PAY), LiveEvent("turn_done"))
    return app, agent


async def test_with_the_sound_on_a_number_heard_once_is_read_back_in_digits_and_waits():
    app, agent = await heard_once()
    assert agent.steered == [] and app.session._arbiter.paused
    assert app.of("voice_alert")[-1].fields["text"] == "I heard 1500. Is that right?"
    await app.session.close()


async def test_muted_a_number_heard_once_is_shown_and_the_task_goes_on():
    app, agent = await heard_once(voice_sound=False)
    await until(lambda: agent.steered)
    assert agent.steered[-1].endswith(PAY) and not app.session._arbiter.paused
    assert app.of("voice_alert")[-1].fields["text"] == "Heard: 1500"
    assert not any(s[0] == "respond" for s in app.backend.sent)
    await app.session.close()


@pytest.mark.parametrize("local, cloud, taken", [
    ("ADD ONE HUNDRED TWENTY NINE THOUSAND THREE HUNDRED TWELVE", "Add 129,312", True),
    ("ADD ONE HUNDRED TWENTY NINE THOUSAND THREE HUNDRED TWELVE", "Add 129,321", False)])
async def test_a_number_the_recognizer_wrote_in_words_is_compared_with_the_transcript_s_digits(local, cloud, taken):
    agent = Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW)
    app = App(agent, backend=Says)
    await app.voice_on()
    await app.start()
    await app.speak(cloud)
    app.live._turn.local_words = local
    await app.backend.says(call("steer", text=cloud), LiveEvent("turn_done"))
    await asyncio.sleep(0.05)
    assert bool(agent.steered) is taken
    await app.session.close()


# A result said aloud is the app's own voice, as the ear's replies are (2026-12-22): its echo is told by what it says
# (``voice_decide.echoes``) and only cuts it; the user's own words over it are theirs.
def ear(kind, evidence):
    return LiveEvent("call", call_id="c2", name="intent", args={"kind": kind, "evidence": evidence})


@pytest.mark.parametrize("result, words, theirs", [("任务完成，三加五等于八。", "三加五等于八", False),
                                                  ("任务完成，三加五等于八。", "打开计算器", True),
                                                  ("任务完成。", "三加五等于八", True)])
async def test_the_echo_of_a_spoken_result_is_dropped_and_the_user_s_words_over_it_are_kept(result, words, theirs):
    app = await finished()
    await app.backend.says(LiveEvent("said", text=result), PCM)
    app.live._overlap.until = app.live._clock() + 3  # the result is still being played
    await app.speak(words)
    await app.backend.says(LiveEvent("turn_done"), ear("request", words), LiveEvent("turn_done"))
    assert [e.fields["text"] for e in app.of("voice_request")] == ([words] if theirs else [])
    await app.session.close()


ANSWER = b"\1\7" * 24_000 * 20  # 20 s


async def number_read_back(app):
    await app.speak()
    app.live._turn.local_words = PAY
    await app.backend.says(LiveEvent("heard", text=PAY, reason=ONE_HEARING), call("steer", text=PAY), LiveEvent("turn_done"),
                           LiveEvent("audio", data=b"\1\7" * 24_000 * 3))


async def says_yes(app):
    await app.speak("yes")
    app.live._turn.local_words = "YES"
    await app.backend.says(LiveEvent("turn_done"))
    await asyncio.sleep(0.05)


@pytest.mark.parametrize("card", [False, True])
@pytest.mark.parametrize("after_s", [0.6, 4, 8])
async def test_a_number_read_back_over_an_old_answer_is_heard_alone_and_the_yes_is_for_it(after_s, card):
    now = [100.0]
    agent = Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW)
    app = App(agent, backend=Says, clock=lambda: now[0])
    await app.voice_on()
    await app.start()
    await app.speak("what is in this message?")
    await app.backend.says(LiveEvent("audio", data=ANSWER), LiveEvent("turn_done"))
    now[0] += 2
    await number_read_back(app)
    assert app.live._overlap.until < now[0] + 4  # the read-back alone, nothing of the 18 s before it
    waits = asyncio.get_running_loop().create_future()
    if card:  # one opens meanwhile
        app.live.say("{text}", "Send the message?", "", waits)
        await asyncio.sleep(0.02)
        assert app.live._overlap.until > now[0] + 2.9  # the number, which a yes would be for, is heard to its end
    await app.backend.says(LiveEvent("turn_done"))
    now[0] += after_s
    await says_yes(app)
    assert len(agent.steered) == 1 and agent.steered[0].endswith(PAY)
    assert not app.of("voice_answer") and not waits.done()
    await app.session.close()


@pytest.mark.parametrize("asked, told", [("把消息发出去", True), ("Send the message", False), ("メッセージを送ってください", False)])
@pytest.mark.parametrize("answers", [True, False])
async def test_a_question_read_out_in_chinese_is_told_to_leave_out_the_word_that_answers_it(asked, told, answers):
    """A yes that the app itself just said is taken for its echo. What the question quotes is still read as it stands."""
    title = "Send “输入名称 123”"
    app = App(FakeAgent([(title, "app.element(1).click()")]), backend=Says)
    await app.voice_on(voice_answers=answers)
    await app.live._connect()
    await app.send("start", task="t1", text=asked, mode="act")
    await until(lambda: said(app))
    text = said(app)[0]
    assert title in text and app.of("confirm")[0].fields["question"] in text
    assert (NO_YES_WORD in text) is told
    await app.session.close()


@pytest.mark.parametrize("title", ["发送：文件名改成确认书", "发送“確認”", "Send “Confirm order”"])
async def test_a_question_that_has_the_word_itself_is_read_out_with_nothing_said_against_it(title):
    app = App(FakeAgent([(title, "app.element(1).click()")]), backend=Says)
    await app.voice_on(voice_answers=True)
    await app.live._connect()
    await app.send("start", task="t1", text="把消息发出去", mode="act")
    await until(lambda: said(app))
    assert title in said(app)[0] and NO_YES_WORD not in said(app)[0]
    await app.session.close()


@pytest.mark.parametrize("request_text, tag, spoken, no_yes_word", [
    ("把消息发出去", "en", "in English", False), ("Send the message to Mara now", "zh-CN", "in Chinese", True)])
async def test_a_question_is_read_out_in_the_interface_s_language_whatever_the_task_was_asked_in(request_text, tag, spoken, no_yes_word):
    app = App(FakeAgent([("Send the message", "app.element(1).click()")]), backend=Says)
    await app.voice_on(ui_language=tag)
    await app.live._connect()
    await app.send("start", task="t1", text=request_text, mode="act", ui_language=tag)
    await until(lambda: said(app))
    assert spoken in said(app)[0] and (NO_YES_WORD in said(app)[0]) == no_yes_word
    await app.session.close()


async def test_a_question_follows_the_interface_s_language_as_the_last_request_brought_it():
    app = App(FakeAgent([("Send the message", "app.element(1).click()")]), backend=Says)
    await app.voice_on(ui_language="zh-CN")
    await app.live._connect()
    await app.send("start", task="t1", text="把消息发出去", mode="act", ui_language="en")
    await until(lambda: said(app))
    assert "in English" in said(app)[0]
    await app.session.close()


@pytest.mark.parametrize("tag, spoken", [("en", "in English"), ("zh-CN", "in Chinese")])
@pytest.mark.parametrize("asked", ["永久删除旧资料", "Permanently delete 旧资料"])
async def test_a_question_is_read_out_with_the_folder_by_its_own_name_and_shown_with_all_of_its_path(asked, tag, spoken):
    """The voice spelled out a path of any letters, or left some of it out: the same question took 7 to 16 s (Windows, 12-31)."""
    app = App(FakeAgent([]), backend=Says)
    await app.voice_on(voice_answers=True, ui_language=tag)
    await app.live._connect()
    app.session._asked_for = asked
    shown = []
    folder = r"D:\Claude\osd-sim-1zo0um6g\测试文件夹"
    question = Message("ask.deletesForGood", item=Message("ask.deletedFolder", name="旧资料"), folder=folder)
    app.session._to_the_app(shown.append)(Event("confirm", {"task": "t1", "id": "c1", "question": question}))
    await until(lambda: said(app))
    [text] = said(app)
    assert spoken in text and "osd-sim" not in text and "D:" not in text
    for told in ("Delete the folder", "旧资料", "for good", "测试文件夹", "cannot be restored"):
        assert told in text
    assert folder in shown[0].fields["question"] and folder in app.session._asked[2]
    await app.session.close()
