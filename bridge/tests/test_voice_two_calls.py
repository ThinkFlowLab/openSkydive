"""One sentence that asks for two things comes from the voice model as two calls. The second is not carried out, and the task
never goes on with the old plan without a word about it. Through each backend's own message shapes; no network."""

import asyncio
import json

import pytest

from openskydive_bridge import live_gemini
from openskydive_bridge.arbiter import user_input
from openskydive_bridge.live_asr_chat import API_BASE_VARIABLE, CHAT_MODEL_VARIABLE, Server
from openskydive_bridge.live_asr_chat import Reply as ChatReply
from openskydive_bridge.live_gemini import GeminiLive
from openskydive_bridge.live_openai_realtime import OpenAIRealtime
from openskydive_bridge.live_openrouter import OpenRouterRealtime
from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_qwen import QwenLive, Reply
from openskydive_bridge.live_voice import STOP_IS_PAUSE, UNFINISHED_ZH

from .test_live_voice import SLOW, App, Steerable, call, ear
from .test_live_voice_answer import asking, until

ACK_THEN_CHANGE = "好的，改成发给李四"
UNDELIVERED = "没听清，任务已暂停，请再说一遍"


async def running_task():
    agent = Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW)
    app = App(agent)
    await app.voice_on()
    await app.start()
    return app, agent


async def said(app, heard, *calls):
    await app.speak(heard)
    await app.backend.says(*calls, LiveEvent("turn_done"))


def alerts(app):
    return [e.fields["text"] for e in app.of("voice_alert")]


@pytest.mark.parametrize("second", ["change", "request"])
async def test_a_change_after_an_ack_pauses_the_task_and_is_said_to_be_lost(second):
    app, agent = await running_task()
    await said(app, ACK_THEN_CHANGE, ear("ack", "好的"), ear(second, "改成发给李四"))
    assert app.session._arbiter.holder == "voice" and not agent.steered
    assert ("tool_result", "intent", "ignored: one call per sentence") in app.backend.sent
    assert alerts(app) == [f"{UNDELIVERED}: “{ACK_THEN_CHANGE}”"]
    await app.session.close()


async def test_a_change_from_the_older_tools_is_said_to_be_lost_too():
    app, _ = await running_task()
    await said(app, ACK_THEN_CHANGE, ear("ack", "好的"), call("steer", text="改成发给李四"))
    assert app.session._arbiter.holder == "voice" and len(alerts(app)) == 1
    await app.session.close()


async def test_a_call_when_nobody_spoke_says_nothing():
    app, _ = await running_task()
    await said(app, "好的", ear("ack", "好的"))
    await app.backend.says(ear("change", "改成发给李四"))
    assert not app.session._arbiter.paused and not alerts(app)
    await app.session.close()


async def test_a_change_after_a_pause_is_said_to_be_lost_and_continue_waits_for_it():
    app, agent = await running_task()
    await said(app, "先别动，把收件人改成李四", ear("pause", "先别动"), ear("change", "把收件人改成李四"))
    assert app.session._arbiter.holder == "voice" and alerts(app)[-1].startswith(UNDELIVERED)
    await said(app, "继续", ear("resume", "继续"))
    assert app.session._arbiter.paused
    await said(app, "把收件人改成李四", ear("change", "把收件人改成李四"))
    assert agent.steered
    await said(app, "继续", ear("resume", "继续"))
    assert not app.session._arbiter.paused
    await app.session.close()


@pytest.mark.parametrize("second", ["pause", "stop"])
async def test_a_pause_after_a_change_still_pauses(second):
    app, agent = await running_task()
    await said(app, "改成红色，先停一下看看", ear("change", "改成红色"), ear(second, "先停一下看看"))
    assert agent.steered and app.session._arbiter.holder == "voice" and not alerts(app)
    paused = app.of("voice_intent")[-1].fields
    assert (paused["intent"], paused["done"], paused["note"]) == ("pause", True, STOP_IS_PAUSE if second == "stop" else "")
    await app.session.close()


