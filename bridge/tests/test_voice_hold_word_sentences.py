"""A sentence with a holding word in it that is more than a hold: with nothing to hold it is a request like any other,
and over a running task it pauses at once and the bar says why the task still waits."""
import asyncio
from dataclasses import replace

import pytest

from openskydive_bridge import live_gemini
from openskydive_bridge.live_gemini import GeminiLive
from openskydive_bridge.live_openai_realtime import OpenAIRealtime
from openskydive_bridge.live_port import ONE_HEARING
from openskydive_bridge.live_qwen import QwenLive

from . import test_live_gemini as live_gemini_socket
from . import test_live_openai_realtime as realtime_socket
from .test_live_voice import SLOW, App, LiveEvent, Steerable, ear
from .test_local_words import FakeSpotter, spoken, to_model
from .test_voice_whole_transcript import LOUD
from .test_voice_undelivered import Refusing, holder

STEPS = [("Reading", "app.read()")] * 30
WAIT_EN = "Wait for the page to load and then click submit"
WAIT_ZH = "等一下，改成发给李四"
FIRST = {WAIT_EN: "wait for", WAIT_ZH: "等一下", "Hold on, how far are you?": "hold on", "停车场的那一行": "停车场"}


def app_hearing(final, agent=None, **more):
    return App(agent or Steerable(STEPS, step_delay=SLOW), spotter=FakeSpotter(final, FIRST.get(final, final)), **more)


def hears(app, words):
    app.live._spotter.final = app.live._spotter.partial = words


async def replies(app, heard, *calls):
    await app.backend.says(LiveEvent("heard", text=heard), *calls, LiveEvent("turn_done"))
    await asyncio.sleep(0.02)


def alerts(app):
    return [e.fields["text"] for e in app.of("voice_alert")]


async def begins(app):
    """The overlay starts the request that voice sent it."""
    asked = app.of("voice_request")[-1].fields["text"]
    await app.send("start", task="t1", text=asked, mode="act")


# --- nothing to hold -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said", ["Pause the video", "Stop the timer", "暂停音乐", "Find bus stop"])
async def test_a_request_with_a_holding_word_starts_when_nothing_runs(said):
    app = app_hearing(said)
    await app.voice_on()
    await spoken(app)
    assert to_model(app), "the voice model never got the sentence"
    await replies(app, said, ear("request", said))
    assert [e.fields["text"] for e in app.of("voice_request")] == [said]
    await begins(app)
    assert holder(app) is None
    await app.session.close()


@pytest.mark.parametrize("said, kind", [("Pause the video", "pause"), ("停一下", "stop")])
async def test_the_bar_says_that_nothing_runs_when_the_model_takes_the_sentence_for_a_pause(said, kind):
    app = app_hearing(said)
    await app.voice_on()
    await spoken(app)
    await replies(app, said, ear(kind, said))
    assert not app.of("voice_request") and len(alerts(app)) == 1
    assert ("没有任务" if kind == "stop" else "No task is running") in alerts(app)[0]
    await app.session.close()


@pytest.mark.parametrize("said", ["Stop.", "停", "暂停", "hold on"])
async def test_only_a_holding_word_stays_on_this_machine_when_nothing_runs(said):
    app = app_hearing(said)
    await app.voice_on()
    await spoken(app)
    assert not to_model(app) and not app.of("voice_request")
    await app.session.close()


async def test_a_stop_while_the_request_before_it_is_undecided_still_holds_it():
    app = app_hearing("Open the mail app now")
    await app.voice_on()
    await spoken(app)  # its reply has not come yet
    hears(app, "Stop the timer")
    await spoken(app)
    assert app.of("voice_intent")[-1].fields["intent"] == "pause"
    await replies(app, "Open the mail app now", ear("request", "Open the mail app now"))
    assert not app.of("voice_request")
    await app.session.close()


async def test_a_stop_while_an_amount_waits_for_a_yes_does_not_start_a_task():
    app = app_hearing("pay 1500")
    await app.voice_on()
    await spoken(app)
    await app.backend.says(LiveEvent("heard", text="pay 1500", reason=ONE_HEARING), ear("request", "pay 1500"),
                           LiveEvent("turn_done"))
    assert alerts(app) and not app.of("voice_request")
    sent = len(to_model(app))
    hears(app, "Stop the payment")
    await spoken(app)
    assert len(to_model(app)) == sent and app.of("voice_intent")[-1].fields["intent"] == "pause"
    await app.session.close()


