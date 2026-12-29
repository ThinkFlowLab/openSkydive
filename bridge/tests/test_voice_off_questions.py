"""Cloud voice: a question the app asked ("which one?", a number read back) ends when voice goes off, whatever turned it
off, and outlives a lost connection. No model, network or key: a fake backend says what the model answers."""

import asyncio
import json

import pytest

from openskydive_bridge.live_asr_chat import API_BASE_VARIABLE, CHAT_MODEL_VARIABLE, AsrChatLive
from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import CLARIFY_EN, CLARIFY_ZH
from openskydive_bridge.messages import Message
from openskydive_bridge.voice_numbers import read_back

from .test_live_asr_chat import ScriptedAsr, _chat_response, _mock_transport
from .test_live_voice import App, call, ear
from .test_live_voice_answer import asking, until
from .test_live_voice_clarify import Responds
from .test_live_voice_numbers import once

PAY = "给李四转账一千五百"


async def switched_off(app):
    await app.send("set_live_voice", on=False, why="switch")


async def bar_closed(app):
    await app.send("set_live_voice", on=False, why="overlay_closed")


async def cap_reached(app):
    cap, app.live._cap = app.live._cap, 0.01
    await app.backend.says(LiveEvent("usage", usd=0.02))
    app.live._cap = cap


async def microphone_lost(app):
    await app.send("voice_device_failed", reason="unavailable")


async def private_mode(app):
    await app.send("private_mode", on=True)
    await app.send("private_mode", on=False)


async def input_failed(app):
    await app.live.turn_off(Message("voiceOff.inputStopped"))


WAYS = [switched_off, bar_closed, cap_reached, microphone_lost, private_mode, input_failed]


async def which_one(words="click it"):
    app = App(backend=Responds)
    await app.voice_on()
    await app.speak(words)
    await app.backend.says(ear("request", words, needs_which=True), LiveEvent("turn_done"))
    return app


async def answered(app, words):
    await app.speak(words)
    await app.backend.says(ear("request", words), LiveEvent("turn_done"))
    return [event.fields["text"] for event in app.of("voice_request")]


@pytest.mark.parametrize("goes_off", WAYS)
async def test_a_number_read_back_before_voice_went_off_is_not_confirmed_in_the_next_session(goes_off):
    app = App(backend=Responds)
    await app.voice_on()
    await app.speak()
    await app.backend.says(once(PAY), call("start_task", text=PAY), LiveEvent("turn_done"), LiveEvent("turn_done"))
    assert app.of("voice_alert")[-1].fields["text"] == read_back(PAY)
    await goes_off(app)
    assert not app.live.on
    await app.voice_on()
    await app.speak("可以")
    await app.backend.says(ear("ack", "可以"), LiveEvent("turn_done"))
    assert app.of("voice_request") == []
    await app.session.close()


@pytest.mark.parametrize("goes_off", WAYS)
async def test_a_request_after_voice_went_off_is_not_the_answer_to_which_one(goes_off):
    app = await which_one()
    await app.backend.says(LiveEvent("turn_done"))
    await goes_off(app)
    assert not app.live.on
    await app.voice_on()
    assert await answered(app, "open calendar") == ["open calendar"]
    await app.session.close()


async def test_another_provider_gets_no_question_of_the_one_before():
    app = App(backend=Responds)
    app.live.providers = {"qwen": app.live._factory, "openai": app.live._factory}
    await app.send("set_live_voice", on=True, voice_provider="qwen")
    await app.speak()
    await app.backend.says(once(PAY), call("start_task", text=PAY), LiveEvent("turn_done"), LiveEvent("turn_done"))
    await switched_off(app)
    await app.send("set_live_voice", on=True, voice_provider="openai")
    await app.speak("可以")
    await app.backend.says(ear("ack", "可以"), LiveEvent("turn_done"))
    assert app.live.provider == "openai" and app.of("voice_request") == []
    await app.session.close()


async def test_a_number_read_back_outlives_a_lost_connection():
    app = App(backend=Responds)
    await app.voice_on()
    await app.speak()
    await app.backend.says(once(PAY), call("start_task", text=PAY), LiveEvent("turn_done"), LiveEvent("turn_done"))
    await app.backend.says(LiveEvent("closed", reason="network"))
    assert app.live.on
    await app.speak("可以")
    await app.backend.says(ear("ack", "可以"), LiveEvent("turn_done"))
    assert [event.fields["text"] for event in app.of("voice_request")] == [PAY]
    await app.session.close()


@pytest.mark.parametrize("words, question, answer", [("click it", CLARIFY_EN, "the blue one"), ("点那个", CLARIFY_ZH, "，红色的那个")])
async def test_which_one_is_shown_when_the_connection_is_lost_before_it_is_said(words, question, answer):
    app = await which_one(words)
    assert app.of("voice_alert") == []  # it is about to be said aloud
    await app.backend.says(LiveEvent("closed", reason="network"))
    assert [event.fields["text"] for event in app.of("voice_alert")] == [question]
    [request] = await answered(app, answer)
    assert request.startswith(words) and request.endswith(answer.lstrip("，"))
    await app.session.close()


async def test_which_one_is_not_shown_again_once_it_was_said():
    app = await which_one()
    await app.backend.says(LiveEvent("audio", data=b"\1\0" * 400), LiveEvent("turn_done"))
    await app.backend.says(LiveEvent("closed", reason="network"))
    assert app.of("voice_alert") == []
    await app.session.close()


def _intent(kind, words, **more):
    function = {"name": "intent", "arguments": json.dumps({"kind": kind, "evidence": words, **more})}
    return _chat_response(calls=[{"id": words, "type": "function", "function": function}])


async def local_chat(*sentences):
    """The voice that hears on this computer, asks a chat server and never speaks; it takes ``sentences`` in turn."""
    app = App()
    asr = ScriptedAsr([words for words, _ in sentences])
    transport = _mock_transport([reply for _, reply in sentences], [])
    app.live.providers = {"asr-chat": lambda: AsrChatLive({API_BASE_VARIABLE: "http://127.0.0.1:1/v1", CHAT_MODEL_VARIABLE: "local-vlm"},
                                                          asr_factory=lambda: asr, transport=transport)}
    await app.send("set_live_voice", on=True, voice_provider="asr-chat")
    return app


async def heard_and_answered(app):
    await app.speak()
    async with asyncio.timeout(5):
        while app.live._turn is not None:
            await asyncio.sleep(0.01)


async def test_the_local_chat_voice_forgets_a_number_when_it_goes_off_too():
    app = await local_chat((PAY, _intent("request", PAY)), ("可以", _intent("ack", "可以")))
    await heard_and_answered(app)
    assert app.of("voice_alert")[-1].fields["text"] == read_back(PAY)
    await switched_off(app)
    await app.send("set_live_voice", on=True, voice_provider="asr-chat")
    await heard_and_answered(app)
    assert app.of("voice_request") == []
    await app.session.close()


async def test_a_voice_that_cannot_speak_shows_which_one():
    app = await local_chat(("click it", _intent("request", "click it", needs_which=True)))
    await heard_and_answered(app)
    assert [event.fields["text"] for event in app.of("voice_alert")] == [CLARIFY_EN]
    await app.session.close()


async def test_a_card_still_takes_a_click_after_voice_went_off():
    app = await asking()
    await switched_off(app)
    card = app.of("confirm")[-1].fields
    await app.send("answer", task=card["task"], id=card["id"], allow=True)
    await until(app, "done")
    assert app.of("done")[0].fields["steps"] == 1
    await app.session.close()