async def test_a_change_with_a_request_after_it_went_whole_to_the_task():
    app, agent = await running_task()
    sentence = "改成红色，然后再打开备忘录"
    await said(app, sentence, ear("change", "改成红色"), ear("request", "然后再打开备忘录"))
    assert agent.steered[0].endswith(sentence) and not app.session._arbiter.paused and not alerts(app)
    await app.session.close()


@pytest.mark.parametrize("second", [ear("ack", "好的"), ear("chat", "好的"), ear("change", "删除所有文件"), ear("change"),
                                    ear("change", "好的"), ear("pause", "好的")])
async def test_a_second_call_that_asks_for_nothing_the_user_said_changes_nothing(second):
    app, agent = await running_task()
    await said(app, "好的", ear("ack", "好的"), second)
    assert not app.session._arbiter.paused and not agent.steered and not alerts(app)
    await app.session.close()


async def test_a_request_after_small_talk_is_said_to_be_lost_when_no_task_runs():
    app = App()
    await app.voice_on()
    await said(app, "好的，打开备忘录", ear("ack", "好的"), ear("request", "打开备忘录"))
    assert alerts(app) == ["没听清，请再说一遍"] and not app.of("voice_request")
    await app.session.close()


async def test_the_app_s_own_words_coming_back_in_two_calls_lose_nothing():
    app, _ = await running_task()
    app.live._app_said[0], app.live._overlap.until = ACK_THEN_CHANGE, app.live._clock() + 5
    await said(app, ACK_THEN_CHANGE, ear("ack", "好的"), ear("change", "改成发给李四"))
    assert not app.session._arbiter.paused and not alerts(app)
    await app.session.close()


async def test_a_continue_with_a_change_in_it_goes_on_with_nothing():
    app, agent = await running_task()
    await said(app, "停一下", ear("pause", "停一下"))
    words = "继续，不过改成发给李四"
    await said(app, words, ear("resume", words), ear("change", words))
    assert app.session._arbiter.paused and not agent.steered
    assert alerts(app)[-1].startswith(UNDELIVERED)
    await app.session.close()


async def test_a_continue_goes_on_as_its_reply_ends():
    app, _ = await running_task()
    await said(app, "停一下", ear("pause", "停一下"))
    await app.speak("继续")
    await app.backend.says(ear("resume", "继续"))
    assert app.session._arbiter.paused
    await app.backend.says(LiveEvent("turn_done"))
    assert not app.session._arbiter.paused
    await app.session.close()


@pytest.mark.parametrize("words", ["好的，改成发给李四", "Yes, but send it to Anna"])
@pytest.mark.parametrize("second", ["change", "request", "pause"])
async def test_a_yes_with_more_in_the_sentence_allows_nothing_and_the_card_stays(words, second):
    app = await asking()
    await said(app, words, ear("answer", words, answer="allow"), ear(second, words))
    assert not app.of("voice_answer") and app.session._confirmations.waiting
    assert app.session._arbiter.holder == "voice" and len(alerts(app)) == (second != "pause")
    assert any(s[0] == "tool_result" and s[2].startswith("not done") for s in app.backend.sent)
    await app.session.close()


def yes(words):
    return ear("answer", words, answer="allow")


@pytest.mark.parametrize("words, calls", [
    ("可以，谢谢", [yes("可以，谢谢"), ear("ack", "谢谢")]), ("可以，发送吧", [yes("可以，发送吧"), ear("ack", "可以，发送吧")]),
    ("可以，发送吧", [yes("可以，发送吧"), ear("chat", "可以，发送吧")]), ("可以，发送吧", [yes("可以，发送吧"), yes("可以，发送吧")]),
    ("yes go ahead", [yes("yes go ahead"), ear("resume", "yes go ahead")]),
    ("yes go ahead", [yes("yes go ahead"), ear("unclear", "go ahead")]),
    ("可以，几点了", [yes("可以，几点了"), ear("question", "几点了")]), ("好的", [yes("好的"), ear("change", "好的")]),
    ("可以，发送吧", [yes("可以，发送吧"), ear("change", "删除文件")])])
