"""Tests for AsrChatLive: local streaming X-ASR + OpenAI-compatible Chat Completions backend."""

from __future__ import annotations

import asyncio
import json
import threading
from types import SimpleNamespace

import httpx
import pytest

from openskydive_bridge import __main__ as bridge_main, live_asr_chat, local_words, realtime_backend, speech_detect
from openskydive_bridge.fake_agent import FakeAgent
from openskydive_bridge.live_asr_chat import (
    API_BASE_VARIABLE, CHAT_MODEL_VARIABLE, CONTEXT_HEAD, DEFAULT_CHAT_MODEL, KEY_VARIABLE,
    MAX_IMAGE_BYTES, UNPRICED_REMOTE_USD, VISION_VARIABLE, AsrChatLive, available, chat_completions_url, cost_usd, normalize_api_base,
)
from openskydive_bridge.live_port import INSTRUCTIONS, INTENT_TOOL, ONE_HEARING, LiveEvent
from openskydive_bridge.live_qwen import PROGRESS_NOTE
from openskydive_bridge.live_voice import LiveVoice, VoiceHands
from openskydive_bridge.protocol import Command
from openskydive_bridge.redact import Redactor
from openskydive_bridge.scope import EveryApp
from openskydive_bridge.session import Session

from .test_live_voice import _silero_stand_in
from .test_local_words import FakeSpotter

FAKE_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"\x00" * 32
FAKE_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


LOCAL_CHAT = {API_BASE_VARIABLE: "http://127.0.0.1:8000/v1", CHAT_MODEL_VARIABLE: "local-vlm"}


class ScriptedAsr:
    def __init__(self, transcripts: list[str]) -> None:
        self._items = list(transcripts)
        self.chunks: list[bytes] = []

    def begin(self) -> None:
        self.chunks.append(b"")

    def accept(self, pcm: bytes) -> None:
        if self.chunks:
            self.chunks[-1] += pcm

    def finish(self) -> str:
        return self._items.pop(0) if self._items else ""


def _chat_response(content: str = "", calls: list[dict] | None = None, usage: dict | None = None) -> dict:
    msg: dict = {"role": "assistant", "content": content or None}
    if calls:
        msg["tool_calls"] = calls
    body: dict = {"choices": [{"message": msg}]}
    if usage is not None:
        body["usage"] = usage
    return body


def _mock_transport(responses: list[dict], captured: list[dict], delay_s: float = 0.0) -> httpx.MockTransport:
    async def handler(request: httpx.Request) -> httpx.Response:
        if delay_s > 0:
            await asyncio.sleep(delay_s)
        captured.append({"url": str(request.url), "auth": request.headers.get("authorization"),
                         "body": json.loads(request.content.decode("utf-8"))})
        return httpx.Response(200, json=responses.pop(0) if responses else _chat_response())

    return httpx.MockTransport(handler)


@pytest.mark.parametrize("url,expected", [
    ("https://api.deepseek.com/", "https://api.deepseek.com"),
    ("http://127.0.0.1:11434/v1/", "http://127.0.0.1:11434/v1"),
    ("http://localhost:8000/v1", "http://localhost:8000/v1"),
    ("http://[::1]:8000/v1/", "http://[::1]:8000/v1"),
    ("http://[::ffff:127.0.0.1]:8000", "http://[::ffff:127.0.0.1]:8000"),
])
def test_normalize_api_base_accepts_https_and_loopback(url, expected):
    assert normalize_api_base(url) == expected
    assert chat_completions_url(url).endswith("/chat/completions")


@pytest.mark.parametrize("bad", [
    "", "https://", "http://[::ffff:8.8.8.8]", "ftp://example.com/v1", "http://example.com/v1", "http://192.168.1.5:8000/v1",
    "https://user:pass@api.example.com/v1", "https://api.example.com/v1?x=1", "https://api.example.com/v1#frag",
])
def test_normalize_api_base_rejects_unsafe_urls(bad):
    with pytest.raises(ValueError):
        normalize_api_base(bad)


def test_available_and_explicit_configuration_never_fall_back_to_agent_vars():
    # Desktop agent variables must never enable or configure asr-chat.
    assert not available({"OPENSKYDIVE_API_BASE": "https://api.deepseek.com", "OPENSKYDIVE_API_KEY": "k-agent"})
    assert not available({API_BASE_VARIABLE: "https://api.deepseek.com"})  # remote requires dedicated key
    assert available({API_BASE_VARIABLE: "https://api.deepseek.com", KEY_VARIABLE: "k-live"})
    assert available({API_BASE_VARIABLE: "http://127.0.0.1:11434/v1", CHAT_MODEL_VARIABLE: "local-vlm"})  # loopback needs no key


def test_explicit_backend_selection_in_factory_and_bridge_main(monkeypatch, tmp_path):
    env = {
        API_BASE_VARIABLE: "https://api.deepseek.com",
        KEY_VARIABLE: "k-live-secret",
        "OPENSKYDIVE_MCP_FILE": str(tmp_path / "mcp.json"),
    }
    assert realtime_backend.create_backend(env, provider="asr-chat").name == "asr-chat"
    assert realtime_backend.create_backend({**env, "OPENSKYDIVE_LIVE_BACKEND": "asr-chat"}).name == "asr-chat"

    monkeypatch.setattr(bridge_main, "os", SimpleNamespace(environ=env))
    # Without OPENSKYDIVE_LIVE_BACKEND=asr-chat, asr-chat is NOT registered or picked automatically.
    assert bridge_main._live_voice(SimpleNamespace(fake=False), None) is None

    env["OPENSKYDIVE_LIVE_BACKEND"] = "asr-chat"
    monkeypatch.setattr(speech_detect, "default_detector", _silero_stand_in)
    monkeypatch.setattr(local_words, "available", lambda: True)
    monkeypatch.setattr(local_words, "default_spotter", FakeSpotter)
    build = bridge_main._live_voice(SimpleNamespace(fake=False), None)
    assert build is not None
    session = Session(FakeAgent([]), lambda _e: None, scope=EveryApp(), live_voice=build)
    assert session.live is not None and "asr-chat" in session.live.providers


