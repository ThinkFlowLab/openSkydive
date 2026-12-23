"""Qwen: a sentence that the user has spoken over gets no reply. The bar names it, and the next sentence goes on as any
other. The real adapter and session on a fake socket: no model, sound or network."""

import base64
import json

import pytest

from openskydive_bridge.arbiter import voice_pause
from openskydive_bridge.live_port import DROPPED, LiveEvent
from openskydive_bridge.live_voice import SAY_AGAIN, SAY_AGAIN_ZH, UNDELIVERED_ZH

from .test_live_qwen import Offline
from .test_live_voice import SLOW, App, Steerable, ear
from .test_voice_number_yes import asked_with_nothing_running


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


async def two_sentences(user, first, second, kind, before=(), sent=("words", "call")):
    """What the server sends for the first sentence, and which of it (``before``) comes before the user speaks again."""
    await user.says("a")
    await user.begins("a")
    steps = {"words": lambda: user.writes("a", first), "call": lambda: user.calls("a", kind, first)}
    for name in before:
        await steps[name]()
    await user.says("b")
    for name in [name for name in sent if name not in before]:
        await steps[name]()
    await user.ends("a")
    await user.begins("b")
    await user.writes("b", second)
    await user.calls("b", "change" if user.app.session._running() else "request", second)
    await user.ends("b")


async def talking(running=False, paused=False):
    user = Speaker()
    await user.app.voice_on(voice_provider="qwen")
    if running:
        await user.app.start()
    if paused:
        user.app.session._arbiter.signal(voice_pause(), running=True)
    return user


def alerts(user):
    return [event.fields["text"] for event in user.app.of("voice_alert")]


CASES = [((), ("words", "call")), (("words",), ("words", "call")), (("call",), ("words", "call")), ((), ("words",))]


@pytest.mark.parametrize("before, sent", CASES)
@pytest.mark.parametrize("first, second, note", [("打开备忘录", "打开计算器", SAY_AGAIN_ZH), ("open notes", "open the calculator", SAY_AGAIN)])
async def test_a_request_spoken_over_is_named_and_the_next_one_starts(first, second, note, before, sent):
    user = await talking()
    await two_sentences(user, first, second, "request", before, sent)
    assert [event.fields["text"] for event in user.app.of("voice_request")] == [second]
    assert alerts(user) == [f"{note}: “{first}”"]
    await user.app.session.close()


@pytest.mark.parametrize("before, sent", CASES)
async def test_a_change_spoken_over_is_named_and_the_task_waits_after_the_next_one(before, sent):
    user = await talking(running=True)
    await two_sentences(user, "改成蓝色", "再放大一点", "change", before, sent)
    assert user.app.session._agent.steered == ["再放大一点"] and user.app.session._arbiter.paused
    assert alerts(user) == [f"{UNDELIVERED_ZH}: “改成蓝色”"]
    await user.app.session.close()


async def test_a_change_spoken_over_in_a_pause_is_named_once():
    user = await talking(running=True, paused=True)
    await two_sentences(user, "改成蓝色", "再放大一点", "change")
    assert [text for text in alerts(user) if "改成蓝色" in text] == [f"{UNDELIVERED_ZH}: “改成蓝色”"]
    await user.app.session.close()


@pytest.mark.parametrize("kind", ["ack", "chat"])
async def test_small_talk_spoken_over_is_not_named(kind):
    user = await talking()
    await two_sentences(user, "今天天气真好", "打开计算器", kind)
    assert alerts(user) == []
    await user.app.session.close()


async def test_a_request_that_was_taken_before_the_user_went_on_is_not_named():
    user = await talking()
    await two_sentences(user, "打开备忘录", "打开计算器", "request", before=("words", "call"))
    assert [event.fields["text"] for event in user.app.of("voice_request")] == ["打开备忘录"]
    assert not any("打开备忘录" in text for text in alerts(user))
    await user.app.session.close()


async def test_a_sound_that_nobody_wrote_down_is_not_told():
    user = await talking()
    await two_sentences(user, "", "打开计算器", "request", sent=("words",))
    assert alerts(user) == []
    await user.app.session.close()


async def test_words_that_only_this_computer_heard_are_named():
    user = await talking()
    await user.says("a")
    user.app.live._pending[0].local_words = "打开备忘录"
    await user.begins("a")
    await user.says("b")
    await user.ends("a")
    assert alerts(user) == [f"{SAY_AGAIN_ZH}: “打开备忘录”"]
    await user.app.session.close()


@pytest.mark.parametrize("marks", [{"faint": True}, {"near_playback": True}])
async def test_faint_speech_and_the_apps_own_words_are_not_named(marks):
    user = await talking()
    user.app.live._app_said["read out"] = "好的，正在打开备忘录。"
    await user.says("a")
    for name, value in marks.items():
        setattr(user.app.live._pending[0], name, value)
    await user.begins("a")
    await user.says("b")
    await user.writes("a", "正在打开备忘录")
    assert user.app.live._pending[0].heard == []  # its words are passed on at its end only
    await user.ends("a")
    assert alerts(user) == []
    await user.app.session.close()


async def test_a_no_that_was_spoken_over_ends_the_offer_of_a_number_read_back():
    app = await asked_with_nothing_running()
    await app.speak()
    await app.speak()
    await app.backend.says(LiveEvent("turn_done", reason=DROPPED, text="no, wait"), LiveEvent("heard", text="yes"),
                           ear("ack", "yes"), LiveEvent("turn_done"))
    assert app.of("voice_request") == []
    await app.session.close()


async def test_a_change_said_with_an_okay_is_named():
    user = await talking()
    await user.says("a")
    await user.begins("a")
    await user.says("b")
    await user.writes("a", "好的，打开备忘录")
    for kind in ("ack", "request", "ack"):
        await user.calls("a", kind, "好的，打开备忘录")
    await user.ends("a")
    assert alerts(user) == [f"{SAY_AGAIN_ZH}: “好的，打开备忘录”"]
    await user.app.session.close()


@pytest.mark.parametrize("running", [False, True])
async def test_a_question_that_was_being_answered_aloud_is_not_named(running):
    user = await talking(running=running)
    await user.says("a")
    await user.begins("a")
    await user.writes("a", "法国的首都是哪里")
    await user.ear.receive({"type": "response.audio.delta", "response_id": "a", "delta": base64.b64encode(bytes(4800)).decode()})
    await user.says("b")
    await user.ends("a")
    await user.begins("b")
    await user.writes("b", "打开计算器")
    await user.calls("b", "change" if running else "request", "打开计算器")
    await user.ends("b")
    assert not any(text.startswith(SAY_AGAIN_ZH) for text in alerts(user))
    assert (user.app.session._agent.steered if running else [e.fields["text"] for e in user.app.of("voice_request")]) == ["打开计算器"]
    await user.app.session.close()


async def test_a_reply_that_nobody_spoke_over_tells_nothing_new():
    user = await talking()
    await user.says("a")
    await user.begins("a")
    await user.writes("a", "打开备忘录")
    await user.calls("a", "request", "打开备忘录")
    await user.ends("a")
    assert alerts(user) == [] and len(user.app.of("voice_request")) == 1
    await user.app.session.close()
