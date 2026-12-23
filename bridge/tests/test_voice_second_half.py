"""Cloud voice: a breath may split one sentence, and its second half never runs without its first. Every voice's real adapter
and the session on a fake socket: no model, sound or network."""

import asyncio
import json

import pytest

from openskydive_bridge.live_asr_chat import API_BASE_VARIABLE, AsrChatLive
from openskydive_bridge.live_voice import HALF_MISSED_EN, HALF_MISSED_ZH, JOIN_GAP_S, joined
from openskydive_bridge.voice_numbers import needs_checking

from .test_live_asr_chat import ScriptedAsr, _chat_response, _mock_transport
from .test_live_gemini import DONE, SPEECH, WORDS
from .test_live_gemini import call as gemini_call
from .test_live_voice import SLOW, App, Steerable
from .test_local_words import FakeSpotter
from .test_voice_owed_replies import REALTIME, Offline, RealtimeServer

HALVES = [("whatever you do, do not", "delete the second note", "whatever you do, do not, delete the second note"),
          ("please don't", "send it to Anna", "please don't, send it to Anna"),
          ("千万不要", "删除第二条备忘录", "千万不要，删除第二条备忘录")]
VOICES = [*REALTIME, "gemini", "asr-chat"]


class Talk:
    """The user, and a voice model that answers each sentence in turn with one ``intent`` call, or none."""

    def __init__(self, provider, here=""):
        self.provider, self.spotter = provider, FakeSpotter(here)
        self.app = App(Steerable([("Reading", "app.read()")] * 60, step_delay=SLOW), spotter=self.spotter)
        self.replies, self.server = [], None

    async def on(self, running=False):
        if self.provider == "gemini":
            self.ear = Offline({"GEMINI_API_KEY": "k"})
        elif self.provider == "asr-chat":
            self.heard = ScriptedAsr([])
            self.ear = AsrChatLive({API_BASE_VARIABLE: "http://127.0.0.1:1/v1"}, asr_factory=lambda: self.heard,
                                   transport=_mock_transport(self.replies, []))
        else:
            self.server = RealtimeServer(REALTIME[self.provider])
            self.ear = self.server.ear
        self.app.live.providers = {self.provider: lambda: self.ear}
        await self.app.voice_on(voice_provider=self.provider)
        if running:
            await self.app.start()

    async def says(self, words, kind, here=None, transcript=True, **more):
        """One sentence and all of the model's reply to it. ``here``: what this computer's recognizer writes."""
        self.spotter.final = words if here is None else here
        args = {"kind": kind, "evidence": words, **more}
        if self.provider == "asr-chat":
            self.heard._items.append(words)
            call = {"id": words, "type": "function", "function": {"name": "intent", "arguments": json.dumps(args)}}
            self.replies.append(_chat_response(calls=[call] if kind else None))
        elif self.server:
            self.server.words.append(words)
        await self.app.live.speech_start()
        await self.app.live.audio(bytes(3200))
        await self.app.live.speech_end()
        if self.provider == "gemini":
            await self.ear.receive(SPEECH)
            for message in ([WORDS(words)] if transcript else []) + ([gemini_call("intent", args, words)] if kind else []) + [DONE]:
                await self.ear.receive(message)
        elif self.server:
            await self.server.catch_up()
            await self._realtime(words, args if kind else None, transcript)
        async with asyncio.timeout(3):
            while self.app.live._pending and self.app.live._unchecked is None:  # a question back waits to be said
                await asyncio.sleep(0.01)

    async def _realtime(self, words, args, transcript):
        if transcript:
            await self.ear.receive({"type": "conversation.item.input_audio_transcription.completed",
                                    "item_id": f"i{self.server.items}", "transcript": words})
            await asyncio.sleep(0.01)
        if args:
            await self.ear.receive({"type": "response.function_call_arguments.done", "response_id": self.server.replies[0],
                                    "call_id": words, "name": "intent", "arguments": json.dumps(args)})
        await self.server.finish()

    def pause(self, seconds):
        n, end = self.app.live._last_end
        self.app.live._last_end = (n, end - seconds)

    def requests(self):
        return [event.fields["text"] for event in self.app.of("voice_request")]

    def taken(self, both, one_hearing):
        """Whether ``both`` went on as one, or was read back: "千万" is a number too, and one hearing of it is not enough."""
        if one_hearing and needs_checking(both):
            return self.sent() == [] and self.app.live._unchecked[3] == both
        return self.sent() == [both]

    def sent(self):
        return self.requests() + self.app.session._agent.steered

    def alerts(self):
        return [event.fields["text"] for event in self.app.of("voice_alert")]