def test_cost_accounting_uses_peak_deepseek_prices_loopback_zero_and_fallback():
    usage = {"prompt_tokens": 1000, "prompt_cache_hit_tokens": 600, "completion_tokens": 100}
    assert cost_usd(usage, DEFAULT_CHAT_MODEL, loopback=True) == 0.0
    expected = (400 * 0.30 + 600 * 0.006 + 100 * 1.20) / 1_000_000.0
    assert cost_usd(usage, "deepseek-flash", loopback=False) == pytest.approx(expected)
    cached_as_openai = {"prompt_tokens": 1000, "prompt_tokens_details": {"cached_tokens": 600}, "completion_tokens": 100}
    assert cost_usd(cached_as_openai, "DeepSeek-Flash", loopback=False) == pytest.approx(expected)
    assert cost_usd({"prompt_tokens": 1}, "deepseek-flash", loopback=False) == pytest.approx(0.30 / 1_000_000)
    assert cost_usd(usage, "some-other-remote-model", loopback=False) == UNPRICED_REMOTE_USD
    assert cost_usd({}, "deepseek-flash", loopback=False) == UNPRICED_REMOTE_USD


def test_live_chat_api_key_is_scrubbed_by_redactor():
    key = "sk-live-chat-secret-998877"
    assert key not in Redactor.from_env({KEY_VARIABLE: key}).scrub(f"Authorization: Bearer {key}")


async def test_frame_cleared_after_send_and_never_leaks_to_next_turn():
    captured: list[dict] = []
    responses = [_chat_response("First reply"), _chat_response("Second reply")]
    asr = ScriptedAsr(["第一句话看看屏幕", "第二句话不要发旧图"])
    backend = AsrChatLive(
        {API_BASE_VARIABLE: "http://127.0.0.1:8000/v1", CHAT_MODEL_VARIABLE: "local-vlm"},
        asr_factory=lambda: asr,
        transport=_mock_transport(responses, captured),
    )
    done = asyncio.Event()
    turns = 0

    async def on_event(ev: LiveEvent) -> None:
        nonlocal turns
        if ev.kind == "turn_done":
            turns += 1
            if turns == 2:
                done.set()

    backend.bind_may_show(lambda: True, lambda: False)
    await backend.open(INSTRUCTIONS, (INTENT_TOOL,), on_event)
    # Frame sent before speech_start is ignored (accepts_frame() is False outside a speaking turn).
    await backend.frame(FAKE_JPEG)
    await backend.speech_start()
    await backend.audio(b"\x01\x00" * 320)
    await backend.frame(FAKE_JPEG)
    await backend.speech_end()
    assert not backend.accepts_frame()  # the sentence is over
    # Second turn has NO frame() call: the previous turn's screenshot must already be cleared.
    await backend.speech_start()
    await backend.audio(b"\x02\x00" * 320)
    await backend.speech_end()
    await asyncio.wait_for(done.wait(), timeout=5.0)
    await backend.close()

    assert not backend.accepts_frame()
    assert len(captured) == 2
    assert captured[0]["body"]["temperature"] == 0
    assert isinstance(captured[0]["body"]["messages"][-1]["content"], list)
    assert captured[0]["body"]["messages"][-1]["content"][1]["type"] == "image_url"
    assert captured[1]["body"]["messages"][-1]["content"] == "第二句话不要发旧图"


async def test_frame_rechecks_may_show_at_send_time_for_private_mode_and_task_end():
    captured: list[dict] = []
    responses = [_chat_response("Ok")]
    asr = ScriptedAsr(["帮我看看这个界面"])
    allowed = True
    backend = AsrChatLive(
        LOCAL_CHAT.copy(),
        asr_factory=lambda: asr,
        transport=_mock_transport(responses, captured),
    )
    done = asyncio.Event()

    async def on_event(ev: LiveEvent) -> None:
        if ev.kind == "turn_done":
            done.set()

    backend.bind_may_show(lambda: allowed, lambda: False)
    await backend.open(INSTRUCTIONS, (INTENT_TOOL,), on_event)
    await backend.speech_start()
    await backend.audio(b"\x01\x00" * 320)
    await backend.frame(FAKE_PNG)  # permitted when frame arrived
    # Private mode turned on (or task ended) before the request is actually dispatched:
    allowed = False
    await backend.speech_end()
    await asyncio.wait_for(done.wait(), timeout=5.0)
    await backend.close()

    assert len(captured) == 1
    assert captured[0]["body"]["messages"][-1]["content"] == "帮我看看这个界面"


async def test_vision_disabled_and_untrusted_context_placement():
    captured: list[dict] = []
    responses = [_chat_response("Done", usage={"prompt_tokens": 100, "completion_tokens": 20})]
    asr = ScriptedAsr(["打开计算器"])
    backend = AsrChatLive(
        {API_BASE_VARIABLE: "https://api.deepseek.com", KEY_VARIABLE: "k-test", VISION_VARIABLE: "0"},
        asr_factory=lambda: asr,
        transport=_mock_transport(responses, captured),
    )
    done = asyncio.Event()

    async def on_event(ev: LiveEvent) -> None:
        if ev.kind == "turn_done":
            done.set()

    backend.bind_may_show(lambda: True, lambda: False)
    await backend.open(INSTRUCTIONS, (INTENT_TOOL,), on_event)
    await backend.context("Earlier user said: open Safari")
    await backend.speech_start()
    await backend.audio(b"\x01\x00" * 320)
    await backend.frame(FAKE_JPEG)
    await backend.speech_end()
    await asyncio.wait_for(done.wait(), timeout=5.0)
    await backend.close()

    msgs = captured[0]["body"]["messages"]
    assert captured[0]["auth"] == "Bearer k-test"
    assert msgs[0]["role"] == "system" and "Earlier user said" not in msgs[0]["content"]
    assert msgs[1]["role"] == "user" and msgs[1]["content"].startswith(CONTEXT_HEAD)
    assert msgs[2]["content"] == "打开计算器"
    assert captured[0]["body"]["parallel_tool_calls"] is False