async def test_a_second_call_that_asks_for_nothing_else_leaves_the_yes(words, calls):
    app = await asking()
    await said(app, words, *calls)
    assert [e.fields["allow"] for e in app.of("voice_answer")] == [True] and not alerts(app)
    await app.session.close()


@pytest.mark.parametrize("second", [ear("resume", "好了，继续吧"), ear("ack", "好了"), ear("chat", "好了，继续吧")])
async def test_a_second_call_that_asks_for_nothing_else_leaves_the_continue(second):
    app, _ = await running_task()
    await said(app, "停一下", ear("pause", "停一下"))
    await said(app, "好了，继续吧", ear("resume", "好了，继续吧"), second)
    assert not app.session._arbiter.paused and not alerts(app)
    await app.session.close()


async def test_a_yes_and_a_no_in_one_sentence_answer_nothing_and_the_bar_asks_again():
    app = await asking()
    words = "可以，不，不要"
    await said(app, words, yes(words), ear("answer", words, answer="deny"))
    assert not app.of("voice_answer") and app.session._open_question() is not None and alerts(app) == [UNFINISHED_ZH]
    await said(app, "不要", ear("answer", "不要", answer="deny"))
    assert [e.fields["allow"] for e in app.of("voice_answer")] == [False]
    await app.session.close()


async def test_a_yes_that_the_model_also_calls_a_stop_allows_nothing():
    app = await asking()
    await said(app, "不要", yes("不要"), ear("stop", "不要"))
    assert not app.of("voice_answer") and app.session._arbiter.holder == "voice"
    await app.session.close()


async def test_a_yes_whose_step_was_answered_by_a_click_meanwhile_is_not_asked_for_again():
    app = await asking(steps=(("Send the reply", "app.element(5).click()"), ("Send it again", "app.element(5).click()")))
    await app.speak("可以")
    await app.backend.says(yes("可以"))
    await app.send("answer", task="t1", id="c1", allow=True)
    await until(app, "confirm", 2)
    await app.live.speech_start()
    await app.backend.says(LiveEvent("turn_done"))
    assert not app.of("voice_answer") and not alerts(app)
    await app.session.close()


async def test_a_continue_whose_reply_never_ends_does_not_block_the_next_one():
    app, _ = await running_task()
    await said(app, "停一下", ear("pause", "停一下"))
    app.live._reply_timeout_s = 0.02
    await app.speak("继续")
    await app.backend.says(ear("resume", "继续"))
    async with asyncio.timeout(3):
        while app.live._pending or app.live._turn is not None:
            await asyncio.sleep(0.005)
    assert app.session._arbiter.paused and alerts(app) == [UNFINISHED_ZH]
    app.live._reply_timeout_s = 8.0
    await said(app, "继续", ear("resume", "继续"))
    assert not app.session._arbiter.paused
    await app.session.close()


async def test_a_yes_is_given_as_its_reply_ends_and_a_no_at_once():
    for words, allow in (("可以", True), ("不要", False)):
        app = await asking()
        await app.speak(words)
        await app.backend.says(ear("answer", words, answer="allow" if allow else "deny"))
        assert len(app.of("voice_answer")) == (not allow)
        await app.backend.says(LiveEvent("turn_done"))
        assert [e.fields["allow"] for e in app.of("voice_answer")] == [allow]
        await app.session.close()


@pytest.mark.parametrize("why", ["no end", "line drops", "a hum", "line drops under a hum"])
async def test_a_yes_that_is_lost_while_it_waits_allows_nothing_and_the_bar_asks_again(why):
    app = await asking()
    app.live._reply_timeout_s = 0.02 if why in ("no end", "line drops") else 8.0
    await app.speak("可以")
    await app.backend.says(yes("可以"))
    if "hum" in why:
        await app.live.speech_start()
    await app.backend.says(*{"no end": [], "a hum": [LiveEvent("turn_done")]}.get(why, [LiveEvent("closed", reason="gone")]))
    async with asyncio.timeout(3):
        while not alerts(app):
            await asyncio.sleep(0.005)
    assert not app.of("voice_answer") and app.session._open_question() is not None
    assert alerts(app)[0] == UNFINISHED_ZH and len(alerts(app)) == 1
    await app.session.close()


