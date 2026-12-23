"""Cloud voice: the user's words may come after the model's reply has ended. They still count. Each voice's real adapter and
the session on a fake socket: no model, sound or network."""

import asyncio
import json

import pytest

from openskydive_bridge import live_openai_realtime, live_qwen
from openskydive_bridge.live_openai_realtime import OpenAIRealtime
from openskydive_bridge.live_qwen import QwenLive
from openskydive_bridge.live_voice import SAY_AGAIN

from .test_live_openai_realtime import Sink
from .test_live_voice import SLOW, App, Steerable

EARS = {"openai": lambda: OpenAIRealtime({"OPENAI_API_KEY": "k"}), "qwen": lambda: QwenLive({"DASHSCOPE_REGION": "cn-beijing"})}


@pytest.fixture(autouse=True)
def short_waits(monkeypatch):
    monkeypatch.setattr(OpenAIRealtime, "words_wait_s", 0.2)
    monkeypatch.setattr(live_qwen, "WORDS_WAIT_S", 0.2, raising=False)


class Talk:
    def __init__(self, provider):
        self.app = App(Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW))
        self.ear, self.provider = EARS[provider](), provider
        self.ear.open = self._open
        self.app.live.providers = {provider: lambda: self.ear}

    async def _open(self, instructions, tools, on_event):
        self.ear._instructions, self.ear._tools = instructions, tuple(tools)
        self.ear.ws, self.ear.emit = Sink(), on_event

    async def on(self, running=False):
        await self.app.voice_on(voice_provider=self.provider)
        if running:
            await self.app.start()

    async def says(self, item):
        await self.app.speak()
        await self.ear.receive({"type": "input_audio_buffer.committed", "item_id": item})
        await self.ear.receive({"type": "response.created", "response": {"id": item}})

    async def calls(self, item, words):
        await self.ear.receive({"type": "response.function_call_arguments.done", "response_id": item, "call_id": item,
                                "name": "intent", "arguments": json.dumps({"kind": "request", "evidence": words})})

    async def ends(self, item):
        await self.ear.receive({"type": "response.done", "response": {"id": item, "status": "completed"}})

    async def writes(self, item, words):
        await self.ear.receive({"type": "conversation.item.input_audio_transcription.completed", "item_id": item,
                                "transcript": words})


@pytest.mark.parametrize("provider", EARS)
async def test_a_request_whose_words_come_after_the_reply_starts(provider):
    talk = Talk(provider)
    await talk.on()
    await talk.says("a")
    await talk.calls("a", "open the calculator")
    await talk.ends("a")
    await talk.writes("a", "open the calculator")
    assert [event.fields["text"] for event in talk.app.of("voice_request")] == ["open the calculator"]
    assert not talk.ear.pending and not talk.app.live._pending
    await talk.app.session.close()


@pytest.mark.parametrize("provider", EARS)
async def test_late_words_that_got_no_call_are_told(provider):
    talk = Talk(provider)
    await talk.on()
    await talk.says("a")
    await talk.ends("a")
    await talk.writes("a", "open the calculator")
    assert [event.fields["text"] for event in talk.app.of("voice_alert")] == [SAY_AGAIN]
    assert not talk.ear.pending and not talk.app.live._pending
    await talk.app.session.close()


@pytest.mark.parametrize("provider", EARS)
async def test_a_cough_that_is_known_as_one_only_after_the_reply_does_not_pause_the_task(provider):
    talk = Talk(provider)
    await talk.on(running=True)
    await talk.says("a")
    await talk.ends("a")
    await talk.writes("a", "")
    assert not talk.app.session._arbiter.paused and talk.app.of("voice_alert") == []
    await talk.app.session.close()


@pytest.mark.parametrize("provider", EARS)
async def test_words_that_never_come_end_the_sentence_after_a_short_wait(provider):
    talk = Talk(provider)
    await talk.on()
    await talk.says("a")
    await talk.calls("a", "open the calculator")
    await talk.ends("a")
    await asyncio.sleep(0.3)
    assert talk.app.of("voice_request") == [] and not talk.ear.pending and talk.app.live._turn is None
    await talk.writes("a", "open the calculator")  # too late: it joins nothing
    assert talk.app.of("voice_request") == []
    await talk.app.session.close()


@pytest.mark.parametrize("provider", EARS)
async def test_the_next_sentence_keeps_its_own_reply_while_the_words_of_the_last_one_are_waited_for(provider):
    talk = Talk(provider)
    await talk.on()
    await talk.says("a")
    await talk.ends("a")
    await talk.says("b")
    await talk.writes("b", "open notes")
    await talk.calls("b", "open notes")
    await talk.ends("b")
    await asyncio.sleep(0.3)
    assert [event.fields["text"] for event in talk.app.of("voice_request")] == ["open notes"]
    assert not talk.ear.pending and not talk.app.live._pending
    await talk.app.session.close()
