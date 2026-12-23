"""One sentence that asks for two things comes from the voice model as two calls. The second is not carried out, and the task
never goes on with the old plan without a word about it. Through each backend's own message shapes; no network."""

import json

import pytest

from openskydive_bridge import live_gemini
from openskydive_bridge.arbiter import user_input
from openskydive_bridge.live_gemini import GeminiLive
from openskydive_bridge.live_openai_realtime import OpenAIRealtime
from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_qwen import QwenLive, Reply
from openskydive_bridge.live_voice import STOP_IS_PAUSE

from .test_live_voice import SLOW, App, Steerable, call, ear
from .test_live_voice_answer import asking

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


async def test_a_continue_that_was_taken_leaves_nothing_out():
    app, _ = await running_task()
    await said(app, "停一下", ear("pause", "停一下"))
    await said(app, "继续播放", ear("resume", "继续播放"), ear("change", "播放"), ear("pause", "播放"))
    assert not app.session._arbiter.paused and not alerts(app)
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


CALLS = [("a", {"kind": "ack", "evidence": "好的"}), ("b", {"kind": "change", "evidence": "改成发给李四"})]


async def gemini_hears_two():
    voice = GeminiLive({"GEMINI_API_KEY": "k"})
    voice._ws = Wire()
    yield voice
    yield {"voiceActivity": {"type": "ACTIVITY_START"}}
    for call_id, args in CALLS:
        yield {"toolCall": {"functionCalls": [{"id": call_id, "name": "intent", "args": args}]}}
    yield {"serverContent": {"inputTranscription": {"text": ACK_THEN_CHANGE}}}
    yield {"serverContent": {"turnComplete": True}}


async def openai_shape(voice):
    voice.ws = Wire()
    yield voice
    yield {"type": "input_audio_buffer.committed", "item_id": "i"}
    yield {"type": "response.created", "response": {"id": "r"}}
    for call_id, args in CALLS:
        yield {"type": "response.function_call_arguments.done", "response_id": "r", "call_id": call_id, "name": "intent",
               "arguments": json.dumps(args)}
    yield {"type": "conversation.item.input_audio_transcription.completed", "item_id": "i", "transcript": ACK_THEN_CHANGE}
    yield {"type": "response.done", "response": {"id": "r"}}


async def test_qwen_passes_on_only_a_pause_of_a_reply_that_was_cut():
    voice, got = QwenLive({"DASHSCOPE_REGION": "beijing"}), []

    async def take(event):
        got.append(event.name)

    voice.emit = take
    turn = Reply(interrupted=True, held=LiveEvent("call", name="steer"), later=[LiveEvent("call", name="pause")])
    await voice._finish_steer(turn)
    assert got == ["pause"]


@pytest.mark.parametrize("script", [
    gemini_hears_two,
    lambda: openai_shape(OpenAIRealtime({"OPENAI_API_KEY": "k"})),
    lambda: openai_shape(QwenLive({"DASHSCOPE_REGION": "beijing"})),
], ids=["gemini", "openai", "qwen"])
async def test_each_voice_passes_the_second_call_on(script, monkeypatch):
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.0)
    events = script()
    voice, got = await anext(events), []

    async def take(event):
        got.append(event)

    voice._on_event = voice.emit = take
    await voice.speech_start()
    await voice.audio(bytes(640))
    await voice.speech_end()
    async for message in events:
        await voice.receive(message)
    assert [(e.kind, e.args.get("kind")) for e in got if e.kind in ("call", "turn_done")] == [
        ("call", "ack"), ("call", "change"), ("turn_done", None)]