@pytest.mark.parametrize("words, lost", [("好的，改成发给李四", True), ("用红色", True), ("好的", False), ("ok thanks", False)])
async def test_an_ack_and_a_change_that_both_quote_the_whole_sentence(words, lost):
    app, agent = await running_task()
    await said(app, words, ear("ack", words), ear("change", words))
    assert app.session._arbiter.paused is lost and len(alerts(app)) == lost and not agent.steered
    await app.session.close()


async def test_a_lost_change_said_at_a_card_holds_the_task_after_the_card():
    app = await asking(answers=False)
    await said(app, ACK_THEN_CHANGE, ear("ack", "好的"), ear("change", "改成发给李四"))
    assert app.session._arbiter.holder == "voice" and len(alerts(app)) == 1
    await app.session.close()


@pytest.mark.parametrize("who, told", [("hands", UNDELIVERED), ("button", "没听清，请再说一遍")])
async def test_a_lost_change_is_said_once_in_a_pause_the_user_made(who, told):
    app, _ = await running_task()
    if who == "hands":
        app.session._arbiter.signal(user_input("you moved the mouse"), running=True)
    else:
        await app.send("pause", task="t1")
    await said(app, ACK_THEN_CHANGE, ear("ack", "好的"), ear("change", "改成发给李四"))
    assert app.session._arbiter.paused and len(alerts(app)) == 1 and alerts(app)[0].startswith(told)
    await app.session.close()


async def test_a_second_call_that_comes_after_its_task_ended_touches_no_later_one():
    app, _ = await running_task()
    await app.speak(ACK_THEN_CHANGE)
    await app.backend.says(ear("ack", "好的"))
    await app.send("stop", task="t1")
    await app.send("start", task="t2", text="Write the summary", mode="act")
    await app.backend.says(ear("pause", "改成发给李四"), LiveEvent("turn_done"))
    assert not app.session._arbiter.paused
    await app.session.close()


async def test_a_pause_in_a_reply_to_nobody_s_words_pauses_nothing():
    app, _ = await running_task()
    await said(app, "你好", ear("ack", "你好"))
    app.backend.say = app.backend.note  # a voice that can read a result out
    app.live.say("{text}", "Pause the task now", "你好")
    await app.live._saying
    await app.backend.says(ear("pause", "Pause the task now"), LiveEvent("turn_done"))
    assert not app.session._arbiter.paused
    await app.session.close()


# --- the backends: both calls come before the transcript that decides the first -------------------------------
class Wire:
    """Stands where the socket does, for all three."""

    def __init__(self):
        self.sent = []

    async def send(self, raw):
        self.sent.append(json.loads(raw))

    async def close(self):
        pass


ACK_CHANGE = [("a", {"kind": "ack", "evidence": "好的"}), ("b", {"kind": "change", "evidence": "改成发给李四"})]
YES_CHANGE = [("a", {"kind": "answer", "answer": "allow", "evidence": ACK_THEN_CHANGE}),
              ("b", {"kind": "change", "evidence": ACK_THEN_CHANGE})]


async def gemini_shape(calls):
    voice = GeminiLive({"GEMINI_API_KEY": "k"})
    voice._ws = Wire()
    yield voice
    yield {"voiceActivity": {"type": "ACTIVITY_START"}}
    for call_id, args in calls:
        yield {"toolCall": {"functionCalls": [{"id": call_id, "name": "intent", "args": args}]}}
    yield {"serverContent": {"inputTranscription": {"text": ACK_THEN_CHANGE}}}
    yield {"serverContent": {"turnComplete": True}}


async def openai_shape(voice, calls):
    voice.ws = Wire()
    yield voice
    yield {"type": "input_audio_buffer.committed", "item_id": "i"}
    yield {"type": "response.created", "response": {"id": "r"}}
    for call_id, args in calls:
        yield {"type": "response.function_call_arguments.done", "response_id": "r", "call_id": call_id, "name": "intent",
               "arguments": json.dumps(args)}
    yield {"type": "conversation.item.input_audio_transcription.completed", "item_id": "i", "transcript": ACK_THEN_CHANGE}
    yield {"type": "response.done", "response": {"id": "r"}}