async def test_a_stop_while_the_app_asks_which_one_is_no_answer_to_it():
    app = app_hearing("Click it for me now")
    await app.voice_on()
    await spoken(app)
    await replies(app, "Click it for me now", ear("request", "Click it for me now", needs_which=True))
    sent = len(to_model(app))
    hears(app, "Stop it")
    await spoken(app)
    assert len(to_model(app)) == sent and app.of("voice_intent")[-1].fields["intent"] == "pause"
    assert not app.of("voice_request")
    await app.session.close()


# After 2 s a sentence goes to the model while it is said; the first words of the long one are a hold then.
@pytest.mark.parametrize("said, seconds, pictures", [
    ("Stop the timer", 0.5, 0), ("Stop the timer", 2.1, 0), ("Open the timer", 0.5, 1), ("Open the timer", 2.1, 1),
    (WAIT_EN, 0.5, 1), (WAIT_EN, 2.1, 0)])
async def test_a_short_sentence_with_a_holding_word_takes_no_picture_of_the_screen_along(said, seconds, pictures):
    app = app_hearing(said)
    app.live.providers = {"qwen": app.live._factory}

    async def picture():
        return b"jpeg"

    app.live._hands = replace(app.live._hands, picture=picture, may_show_idle=lambda: True)
    await app.voice_on(voice_provider="qwen")
    await app.live.speech_start()
    await app.live.audio(b"\1" * 640, speech_s=0.1)
    await asyncio.sleep(0.01)  # the picture is taken as you speak
    await app.live.audio(LOUD, speech_s=seconds)
    await app.live.speech_end()
    await app.backend.says(LiveEvent("heard", text=said), ear("request", said), LiveEvent("turn_done"))
    assert [s[0] for s in app.backend.sent].count("frame") == pictures
    assert [e.fields["text"] for e in app.of("voice_request")] == [said]
    await app.session.close()


async def test_a_stop_while_a_request_is_on_its_way_begins_it_held():
    app = app_hearing("Open the mail app now")
    await app.voice_on()
    await spoken(app)
    await replies(app, "Open the mail app now", ear("request", "Open the mail app now"))
    hears(app, "Stop the mail")
    await spoken(app)
    await begins(app)
    assert holder(app) == "voice"
    await app.session.close()


@pytest.mark.parametrize("said", ["Pause the video", "停一下", "暂停音乐"])
async def test_a_short_hold_over_a_running_task_pauses_and_stays_here(said):
    app = app_hearing(said)
    await app.voice_on()
    await app.start()
    await spoken(app)
    assert holder(app) == "voice" and not to_model(app) and not alerts(app)
    await app.session.close()


# --- over a running task -----------------------------------------------------------------------------------------
async def says_over_a_task(said, *calls, agent=None):
    app = app_hearing(said, agent)
    await app.voice_on()
    await app.start()
    await app.live.speech_start()
    await app.live.audio(b"\1" * 640)
    assert holder(app) == "voice"  # at once, on the first words
    await app.live.speech_end()
    await replies(app, said, *calls)
    return app


@pytest.mark.parametrize("said, says", [(WAIT_EN, "Say continue"), (WAIT_ZH, "说“继续”")])
async def test_a_taken_change_that_began_with_a_holding_word_says_why_the_task_waits(said, says):
    app = await says_over_a_task(said, ear("change", said))
    assert app.of("voice_steer")[-1].fields["text"] == said
    assert holder(app) == "voice"
    assert len(alerts(app)) == 1 and says in alerts(app)[0]
    go = "继续" if said == WAIT_ZH else "continue"
    hears(app, go)
    await spoken(app)
    await replies(app, go, ear("resume", go))
    assert holder(app) is None and len(alerts(app)) == 1
    await app.session.close()


@pytest.mark.parametrize("said, kind", [(WAIT_EN, "request"), (WAIT_EN, "ack"), ("Hold on, how far are you?", "question"),
                                        (WAIT_ZH, "chat")])
async def test_whatever_else_the_sentence_was_the_bar_says_why_the_task_waits(said, kind):
    app = await says_over_a_task(said, ear(kind, said))
    assert holder(app) == "voice" and len(alerts(app)) == 1
    assert "Change taken" not in alerts(app)[0] and "已收到修改" not in alerts(app)[0]
    hears(app, "嗯")
    await spoken(app)
    await replies(app, "嗯", ear("ack", "嗯"))
    assert holder(app) == "voice" and len(alerts(app)) == 1  # said once
    await app.session.close()


async def test_a_change_the_task_did_not_take_is_said_to_be_lost_and_continue_does_not_drop_it():
    app = await says_over_a_task(WAIT_EN, ear("change", WAIT_EN), agent=Refusing(STEPS, step_delay=SLOW))
    assert holder(app) == "voice"
    assert len(alerts(app)) == 1 and alerts(app)[0].startswith("Didn't catch that: paused")
    hears(app, "continue")
    await spoken(app)
    await replies(app, "continue", ear("resume", "continue"))
    assert holder(app) == "voice"
    await app.session.close()