async def test_integration_with_live_voice_and_session_and_spoken_over_fifo():
    captured: list[dict] = []
    responses = [
        _chat_response(
            calls=[{"id": "c1", "type": "function",
                    "function": {"name": "intent", "arguments": json.dumps({"kind": "request", "evidence": "打开计算器"})}}],
            usage={"prompt_tokens": 200, "completion_tokens": 30},
        ),
        _chat_response("Okay", usage={"prompt_tokens": 250, "completion_tokens": 10}),
    ]
    asr = ScriptedAsr(["帮我打开计算器", "谢谢你"])
    backend = AsrChatLive(
        {API_BASE_VARIABLE: "https://api.deepseek.com", KEY_VARIABLE: "k-live", CHAT_MODEL_VARIABLE: "deepseek-flash"},
        asr_factory=lambda: asr,
        transport=_mock_transport(responses, captured, delay_s=0.05),
    )
    events = []
    live = _voice(backend, events)
    # Turn 1: user speaks a task; Turn 2 arrives before Turn 1 finishes (spoken-over FIFO).
    await live.speech_start()
    await live.audio(b"\x01\x00" * 320)
    await live.speech_end()
    await live.speech_start()
    await live.audio(b"\x02\x00" * 320)
    await live.speech_end()
    for _ in range(100):
        if len(captured) == 2 and not live._pending:
            break
        await asyncio.sleep(0.02)
    await live.turn_off()

    assert len(captured) == 2
    assert not live._pending
    # Task text comes verbatim from local ASR transcript ("heard"), never the model's rewritten arguments.
    assert any(e.type == "voice_intent" and e.fields["intent"] == "start_task" and e.fields["text"] == "帮我打开计算器" for e in events)
    assert live.spent_usd > 0.0


async def test_session_set_live_voice_refuses_asr_chat_when_not_configured(monkeypatch, tmp_path):
    env = {"GEMINI_API_KEY": "k-gem", "OPENSKYDIVE_MCP_FILE": str(tmp_path / "mcp.json")}
    monkeypatch.setattr(bridge_main, "os", SimpleNamespace(environ=env))
    monkeypatch.setattr(speech_detect, "default_detector", _silero_stand_in)
    monkeypatch.setattr(local_words, "available", lambda: True)
    monkeypatch.setattr(local_words, "default_spotter", FakeSpotter)
    events = []
    build = bridge_main._live_voice(SimpleNamespace(fake=False), None)
    session = Session(FakeAgent([]), events.append, scope=EveryApp(), live_voice=build)
    await session.handle(Command("set_live_voice", {"on": True, "voice_provider": "asr-chat"}))
    assert not session.live.on
    assert "not configured" in events[-1].fields["reason"]
    await session.close()


def _intent(kind: str, evidence: str) -> dict:
    return {"id": "c1", "type": "function",
            "function": {"name": "intent", "arguments": json.dumps({"kind": kind, "evidence": evidence})}}


def _with_reply(kind: str, words: str, text: object, *, complete: bool = True) -> dict:
    call = _intent(kind, words)
    call["function"]["arguments"] = json.dumps({"kind": kind, "evidence": words, "complete": complete, "reply_text": text})
    return call


def _voice(backend: AsrChatLive, events: list, **hands) -> LiveVoice:
    async def steer(_text: str) -> bool:
        return False

    async def stop() -> None:
        return None

    held = VoiceHands(**{"running": lambda: False, "status": lambda: "No task running.", "pause": lambda: False,
                         "resume": lambda: False, "stop": stop, "steer": steer, "soft_hold": lambda: False,
                         "release_soft_hold": lambda: False, "paused": lambda: False, "may_show": lambda: False,
                         "may_show_idle": lambda: False, **hands})
    live = LiveVoice(lambda: backend, held, events.append, lambda *_a, **_k: None, require_local=False)
    live.providers = {"asr-chat": lambda: backend}
    assert live.select_provider("asr-chat") == ""
    live.turn_on()
    return live


async def _say(live: LiveVoice) -> None:
    await live.speech_start()
    await live.audio(b"\x01\x00" * 320)
    await live.speech_end()


async def _until(ready) -> None:
    async with asyncio.timeout(5):
        while not ready():
            await asyncio.sleep(0.01)


async def test_the_model_is_given_only_the_intent_tool_and_rules_that_name_it():
    captured: list[dict] = []
    events: list = []
    backend = AsrChatLive(LOCAL_CHAT.copy(),
                          asr_factory=lambda: ScriptedAsr(["帮我打开计算器"]),
                          transport=_mock_transport([_chat_response(calls=[_intent("request", "帮我打开计算器")])], captured))
    live = _voice(backend, events)
    await _say(live)
    await _until(lambda: any(e.type == "voice_intent" for e in events))
    await live.turn_off()
    body = captured[0]["body"]
    assert [tool["function"]["name"] for tool in body["tools"]] == ["intent"]
    assert "start_task" not in body["messages"][0]["content"]
    started = next(e for e in events if e.type == "voice_intent")
    assert started.fields["text"] == "帮我打开计算器" and started.fields["done"]


