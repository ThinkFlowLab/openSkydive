"""Qwen: a request or change that the user has spoken over is still their words, as with the other voices; going on after a
pause is not. The real adapter and session on a fake socket: no model, sound or network."""

import json

import pytest

from openskydive_bridge.arbiter import voice_pause

from .test_live_qwen import Offline
from .test_live_voice import SLOW, App, Steerable


class Speaker:
    """The user and the Qwen server: one reply per sentence, in order."""

    def __init__(self):
        self.app = App(Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW))
        self.ear = Offline({"DASHSCOPE_REGION": "cn-beijing"})
        self.app.live.providers = {"qwen": lambda: self.ear}

    async def says(self, item):
        await self.app.speak()
        await self.ear.receive({"type": "input_audio_buffer.committed", "item_id": item})

    async def begins(self, item):
        await self.ear.receive({"type": "response.created", "response": {"id": item}})

    async def writes(self, item, words):
        await self.ear.receive({"type": "conversation.item.input_audio_transcription.completed", "item_id": item,
                                "transcript": words})

    async def calls(self, item, kind, words):
        await self.ear.receive({"type": "response.function_call_arguments.done", "response_id": item, "call_id": item,
                                "name": "intent", "arguments": json.dumps({"kind": kind, "evidence": words})})

    async def ends(self, item):
        await self.ear.receive({"type": "response.done", "response": {"id": item}})


async def two_sentences(user, first, second, kind, early):
    """``early``: what the server sent for the first sentence before the user spoke again."""
    await user.says("a")
    await user.begins("a")
    steps = {"words": lambda: user.writes("a", first), "call": lambda: user.calls("a", kind, first)}
    for name in early:
        await steps[name]()
    await user.says("b")
    for name in [name for name in steps if name not in early]:
        await steps[name]()
    await user.ends("a")
    await user.begins("b")
    await user.writes("b", second)
    await user.calls("b", kind, second)
    await user.ends("b")


ORDERS = [(), ("words",), ("call",)]


@pytest.mark.parametrize("early", ORDERS)
async def test_a_request_spoken_over_starts_and_the_next_one_waits(early):
    user = Speaker()
    await user.app.voice_on(voice_provider="qwen")
    await two_sentences(user, "打开备忘录", "打开计算器", "request", early)
    assert [event.fields["text"] for event in user.app.of("voice_request")] == ["打开备忘录"]
    assert user.app.live._queued == ["打开计算器"]
    results = [sent["item"]["call_id"] for sent in user.ear.ws.sent if sent["type"] == "conversation.item.create"
               and sent["item"]["type"] == "function_call_output"]
    assert results == ["a", "b"]  # every call gets its result
    await user.app.session.close()


@pytest.mark.parametrize("early", ORDERS)
async def test_both_changes_reach_the_running_task_and_it_goes_on(early):
    user = Speaker()
    await user.app.voice_on(voice_provider="qwen")
    await user.app.start()
    await two_sentences(user, "改成蓝色", "再放大一点", "change", early)
    assert user.app.session._agent.steered == ["改成蓝色", "再放大一点"]
    assert not user.app.session._arbiter.paused
    await user.app.session.close()


@pytest.mark.parametrize("early", ORDERS)
async def test_a_continue_spoken_over_still_does_not_go_on(early):
    user = Speaker()
    await user.app.voice_on(voice_provider="qwen")
    await user.app.start()
    user.app.session._arbiter.signal(voice_pause(), running=True)
    await user.says("a")
    await user.begins("a")
    if "words" in early:
        await user.writes("a", "继续")
    await user.says("b")
    if "words" not in early:
        await user.writes("a", "继续")
    await user.calls("a", "resume", "继续")
    await user.ends("a")
    assert user.app.session._arbiter.paused
    await user.app.session.close()