async def from_a_socket(events):
    voice, got = await anext(events), []

    async def take(event):
        got.append(event)

    voice._on_event = voice.emit = take
    await voice.speech_start()
    await voice.audio(bytes(640))
    await voice.speech_end()
    async for message in events:
        await voice.receive(message)
    return got


async def from_a_chat_server(calls):
    server = Server.of({API_BASE_VARIABLE: "http://127.0.0.1:1/v1", CHAT_MODEL_VARIABLE: "local-vlm"})
    message = {"content": "", "tool_calls": [{"id": i, "function": {"name": "intent", "arguments": json.dumps(args)}}
                                             for i, args in calls]}
    return [LiveEvent("heard", text=ACK_THEN_CHANGE), *ChatReply.of({"choices": [{"message": message}]}, server).events()]


VOICES = {
    "gemini": lambda calls: from_a_socket(gemini_shape(calls)),
    "openai": lambda calls: from_a_socket(openai_shape(OpenAIRealtime({"OPENAI_API_KEY": "k"}), calls)),
    "openrouter": lambda calls: from_a_socket(openai_shape(
        OpenRouterRealtime({"OPENROUTER_API_KEY": "k"}, write_down=never_written), calls)),
    "qwen": lambda calls: from_a_socket(openai_shape(QwenLive({"DASHSCOPE_REGION": "beijing"}), calls)),
    "asr-chat": from_a_chat_server,
}


async def never_written(*_args, **_more):
    await asyncio.sleep(60)


@pytest.mark.parametrize("voice", VOICES)
async def test_each_voice_s_messages_for_an_ack_and_a_change_pause_the_task(voice, monkeypatch):
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.0)
    app, agent = await running_task()
    await app.speak()
    await app.backend.says(*await VOICES[voice](ACK_CHANGE))
    assert app.session._arbiter.holder == "voice" and not agent.steered and len(alerts(app)) == 1
    await app.session.close()


@pytest.mark.parametrize("voice", VOICES)
async def test_each_voice_s_messages_for_a_yes_and_a_change_allow_nothing(voice, monkeypatch):
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.0)
    app = await asking()
    await app.speak()
    await app.backend.says(*await VOICES[voice](YES_CHANGE))
    assert not app.of("voice_answer") and app.session._confirmations.waiting and len(alerts(app)) == 1
    await app.session.close()


@pytest.mark.parametrize("voice", VOICES)
async def test_each_voice_passes_the_second_call_on_before_the_reply_ends(voice, monkeypatch):
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.0)
    got = await VOICES[voice](ACK_CHANGE)
    assert [(e.kind, e.args.get("kind")) for e in got if e.kind in ("call", "turn_done")] == [
        ("call", "ack"), ("call", "change"), ("turn_done", None)]


async def test_qwen_passes_on_only_a_pause_of_a_reply_that_was_cut():
    voice, got = QwenLive({"DASHSCOPE_REGION": "beijing"}), []

    async def take(event):
        got.append(event.name)

    voice.emit = take
    turn = Reply(interrupted=True, held=LiveEvent("call", name="steer"), later=[LiveEvent("call", name="pause")])
    await voice._finish_steer(turn)
    assert got == ["pause"]
    voice.emit = None  # closed meanwhile
    await voice._finish_steer(Reply(held=LiveEvent("call", name="pause")))
    assert got == ["pause"]


async def test_a_reply_that_ends_once_voice_is_off_ends_no_sentence():
    app = await asking()
    await app.speak("可以")
    app.live.on = False
    await app.backend.says(LiveEvent("turn_done"))
    assert len(app.live._pending) == 1
    app.live.on = True
    await app.session.close()


async def test_a_change_with_a_stray_allow_in_it_is_carried_out_at_once():
    app, agent = await running_task()
    await app.speak("改成发给李四")
    await app.backend.says(ear("change", "改成发给李四", answer="allow"))
    assert agent.steered
    await app.session.close()