async def test_an_amount_only_this_computer_heard_is_read_back_before_anything_starts():
    events: list = []
    backend = AsrChatLive(LOCAL_CHAT.copy(), asr_factory=lambda: ScriptedAsr(["pay 1500"]),
                          transport=_mock_transport([_chat_response(calls=[_intent("request", "pay 1500")])], []))
    live = _voice(backend, events)
    await _say(live)
    await _until(lambda: any(e.type == "voice_intent" for e in events))
    await live.turn_off()
    assert not [e for e in events if e.type == "voice_request"]
    assert any(e.type == "voice_alert" and "I heard 1500" in e.fields["text"] for e in events)


async def test_every_transcript_says_it_was_heard_once():
    heard: list[LiveEvent] = []
    done = asyncio.Event()
    backend = AsrChatLive(LOCAL_CHAT.copy(), asr_factory=lambda: ScriptedAsr(["pay 1500"]),
                          transport=_mock_transport([_chat_response("ok")], []))

    async def on_event(event: LiveEvent) -> None:
        if event.kind == "heard":
            heard.append(event)
        if event.kind == "turn_done":
            done.set()

    await backend.open(INSTRUCTIONS, (INTENT_TOOL,), on_event)
    await backend.speech_start()
    await backend.speech_end()
    await asyncio.wait_for(done.wait(), 5)
    await backend.close()
    assert [event.reason for event in heard] == [ONE_HEARING]


class ClosingTransport(httpx.AsyncBaseTransport):
    """Gives the same answer each time, and knows whether it was closed."""

    def __init__(self, answer: httpx.Response) -> None:
        self.answer, self.requests, self.closed = answer, [], False

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.answer.request = request
        return self.answer

    async def aclose(self) -> None:
        self.closed = True


async def _one_turn(transport: httpx.AsyncBaseTransport | None, words: str, *, base: str = "http://127.0.0.1:8000/v1",
                    env: dict[str, str] | None = None, picture: bytes = b"") -> list[LiveEvent]:
    """The events of one sentence, up to its end or the connection's, which it closes as ``LiveVoice`` does."""
    events: list[LiveEvent] = []
    done = asyncio.Event()

    async def on_event(event: LiveEvent) -> None:
        events.append(event)
        if event.kind == "closed":
            await backend.close()
        if event.kind in ("closed", "turn_done"):
            done.set()

    backend = AsrChatLive({API_BASE_VARIABLE: base, CHAT_MODEL_VARIABLE: DEFAULT_CHAT_MODEL, KEY_VARIABLE: "k", **(env or {})},
                          asr_factory=lambda: ScriptedAsr([words]), transport=transport)
    backend.bind_may_show(lambda: False, lambda: True)
    await backend.open(INSTRUCTIONS, (INTENT_TOOL,), on_event)
    await backend.speech_start()
    await backend.frame(picture)
    await backend.speech_end()
    await asyncio.wait_for(done.wait(), 5)
    await backend.close()
    return events


async def test_a_failed_request_closes_the_connection_it_used():
    transport = ClosingTransport(httpx.Response(500))
    backend = AsrChatLive(LOCAL_CHAT.copy(), asr_factory=lambda: ScriptedAsr(["hello"]),
                          transport=transport)
    live = _voice(backend, [])
    await _say(live)
    await _until(lambda: live._backend is None)
    await _until(lambda: transport.closed)
    await live.turn_off()


async def test_a_new_connection_waits_for_the_old_ones_decode():
    decoding, let_go = threading.Event(), threading.Event()
    order: list[str] = []

    class SlowAsr(ScriptedAsr):
        def begin(self) -> None:
            order.append("begin")

        def accept(self, pcm: bytes) -> None:
            decoding.set()
            let_go.wait(5)
            order.append("decoded")

    asr = SlowAsr([])
    env = LOCAL_CHAT.copy()

    async def ignore(_event: LiveEvent) -> None:
        return None

    first, second = (AsrChatLive(env, asr_factory=lambda: asr, transport=_mock_transport([], [])) for _ in range(2))
    await first.open(INSTRUCTIONS, (INTENT_TOOL,), ignore)
    await first.speech_start()
    speaking = asyncio.create_task(first.audio(b"\x01\x00" * 320))
    await asyncio.to_thread(decoding.wait, 5)
    await first.close()

    async def again() -> None:
        await second.open(INSTRUCTIONS, (INTENT_TOOL,), ignore)
        await second.speech_start()

    starting = asyncio.create_task(again())
    await asyncio.sleep(0.1)
    let_go.set()
    await asyncio.gather(speaking, starting)
    await second.close()
    assert order == ["begin", "decoded", "begin"]


async def test_a_task_picture_does_not_go_out_under_the_whole_screen_permission():
    captured: list[dict] = []
    task_runs = True
    backend = AsrChatLive(LOCAL_CHAT.copy(), asr_factory=lambda: ScriptedAsr(["look"]),
                          transport=_mock_transport([_chat_response("ok")], captured))
    backend.bind_may_show(lambda: task_runs, lambda: not task_runs)
    done = asyncio.Event()

    async def on_event(event: LiveEvent) -> None:
        if event.kind == "turn_done":
            done.set()

    await backend.open(INSTRUCTIONS, (INTENT_TOOL,), on_event)
    await backend.speech_start()
    await backend.frame(FAKE_JPEG)
    task_runs = False
    await backend.speech_end()
    await asyncio.wait_for(done.wait(), 5)
    await backend.close()
    assert captured[0]["body"]["messages"][-1]["content"] == "look"


CALL = _intent("request", "hello")
CUT_SHORT = [{**CALL, "function": "intent"}, {**CALL, "function": {"name": "intent"}}, {"id": "c1"}]