async def test_a_sentence_the_model_made_no_call_for_is_said_to_be_lost():
    app = await says_over_a_task(WAIT_EN)
    assert holder(app) == "voice"
    assert len(alerts(app)) == 1 and alerts(app)[0].startswith("Didn't catch that: paused")
    await app.session.close()


async def test_a_vague_change_leaves_its_question_on_the_bar():
    said = "停车场的那一行"
    app = await says_over_a_task(said, ear("change", said, needs_which=True))
    assert holder(app) == "voice"
    assert alerts(app) == ["你指的是哪一个？说说它的名字、颜色或位置。"]
    await app.session.close()


async def test_the_reason_is_said_when_another_sentence_came_before_the_reply():
    app = app_hearing(WAIT_EN)
    await app.voice_on()
    await app.start()
    await spoken(app)
    hears(app, "then close the window again please")
    await spoken(app)
    await replies(app, WAIT_EN, ear("change", WAIT_EN))
    await replies(app, "then close the window again please", ear("change", "then close the window again please"))
    assert len(app.of("voice_steer")) == 2
    assert holder(app) == "voice" and len(alerts(app)) == 1
    await app.session.close()


async def test_resume_pressed_while_you_still_speak_is_not_undone_by_the_same_word():
    app = app_hearing(WAIT_EN)
    await app.voice_on()
    await app.start()
    await app.live.speech_start()
    await app.live.audio(b"\1" * 640)
    assert holder(app) == "voice"
    await app.send("resume", task="t1")
    await app.live.audio(b"\1" * 640)
    assert holder(app) is None
    await app.session.close()


@pytest.mark.parametrize("press", ["resume", "pause"])
async def test_no_reason_is_said_once_a_button_decided(press):
    app = app_hearing(WAIT_EN)
    await app.voice_on()
    await app.start()
    await spoken(app)
    await app.send(press, task="t1")
    await replies(app, WAIT_EN, ear("change", WAIT_EN))
    assert holder(app) != "voice" and not alerts(app)
    await app.session.close()


# --- through the voices themselves, each with a socket that sends nothing ------------------------------------------
def on_a_fake_socket(kind, env, sink):
    class Offline(kind):
        async def open(self, instructions, tools, on_event):
            self._instructions, self._tools = instructions, tools
            self.emit = self._on_event = on_event
            self.ws = self._ws = sink()

    return lambda: Offline(env)


def intent(kind, said):
    return {"kind": kind, "evidence": said, "complete": True}


async def gemini_answers(voice, kind, said):
    await voice.receive(live_gemini_socket.SPEECH)
    for event in (live_gemini_socket.WORDS(said), live_gemini_socket.call("intent", intent(kind, said)), live_gemini_socket.DONE):
        await voice.receive(event)


async def realtime_answers(voice, kind, said):
    for event in ({"type": "input_audio_buffer.committed", "item_id": "i1"},
                  {"type": "response.created", "response": {"id": "r1"}}, realtime_socket.words(said),
                  realtime_socket.call("intent", intent(kind, said)), realtime_socket.done()):
        await voice.receive(event)


VOICES = {
    "gemini": (on_a_fake_socket(GeminiLive, {"GEMINI_API_KEY": "k"}, live_gemini_socket.Sink), gemini_answers),
    "gpt-realtime": (on_a_fake_socket(OpenAIRealtime, {"OPENAI_API_KEY": "k"}, realtime_socket.Sink), realtime_answers),
    "qwen": (on_a_fake_socket(QwenLive, {"DASHSCOPE_REGION": "cn-beijing"}, realtime_socket.Sink), realtime_answers),
}


@pytest.mark.parametrize("voice", VOICES)
@pytest.mark.parametrize("said, runs", [("Stop the timer", False), (WAIT_EN, True)])
async def test_each_voice_starts_the_request_and_says_why_a_changed_task_waits(voice, said, runs, monkeypatch):
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.0)
    factory, answers = VOICES[voice]
    app = app_hearing(said, backend=factory)
    await app.voice_on()
    if runs:
        await app.start()
    await spoken(app)
    await answers(app.backend, "change" if runs else "request", said)
    await asyncio.sleep(0.05)
    if runs:
        assert holder(app) == "voice" and alerts(app)[-1].startswith("Change taken. Paused")
    else:
        assert [e.fields["text"] for e in app.of("voice_request")] == [said]
        await begins(app)
        assert holder(app) is None
    await app.session.close()
