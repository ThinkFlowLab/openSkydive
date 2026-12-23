"""Cloud voice: the user goes on talking before a question back or an answer has been said. Each voice's real adapter with a
socket that answers as its server does; no model, sound or network."""

import asyncio
import json

import pytest

from openskydive_bridge.live_gemini import GeminiLive
from openskydive_bridge.live_openai_realtime import OpenAIRealtime
from openskydive_bridge.live_openrouter import OpenRouterRealtime, Words
from openskydive_bridge.live_qwen import QwenLive

from .test_live_gemini import AUDIO, DONE, SPEECH, WORDS, Sink
from .test_live_gemini import call as gemini_call
from .test_live_voice import SLOW, App, Steerable
from .test_local_words import FakeSpotter

VAGUE, WHICH = "点那个按钮", "红色的那个"
ASKED, REQUEST = "法国的首都是哪里", "打开计算器"
CUT = {"serverContent": {"interrupted": True}}


class RealtimeServer:
    """What GPT Realtime, also through OpenRouter, and Qwen answer: one reply per ``response.create``, and an end for a
    reply that is cancelled."""

    def __init__(self, make):
        self.words: list[str] = []
        self.ear = make(self)
        self.ear.open = self.open
        self.read = self.items = 0
        self.replies: list[str] = []  # begun and not ended
        self.begun = 0

    async def open(self, instructions, tools, on_event):
        self.ear._instructions, self.ear._tools = instructions, tuple(tools)
        self.ear.ws, self.ear.emit = Sink(), on_event

    async def catch_up(self):
        """Answers what the adapter sent since the last time."""
        sent = self.ear.ws.sent
        while self.read < len(sent):
            kind = sent[self.read]["type"]
            self.read += 1
            if kind == "input_audio_buffer.commit":
                self.items += 1
                await self.ear.receive({"type": "input_audio_buffer.committed", "item_id": f"i{self.items}"})
            elif kind == "response.create":
                self.begun += 1
                self.replies.append(f"r{self.begun}")
                await self.ear.receive({"type": "response.created", "response": {"id": self.replies[-1]}})
            elif kind == "response.cancel" and self.replies:
                await self.end()

    async def end(self):
        await self.ear.receive({"type": "response.done", "response": {"id": self.replies.pop(0), "status": "completed"}})

    async def answer(self, words, kind, **more):
        await self.catch_up()
        await self.ear.receive({"type": "conversation.item.input_audio_transcription.completed",
                                "item_id": f"i{self.items}", "transcript": words})
        await asyncio.sleep(0.01)  # OpenRouter's words come from a request of their own
        await self.ear.receive({"type": "response.function_call_arguments.done", "response_id": self.replies[0],
                                "call_id": f"c{self.begun}", "name": "intent",
                                "arguments": json.dumps({"kind": kind, "evidence": words, **more})})

    async def finish(self):
        await self.end()
        await self.catch_up()


def openrouter(server):
    async def write_down(key, pcm):
        return Words(server.words.pop(0), 0.0)

    return OpenRouterRealtime({"OPENROUTER_API_KEY": "k"}, write_down=write_down)


REALTIME = {"openai": lambda _: OpenAIRealtime({"OPENAI_API_KEY": "k"}), "openrouter": openrouter,
            "qwen": lambda _: QwenLive({"DASHSCOPE_REGION": "cn-beijing"})}


class Offline(GeminiLive):
    async def open(self, instructions, tools, on_event):
        self._instructions, self._tools, self._ws, self._on_event = instructions, tuple(tools), Sink(), on_event
        self._configured = self._state()


class Hearing(App):
    def __init__(self):
        self.spotter = FakeSpotter("")
        super().__init__(Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW), spotter=self.spotter)


async def voice(provider, ear, running):
    app = Hearing()
    app.live.providers = {provider: lambda: ear}
    await app.voice_on(voice_provider=provider)
    if running:
        await app.start()
    return app


async def begin(app, words):
    """The user starts to speak; the sentence stays on this computer until it ends."""
    app.spotter.final = words
    await app.live.speech_start()
    await app.live.audio(bytes(3200))


def started(app, running):
    return app.session._agent.steered if running else [event.fields["text"] for event in app.of("voice_request")]


@pytest.mark.parametrize("running", [False, True])
@pytest.mark.parametrize("provider", REALTIME)
@pytest.mark.parametrize("first, kind, second, taken", [
    (VAGUE, {"kind": "request", "needs_which": True}, WHICH, f"{VAGUE}，{WHICH}"),
    (ASKED, {"kind": "question"}, REQUEST, REQUEST)])
@pytest.mark.parametrize("begun", ["before the reply", "before the reply ends"])
async def test_a_sentence_begun_before_the_reply_has_ended_is_taken(provider, running, first, kind, second, taken, begun):
    server = RealtimeServer(REALTIME[provider])
    server.words = [first, second, "打开备忘录"]
    app = await voice(provider, server.ear, running)
    await begin(app, first)
    await app.live.speech_end()
    await server.catch_up()
    if begun == "before the reply":
        await begin(app, second)
    await server.answer(first, **kind)
    if begun == "before the reply ends":
        await begin(app, second)
    await server.finish()
    await app.live.speech_end()
    await server.catch_up()
    await server.answer(second, "change" if running else "request")
    await server.finish()
    await asyncio.sleep(0.02)
    assert [words.endswith(taken) for words in started(app, running)] == [True]
    assert "live_intent_dropped" not in [event for event, _ in app.marks]
    assert not server.ear.pending and not app.live._pending
    await app.session.close()