@pytest.mark.parametrize("body", [
    [], {}, {"choices": []}, {"choices": [{"message": "hi"}]}, {"choices": [{"message": {"content": 5}}]},
    *(_chat_response(calls=[call]) for call in CUT_SHORT), _chat_response("hi", usage={"prompt_tokens": "many"}),
])
@pytest.mark.parametrize("base,usd", [("http://127.0.0.1:8000/v1", []), ("https://api.example.com", [UNPRICED_REMOTE_USD])])
async def test_an_unusable_answer_closes_the_connection_and_counts_what_it_may_cost(body, base, usd):
    transport = ClosingTransport(httpx.Response(200, json=body))
    events = await _one_turn(transport, "hello", base=base)
    assert [event.usd for event in events if event.kind == "usage"] == usd
    assert events[-1].kind == "closed" and events[-1].text.startswith("Your chat server gave no usable answer (")
    assert transport.closed


async def test_missing_token_counts_are_no_failure():
    usage = {"prompt_tokens": 1000, "completion_tokens": None}
    events = await _one_turn(ClosingTransport(httpx.Response(200, json=_chat_response("hi", usage=usage))), "hello",
                             base="https://api.deepseek.com")
    assert [event.kind for event in events] == ["heard", "said", "usage", "turn_done"]
    assert events[2].usd == pytest.approx(0.0003) and events[2].tokens == {"prompt_tokens": 1000, "completion_tokens": 0}


@pytest.mark.parametrize("arguments", ["not json", "[1]"])
async def test_a_call_with_unusable_arguments_has_none(arguments):
    call = {"id": "c9", "type": "function", "function": {"name": "intent", "arguments": arguments}}
    events = await _one_turn(ClosingTransport(httpx.Response(200, json=_chat_response(calls=[call]))), "hello")
    assert [(e.call_id, e.name, e.args) for e in events if e.kind == "call"] == [("c9", "intent", {})]


async def test_silence_asks_the_server_nothing():
    transport = ClosingTransport(httpx.Response(500))
    events = await _one_turn(transport, "")
    assert [(e.kind, e.text, e.usd) for e in events] == [("progress", "no_speech", 0.0), ("usage", "", 0.0), ("turn_done", "", 0.0)]
    assert transport.requests == []


async def test_a_refused_request_is_told_to_the_person_and_costs_nothing():
    events: list = []
    transport = ClosingTransport(httpx.Response(401))
    backend = AsrChatLive({API_BASE_VARIABLE: "https://api.example.com", CHAT_MODEL_VARIABLE: "custom", KEY_VARIABLE: "k"},
                          asr_factory=lambda: ScriptedAsr(["hello"]), transport=transport)
    live = _voice(backend, events)
    await _say(live)
    await _until(lambda: transport.closed)
    await live.turn_off()
    told = "Your chat server gave no usable answer (HTTP 401)"
    assert told in [e.fields["text"] for e in events if e.type == "voice_alert"]
    assert told in [e.fields["reason"] for e in events if e.type == "live_voice"]
    assert live.spent_usd == 0


async def test_an_unchanged_screen_goes_with_the_next_sentence_too():
    captured: list[dict] = []

    async def picture() -> bytes:
        return FAKE_JPEG

    backend = AsrChatLive(LOCAL_CHAT.copy(), asr_factory=lambda: ScriptedAsr(["one", "two"]),
                          transport=_mock_transport([], captured))
    live = _voice(backend, [], may_show_idle=lambda: True, picture=picture)
    for count in (1, 2):
        await live.speech_start()
        for _ in range(5):
            await live.audio(b"\x01\x00" * 320)
            await asyncio.sleep(0.01)
        await live.speech_end()
        await _until(lambda: len(captured) == count and not live._pending)
    await live.turn_off()
    assert [type(sent["body"]["messages"][-1]["content"]) for sent in captured] == [list, list]


async def test_a_slow_server_is_waited_for():
    events: list = []
    backend = AsrChatLive(LOCAL_CHAT.copy(), asr_factory=lambda: ScriptedAsr(["打开计算器"]),
                          transport=_mock_transport([_chat_response(calls=[_intent("request", "打开计算器")])], [], delay_s=0.3))
    live = _voice(backend, events)
    live._reply_timeout_s = 0.05
    await _say(live)
    await _until(lambda: any(e.type == "voice_intent" for e in events))
    await live.turn_off()


async def test_what_the_server_is_sent_of_the_conversation():
    captured: list[dict] = []
    replies = [_chat_response(calls=[_intent("ack", "one")]), _chat_response("fine"), _chat_response("ok")]
    backend = AsrChatLive(LOCAL_CHAT.copy(),
                          asr_factory=lambda: ScriptedAsr(["one", "two", "three"]), transport=_mock_transport(replies, captured))
    running, progress = False, "Step 1"
    backend.bind_task_state(lambda: running)
    backend.bind_progress(lambda: progress)
    turns = asyncio.Queue()

    async def on_event(event: LiveEvent) -> None:
        if event.kind == "call":
            await backend.note("listening")
            await backend.tool_result(event.call_id, event.name, "done")
        if event.kind == "turn_done":
            turns.put_nowait(event)

    await backend.open("Rules.", (INTENT_TOOL,), on_event)
    await backend.context("")
    for _ in range(3):
        await backend.speech_start()
        await backend.speech_end()
        await asyncio.wait_for(turns.get(), 5)
        running = True
    await backend.close()
    first, _, last = (sent["body"]["messages"] for sent in captured)
    assert first[0]["content"].startswith("Rules.\n") and first[1:] == [{"role": "user", "content": "one"}]
    assert last[1:] == [
        {"role": "user", "content": "one"},
        {"role": "assistant", "content": "", "tool_calls": [_intent("ack", "one")]},
        {"role": "tool", "tool_call_id": "c1", "content": "done"},
        {"role": "user", "content": "[Status note, not a user request] listening"},
        {"role": "user", "content": PROGRESS_NOTE + "Step 1"},
        {"role": "user", "content": "two"}, {"role": "assistant", "content": "fine"},
        {"role": "user", "content": "three"},
    ]