@pytest.mark.parametrize("provider", VOICES)
@pytest.mark.parametrize("kind", ["unclear", "chat", ""])
@pytest.mark.parametrize("first, second, both", HALVES)
async def test_the_second_half_starts_only_together_with_the_first(provider, kind, first, second, both):
    talk = Talk(provider)
    await talk.on()
    await talk.says(first, kind)
    await talk.says(second, "request")
    assert talk.taken(both, one_hearing=provider == "asr-chat")
    await talk.app.session.close()


@pytest.mark.parametrize("provider", VOICES)
@pytest.mark.parametrize("kind", ["unclear", "chat", ""])
@pytest.mark.parametrize("first, second, both", HALVES)
async def test_a_running_task_gets_both_halves_as_one_change(provider, kind, first, second, both):
    talk = Talk(provider)
    await talk.on(running=True)
    await talk.says(first, kind)
    await talk.says(second, "change")
    assert talk.taken(both, one_hearing=provider == "asr-chat")
    await talk.app.session.close()


@pytest.mark.parametrize("second_kind", ["request", "change"])
@pytest.mark.parametrize("first, second, both", HALVES)
async def test_words_that_only_this_computer_wrote_down_count_as_known(first, second, both, second_kind):
    talk = Talk("openai")
    await talk.on(running=second_kind == "change")
    await talk.says(first, "", transcript=False)
    await talk.says(second, second_kind)
    assert talk.taken(both, one_hearing=True)
    await talk.app.session.close()


@pytest.mark.parametrize("running", [False, True])
@pytest.mark.parametrize("first, second, both", HALVES)
async def test_when_nobody_has_the_first_half_nothing_runs_and_all_of_it_is_asked_for(first, second, both, running):
    app = App(Steerable([("Reading", "app.read()")] * 60, step_delay=SLOW), backend=None)  # no recognizer on this computer
    talk = Talk("openai")
    talk.app = app
    await talk.on(running=running)
    await talk.says(first, "", transcript=False)
    await talk.says(second, "change" if running else "request")
    assert talk.requests() == [] and app.session._agent.steered == []
    assert (HALF_MISSED_ZH if first == "千万不要" else HALF_MISSED_EN) in talk.alerts()
    assert app.session._arbiter.paused is running
    await app.session.close()


async def test_three_parts_go_together_in_the_order_said():
    talk = Talk("openai")
    await talk.on()
    for words, kind in (("whatever you do", "chat"), ("do not", "unclear"), ("delete the second note", "request")):
        await talk.says(words, kind)
    assert talk.requests() == ["whatever you do, do not, delete the second note"]
    await talk.app.session.close()


async def test_a_request_said_after_a_pause_stands_alone():
    talk = Talk("openai")
    await talk.on()
    await talk.says("what a nice day", "chat")
    talk.pause(JOIN_GAP_S + 0.1)
    await talk.says("open notes", "request")
    assert talk.requests() == ["open notes"]
    await talk.app.session.close()


async def test_two_whole_requests_stay_two():
    talk = Talk("openai")
    await talk.on(running=True)
    await talk.says("open the calculator", "request")
    await talk.says("open notes", "request")
    assert talk.app.live._queued == ["open the calculator", "open notes"]
    await talk.app.session.close()


@pytest.mark.parametrize("kind, words", [("ack", "嗯"), ("ack", "okay"), ("", ""), ("unclear", "嗯。"), ("chat", "Mm-hmm."),
                                         ("", "Um…"), ("unclear", "呃")])
async def test_a_hum_is_no_first_half(kind, words):
    talk = Talk("openai")
    await talk.on()
    await talk.says(words, kind, transcript=bool(words))
    await talk.says("open notes", "request")
    assert talk.requests() == ["open notes"]
    await talk.app.session.close()


@pytest.mark.parametrize("words", ["uh-uh", "mm-mm", "不", "no", "um no", "don't"])
async def test_a_short_no_is_a_first_half(words):
    talk = Talk("openai")
    await talk.on()
    await talk.says(words, "unclear")
    await talk.says("delete the second note", "request")
    assert talk.requests() == [joined(words, "delete the second note")]
    await talk.app.session.close()


async def test_words_lost_while_a_task_runs_still_hold_it_when_a_request_follows():
    talk = Talk("openai")
    await talk.on(running=True)
    await talk.says("make it eight times seven", "")
    await talk.says("then open notes", "request")
    assert talk.app.live._queued == ["make it eight times seven, then open notes"]
    assert talk.app.session._arbiter.paused
    await talk.app.session.close()


async def test_a_long_number_in_a_half_that_only_this_computer_heard_is_read_back():
    talk = Talk("openai")
    await talk.on()
    await talk.says("for account 12345678", "", transcript=False)
    await talk.says("transfer it to Anna", "request")
    assert talk.requests() == [] and "12345678" in talk.alerts()[-1]
    await talk.app.session.close()