@pytest.mark.parametrize("provider", REALTIME)
async def test_which_one_is_still_asked_when_the_user_waits_for_it(provider):
    server = RealtimeServer(REALTIME[provider])
    server.words = [VAGUE, WHICH]
    app = await voice(provider, server.ear, running=False)
    await begin(app, VAGUE)
    await app.live.speech_end()
    await server.answer(VAGUE, "request", needs_which=True)
    await server.finish()
    assert server.begun == 2 and len(server.ear.pending) == len(app.live._pending) == 1
    await begin(app, WHICH)  # over the question
    await app.live.speech_end()
    await server.answer(WHICH, "request")
    await server.finish()
    assert started(app, False) == [f"{VAGUE}，{WHICH}"]
    assert not server.ear.pending and not app.live._pending
    await app.session.close()


async def gemini_reply(ear, words, call_id, kind, ends=True, **more):
    await ear.receive(SPEECH)
    await ear.receive(WORDS(words))
    await ear.receive(gemini_call("intent", {"kind": kind, "evidence": words, **more}, call_id))
    if ends:
        await ear.receive(DONE)


@pytest.mark.parametrize("running", [False, True])
@pytest.mark.parametrize("first, kind, second, taken", [
    (VAGUE, {"kind": "request", "needs_which": True}, WHICH, f"{VAGUE}，{WHICH}"),
    (ASKED, {"kind": "question"}, REQUEST, REQUEST)])
@pytest.mark.parametrize("begun", ["before the reply", "before the reply ends", "after it, before the question"])
@pytest.mark.parametrize("while_said, once_sent", [
    ([], []), ([], [CUT, DONE]), ([], [AUDIO, CUT, DONE]), ([AUDIO], [CUT, DONE]), ([AUDIO], [CUT, AUDIO, DONE]),
    ([AUDIO, DONE], []), ([AUDIO, gemini_call("intent", {"kind": "chat", "evidence": "?"}, "c9")], [CUT, DONE])],
    ids=["never begun", "cut before it began", "begun and cut", "cut while said", "audio after the cut", "said to its end",
         "with a call of its own"])
async def test_what_is_left_of_a_question_never_ends_the_sentence_said_over_it(
        running, first, kind, second, taken, begun, while_said, once_sent):
    """A cut reply ends with ``interrupted``, then ``turnComplete`` (Live API reference)."""
    ear = Offline({"GEMINI_API_KEY": "k"})
    app = await voice("gemini", ear, running)
    await begin(app, first)
    await app.live.speech_end()
    if begun == "before the reply":
        await begin(app, second)
    await gemini_reply(ear, first, "c1", ends=False, **kind)
    if begun == "before the reply ends":
        await begin(app, second)
    await ear.receive(DONE)
    if begun == "after it, before the question":
        await begin(app, second)
    asked = any("WHEN_IDLE" in json.dumps(message) for message in ear._ws.sent)
    for message in while_said if asked else []:
        await ear.receive(message)
    await app.live.speech_end()
    for message in once_sent if asked else []:
        await ear.receive(message)
    await gemini_reply(ear, second, "c2", "change" if running else "request")
    await asyncio.sleep(0.02)
    assert [words.endswith(taken) for words in started(app, running)] == [True]
    assert not ear.pending and not app.live._pending
    await app.session.close()


async def unsaid_question(before_the_reply_ends):
    """The user spoke over a vague request before "which one?" had begun, and has just finished the next sentence."""
    ear = Offline({"GEMINI_API_KEY": "k"})
    app = await voice("gemini", ear, running=False)
    await begin(app, VAGUE)
    await app.live.speech_end()
    await gemini_reply(ear, VAGUE, "c1", "request", ends=not before_the_reply_ends, needs_which=True)
    await begin(app, WHICH)
    if before_the_reply_ends:
        await ear.receive(DONE)
    await app.live.speech_end()
    return app, ear


@pytest.mark.parametrize("before_the_reply_ends", [False, True])
async def test_a_call_that_beats_its_words_is_the_next_sentences_own(before_the_reply_ends):
    app, ear = await unsaid_question(before_the_reply_ends)
    await ear.receive(gemini_call("intent", {"kind": "request", "evidence": WHICH}, "c2"))
    await ear.receive(WORDS(WHICH))
    await ear.receive(DONE)
    assert started(app, False) == [f"{VAGUE}，{WHICH}"]
    await app.session.close()


@pytest.mark.parametrize("before_the_reply_ends", [False, True])
async def test_a_reply_with_nothing_in_it_still_ends_the_next_sentence(before_the_reply_ends):
    app, ear = await unsaid_question(before_the_reply_ends)
    await ear.receive(DONE)
    assert not ear.pending and not app.live._pending and app.live._turn is None
    await app.session.close()