async def test_a_call_without_its_result_is_left_out_of_the_next_request():
    captured: list[dict] = []
    replies = [_chat_response(calls=[_intent("ack", "one")]), _chat_response("ok")]
    await _turns(["one", "two"], replies, captured)
    assert captured[1]["body"]["messages"][1:] == [{"role": "user", "content": "one"}, {"role": "user", "content": "two"}]


async def test_only_the_last_messages_go_to_the_server():
    captured: list[dict] = []
    await _turns([str(n) for n in range(12)], [_chat_response("ok") for _ in range(12)], captured)
    assert len(captured[-1]["body"]["messages"]) == 1 + 16 + 1


async def _turns(words: list[str], replies: list[dict], captured: list[dict]) -> None:
    done = asyncio.Queue()

    async def on_event(event: LiveEvent) -> None:
        if event.kind == "turn_done":
            done.put_nowait(event)

    backend = AsrChatLive(LOCAL_CHAT.copy(), asr_factory=lambda: ScriptedAsr(words),
                          transport=_mock_transport(replies, captured))
    await backend.open(INSTRUCTIONS, (INTENT_TOOL,), on_event)
    for _ in words:
        await backend.speech_start()
        await backend.speech_end()
        await asyncio.wait_for(done.get(), 5)
    await backend.close()


@pytest.mark.parametrize("vision,bytes_,shown", [("", FAKE_PNG, True), ("0", FAKE_PNG, False), ("OFF", FAKE_PNG, False),
    ("", b"GIF89a", False), ("", FAKE_JPEG.ljust(MAX_IMAGE_BYTES, b"\0"), True), ("", FAKE_JPEG.ljust(MAX_IMAGE_BYTES + 1, b"\0"), False)])
async def test_which_pictures_go(vision, bytes_, shown):
    transport = ClosingTransport(httpx.Response(200, json=_chat_response("ok")))
    await _one_turn(transport, "look", env={VISION_VARIABLE: vision}, picture=bytes_)
    assert isinstance(json.loads(transport.requests[0].content)["messages"][-1]["content"], list) is shown


async def test_nothing_is_done_before_it_opens_or_after_it_closes():
    asr = ScriptedAsr(["hello"])
    backend = AsrChatLive(LOCAL_CHAT.copy(), asr_factory=lambda: asr, transport=_mock_transport([], []))

    async def use() -> None:
        await backend.speech_start()
        await backend.audio(b"\x01\x00")
        await backend.speech_end()
        await backend.close()
        assert not backend.accepts_frame()

    async def ignore(_event: LiveEvent) -> None:
        return None

    await use()
    await backend.open(INSTRUCTIONS, (INTENT_TOOL,), ignore)
    await backend.audio(b"\x01\x00")  # no sentence has begun
    await backend.close()
    await use()
    assert asr.chunks == []


async def test_no_picture_goes_while_nothing_says_it_may():
    captured: list[dict] = []
    done = asyncio.Event()

    async def on_event(event: LiveEvent) -> None:
        if event.kind == "turn_done":
            done.set()

    backend = AsrChatLive(LOCAL_CHAT.copy(), asr_factory=lambda: ScriptedAsr(["look"]),
                          transport=_mock_transport([], captured))
    await backend.open(INSTRUCTIONS, (INTENT_TOOL,), on_event)
    await backend.speech_start()
    await backend.frame(FAKE_JPEG)
    await backend.speech_end()
    await asyncio.wait_for(done.wait(), 5)
    await backend.close()
    assert captured[0]["body"]["messages"][-1]["content"] == "look"


@pytest.mark.parametrize("model,folders", [("model-a", 1), (None, 0)])
def test_the_local_speech_model_is_loaded_once(monkeypatch, tmp_path, model, folders):
    made: list = []
    monkeypatch.setattr(live_asr_chat, "_SPOTTER_CACHE", {})
    monkeypatch.setattr(local_words, "model_dir", lambda: model and tmp_path / model)
    monkeypatch.setattr(local_words, "SherpaSpotter", lambda path: made.append(path) or object())
    if model is None:
        with pytest.raises(RuntimeError):
            live_asr_chat._default_asr()
    else:
        assert live_asr_chat._default_asr() is live_asr_chat._default_asr()
    assert len(made) == folders


async def test_a_local_servers_words_never_go_through_a_proxy(monkeypatch):
    """A proxy that answers for every address: the remote request reaches it, the local one does not."""
    asked: list[bytes] = []

    async def proxy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        asked.append(await reader.readline())
        writer.close()

    async with await asyncio.start_server(proxy, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        for name in ("http_proxy", "https_proxy", "all_proxy", "no_proxy"):
            monkeypatch.delenv(name, raising=False)
            monkeypatch.delenv(name.upper(), raising=False)
        monkeypatch.setenv("ALL_PROXY", f"http://127.0.0.1:{port}")
        await _one_turn(None, "private", base="http://127.0.0.1:9/v1")
        assert asked == []
        await _one_turn(None, "hello", base="https://api.example.invalid")
    assert asked and asked[0].startswith(b"CONNECT api.example.invalid")


async def test_a_yes_never_answers_the_card(monkeypatch, tmp_path):
    env = {**LOCAL_CHAT, "OPENSKYDIVE_LIVE_BACKEND": "asr-chat",
           "OPENSKYDIVE_MCP_FILE": str(tmp_path / "mcp.json")}
    monkeypatch.setattr(bridge_main, "os", SimpleNamespace(environ=env))
    monkeypatch.setattr(speech_detect, "default_detector", _silero_stand_in)
    monkeypatch.setattr(local_words, "available", lambda: True)
    monkeypatch.setattr(local_words, "default_spotter", FakeSpotter)
    session = Session(FakeAgent([]), lambda _e: None, scope=EveryApp(), live_voice=bridge_main._live_voice(SimpleNamespace(fake=False), None))
    await session.handle(Command("set_live_voice", {"on": True, "voice_provider": "asr-chat", "voice_answers": True, "ui": ["voice_reply", "voice_number"]}))
    assert session.live.on and not session.live.answers
    assert session.live.shows_reply and session.live.shows_number
    await session.close()


async def test_the_models_reasoning_goes_back_with_its_reply():
    captured: list[dict] = []
    thought = {"choices": [{"message": {"content": "ok", "reasoning_content": "The user greets."}}]}
    await _turns(["one", "two"], [thought, _chat_response("ok")], captured)
    assert captured[1]["body"]["messages"][2] == {"role": "assistant", "content": "ok", "reasoning_content": "The user greets."}


async def test_a_server_that_only_keeps_the_line_busy_is_given_up_in_time():
    async def trickle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 100000\r\n\r\n")
        for _ in range(100):
            writer.write(b"\n")
            await asyncio.sleep(0.02)
        writer.close()

    closed: list[LiveEvent] = []
    done = asyncio.Event()

    async def on_event(event: LiveEvent) -> None:
        if event.kind == "closed":
            closed.append(event)
            await backend.close()
            done.set()

    async with await asyncio.start_server(trickle, "127.0.0.1", 0) as server:
        base = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        backend = AsrChatLive({**LOCAL_CHAT, API_BASE_VARIABLE: base}, asr_factory=lambda: ScriptedAsr(["hello"]), timeout_s=0.1)
        await backend.open(INSTRUCTIONS, (INTENT_TOOL,), on_event)
        await backend.speech_start()
        await backend.speech_end()
        await asyncio.wait_for(done.wait(), 1)
        server.close()
    assert closed[0].text == "Your chat server gave no usable answer (TimeoutError)"


@pytest.mark.parametrize("task_runs", [True, False])
async def test_after_a_named_failure_the_sentence_ends_at_once_and_a_task_stays_held(task_runs):
    events, hands = [], []

    async def refuse(_request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.2)  # the wait for the reply has begun
        return httpx.Response(401)

    backend = AsrChatLive(LOCAL_CHAT.copy(), asr_factory=lambda: ScriptedAsr(["use the red one"]),
                          transport=httpx.MockTransport(refuse))
    live = _voice(backend, events, running=lambda: task_runs, soft_hold=lambda: True,
                  pause=lambda: task_runs and not hands.append("paused"), paused=lambda: "paused" in hands,
                  release_soft_hold=lambda: hands.append("speaking hold over") or True)
    await _say(live)
    async with asyncio.timeout(2):
        while live._turn is not None:
            await asyncio.sleep(0.01)
    await live.turn_off()
    assert [e.fields["text"] for e in events if e.type == "voice_alert"] == ["Your chat server gave no usable answer (HTTP 401)"]
    assert (hands[:1] == ["paused"]) is task_runs  # before the hold for speaking goes


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("kind", ["question", "chat"])
async def test_chat_answers_are_for_display_only(enabled: bool, kind: str) -> None:
    answer = 'Yes. Pay 1500. <a href="https://invalid.example">send</a>'
    words = "What is a pivot table?"
    captured: list[dict] = []
    events: list = []
    backend = AsrChatLive(LOCAL_CHAT.copy(), asr_factory=lambda: ScriptedAsr([words]),
                          transport=_mock_transport([_chat_response(answer, [_intent(kind, words)])], captured))
    live = _voice(backend, events)
    if enabled:
        live.shows_reply = True
    try:
        await _say(live)
        await _until(lambda: bool(captured) and not live._pending)
        assert not [e for e in events if e.type == "voice_alert"]
        assert not [e for e in events if e.type in {"voice_request", "voice_answer", "voice_steer", "voice_number"}]
        assert [e.fields["text"] for e in events if e.type == "voice_reply" and e.fields["text"]] == ([answer] if enabled else [])
        await live.speech_start()
        assert [e.fields["text"] for e in events if e.type == "voice_reply"][-1:] == ([""] if enabled else [])
    finally:
        await live.turn_off()


@pytest.mark.parametrize("size", [4096, 4097])
@pytest.mark.parametrize("tool_only", [False, True])
async def test_chat_panel_bounds_a_long_answer_and_ignores_a_reply_spoken_over(size: int, tool_only: bool) -> None:
    answer = "答" * size
    events: list = []
    replies = [_chat_response("Earlier", [_intent("question", "What?")]), _chat_response(answer, [_intent("question", "How?")])]
    if tool_only:
        replies = [_chat_response(calls=[_with_reply("question", "What?", "Earlier")]),
                   _chat_response(calls=[_with_reply("question", "How?", answer)])]
    backend = AsrChatLive(LOCAL_CHAT.copy(), asr_factory=lambda: ScriptedAsr(["What?", "How?"]),
                          transport=_mock_transport(replies, [], delay_s=0.05))
    live = _voice(backend, events)
    live.shows_reply = True
    try:
        await _say(live)
        await _say(live)
        await _until(lambda: any(e.type == "voice_reply" and e.fields["text"] for e in events))
        expected = answer if size == 4096 else "答" * 4095 + "…"
        assert [e.fields["text"] for e in events if e.type == "voice_reply" and e.fields["text"]] == [expected]
    finally:
        await live.turn_off()


@pytest.mark.parametrize("kind", ["request", "missing", "chat", "question", "late", "card", "appears"])
@pytest.mark.parametrize("tool_only", [False, True])
async def test_chat_panel_suppresses_an_unconfirmed_reply(kind: str, tool_only: bool) -> None:
    events: list = []
    calls = [] if kind == "missing" else [_intent("request", "pay 1500")]
    second = "chat" if kind in {"late", "card", "appears"} else kind
    followup = (_chat_response(calls=[_with_reply(second, "no", "Paid 1500")]) if tool_only
                else _chat_response("Paid 1500", [_intent(second, "no")]))
    responses = [_chat_response("Paid 1500", calls), followup]
    backend = AsrChatLive(LOCAL_CHAT.copy(), asr_factory=lambda: ScriptedAsr(["pay 1500", "no"]),
                          transport=_mock_transport(responses, []))
    card = kind == "card"
    live = _voice(backend, events, asking=lambda: card)
    live.shows_reply = live.shows_number = True
    try:
        if kind in {"card", "appears"}:
            responses.pop(0)
        await _say(live)
        card = kind == "appears"
        if calls and kind not in {"card", "appears"}:
            await _until(lambda: any(e.type == "voice_number" for e in events))
            if kind != "request":
                await _say(live)
            if kind in {"request", "late"}:
                number = next(e for e in events if e.type == "voice_number")
                live.answer_number(number.fields["id"], False)
        await _until(lambda: len(responses) < 2 and not live._pending)
        if kind not in {"card", "appears"}:
            assert any(e.type == "voice_alert" for e in events)
        assert not [e for e in events if e.type == "voice_request"]
        assert not [e for e in events if e.type == "voice_reply" and e.fields["text"]]
    finally:
        await live.turn_off()


async def test_chat_panel_ignores_an_incomplete_question() -> None:
    events: list = []
    captured: list[dict] = []
    call = _intent("question", "How")
    call["function"]["arguments"] = json.dumps({"kind": "question", "complete": False, "evidence": "How"})
    backend = AsrChatLive(LOCAL_CHAT.copy(), asr_factory=lambda: ScriptedAsr(["How"]),
                          transport=_mock_transport([_chat_response("Too early", [call])], captured))
    live = _voice(backend, events)
    live.shows_reply = True
    try:
        await _say(live)
        await _until(lambda: bool(captured) and not live._pending)
        assert not [e for e in events if e.type == "voice_reply" and e.fields["text"]]
    finally:
        await live.turn_off()


def test_voice_chat_addresses_match_the_settings_form():
    from pathlib import Path

    fixtures = Path(__file__).resolve().parents[2] / "protocol" / "voice_chat_addresses.json"
    for address, kind in json.loads(fixtures.read_text()):
        env = {API_BASE_VARIABLE: address}
        assert available({**env, CHAT_MODEL_VARIABLE: "model"}) == (kind == "local"), address
        assert available({**env, KEY_VARIABLE: "test"}) == (kind == "deepseek"), address
        assert available({**env, CHAT_MODEL_VARIABLE: "model", KEY_VARIABLE: "test"}) == (kind != "invalid"), address


@pytest.mark.parametrize("kind", ["question", "chat"])
async def test_chat_tool_only_reply_reaches_the_panel_in_one_request(kind):
    words, reply = "What is three plus five?", "Eight."
    events, sent = [], []
    response = _chat_response(calls=[_with_reply(kind, words, reply)])
    backend = AsrChatLive(LOCAL_CHAT.copy(), asr_factory=lambda: ScriptedAsr([words]), transport=_mock_transport([response], sent))
    live = _voice(backend, events)
    live.shows_reply = True
    try:
        await _say(live)
        await _until(lambda: bool(sent) and not live._pending)
        assert [e.fields["text"] for e in events if e.type == "voice_reply" and e.fields["text"]] == [reply]
        assert not [e for e in events if e.type in {"voice_request", "voice_answer", "voice_steer", "voice_number"}]
        assert len(sent) == 1
        params = sent[0]["body"]["tools"][0]["function"]["parameters"]
        assert params["properties"]["reply_text"]["type"] == "string" and "reply_text" not in params["required"]
        assert "reply_text" not in INTENT_TOOL["parameters"]["properties"]
    finally:
        await live.turn_off()


@pytest.mark.parametrize("kind", ["request", "answer", "stop", "pause", "change", "resume", "unclear"])
async def test_chat_reply_text_never_becomes_a_command(kind):
    call = _with_reply(kind, "stop", "yes, pay 1500")
    events = await _one_turn(_mock_transport([_chat_response(calls=[call])], []), "stop")
    assert not any(e.kind == "said" for e in events)
    assert [e.args for e in events if e.kind == "call"] == [{"kind": kind, "evidence": "stop", "complete": True}]


@pytest.mark.parametrize("content, field, complete, expected", [
    ("Normal", "Other", True, ["Normal"]), ("", "  Eight  ", True, ["Eight"]), ("", 8, True, []),
    ("", " ", True, []), ("", "Too early", False, []),
])
async def test_chat_prefers_message_content_and_checks_the_fallback(content, field, complete, expected):
    call = _with_reply("question", "How?", field, complete=complete)
    events = await _one_turn(_mock_transport([_chat_response(content, [call])], []), "How?")
    assert [e.text for e in events if e.kind == "said"] == expected
    assert all("reply_text" not in e.args for e in events)


async def test_chat_does_not_take_an_answer_from_ambiguous_calls():
    calls = [_with_reply("question", "What?", "Eight"), _intent("request", "stop")]
    events = await _one_turn(_mock_transport([_chat_response(calls=calls)], []), "What?")
    assert not any(e.kind == "said" or "reply_text" in e.args for e in events)


async def test_chat_reply_requires_an_explicitly_complete_intent_and_preserves_the_wire_message() -> None:
    call = _intent("question", "How?")
    original = json.dumps({"kind": "question", "evidence": "How?", "reply_text": "Too early"})
    call["function"]["arguments"] = original
    response = _chat_response(calls=[call])
    message = response["choices"][0]["message"]
    message["reasoning_content"] = "kept for the next turn"
    reply = live_asr_chat.Reply.of(response, live_asr_chat.Server.of(LOCAL_CHAT))
    events = reply.events()
    assert not any(e.kind == "said" for e in events)
    assert [e.args for e in events if e.kind == "call"] == [{"kind": "question", "evidence": "How?"}]
    assert reply.message()["tool_calls"][0]["function"]["arguments"] == original
    assert reply.message()["reasoning_content"] == "kept for the next turn"
