"""Tests for AsrChatLive: local streaming X-ASR + OpenAI-compatible Chat Completions backend."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from openskydive_bridge import __main__ as bridge_main, local_words, realtime_backend, speech_detect
from openskydive_bridge.fake_agent import FakeAgent
from openskydive_bridge.live_asr_chat import (
    API_BASE_VARIABLE, CHAT_MODEL_VARIABLE, CONTEXT_HEAD, DEFAULT_CHAT_MODEL, KEY_VARIABLE,
    UNPRICED_REMOTE_USD, VISION_VARIABLE, AsrChatLive, available, chat_completions_url, cost_usd, normalize_api_base,
)
from openskydive_bridge.live_port import INSTRUCTIONS, TOOLS, LiveEvent
from openskydive_bridge.live_voice import LiveVoice, VoiceHands
from openskydive_bridge.protocol import Command
from openskydive_bridge.redact import Redactor
from openskydive_bridge.scope import EveryApp
from openskydive_bridge.session import Session

from .test_live_voice import _silero_stand_in
from .test_local_words import FakeSpotter

FAKE_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"\x00" * 32
FAKE_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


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
])
def test_normalize_api_base_accepts_https_and_loopback(url, expected):
    assert normalize_api_base(url) == expected
    assert chat_completions_url(url).endswith("/chat/completions")


@pytest.mark.parametrize("bad", [
    "", "ftp://example.com/v1", "http://example.com/v1", "http://192.168.1.5:8000/v1",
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
    assert available({API_BASE_VARIABLE: "http://127.0.0.1:11434/v1"})  # loopback needs no key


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
    assert bridge_main._live_voice(SimpleNamespace(fake=False)) is None

    env["OPENSKYDIVE_LIVE_BACKEND"] = "asr-chat"
    monkeypatch.setattr(speech_detect, "default_detector", _silero_stand_in)
    monkeypatch.setattr(local_words, "available", lambda: True)
    monkeypatch.setattr(local_words, "default_spotter", FakeSpotter)
    build = bridge_main._live_voice(SimpleNamespace(fake=False))
    assert build is not None
    session = Session(FakeAgent([]), lambda _e: None, scope=EveryApp(), live_voice=build)
    assert session.live is not None and "asr-chat" in session.live.providers


def test_cost_accounting_uses_peak_deepseek_prices_loopback_zero_and_fallback():
    usage = {"prompt_tokens": 1000, "prompt_cache_hit_tokens": 600, "completion_tokens": 100}
    assert cost_usd(usage, DEFAULT_CHAT_MODEL, loopback=True) == 0.0
    expected = (400 * 0.30 + 600 * 0.006 + 100 * 1.20) / 1_000_000.0
    assert cost_usd(usage, "deepseek-flash", loopback=False) == pytest.approx(expected)
    assert cost_usd(usage, "some-other-remote-model", loopback=False) == UNPRICED_REMOTE_USD
    assert cost_usd(None, "deepseek-flash", loopback=False) == UNPRICED_REMOTE_USD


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
        may_show=lambda: True,
    )
    done = asyncio.Event()
    turns = 0

    async def on_event(ev: LiveEvent) -> None:
        nonlocal turns
        if ev.kind == "turn_done":
            turns += 1
            if turns == 2:
                done.set()

    await backend.open(INSTRUCTIONS, TOOLS, on_event)
    # Frame sent before speech_start is ignored (accepts_frame() is False outside a speaking turn).
    await backend.frame(FAKE_JPEG)
    await backend.speech_start()
    await backend.audio(b"\x01\x00" * 320)
    await backend.frame(FAKE_JPEG)
    await backend.speech_end()
    # Second turn has NO frame() call: the previous turn's screenshot must already be cleared.
    await backend.speech_start()
    await backend.audio(b"\x02\x00" * 320)
    await backend.speech_end()
    await asyncio.wait_for(done.wait(), timeout=5.0)
    await backend.close()

    assert len(captured) == 2
    assert isinstance(captured[0]["body"]["messages"][-1]["content"], list)
    assert captured[0]["body"]["messages"][-1]["content"][1]["type"] == "image_url"
    assert captured[1]["body"]["messages"][-1]["content"] == "第二句话不要发旧图"


async def test_frame_rechecks_may_show_at_send_time_for_private_mode_and_task_end():
    captured: list[dict] = []
    responses = [_chat_response("Ok")]
    asr = ScriptedAsr(["帮我看看这个界面"])
    allowed = True
    backend = AsrChatLive(
        {API_BASE_VARIABLE: "http://127.0.0.1:8000/v1"},
        asr_factory=lambda: asr,
        transport=_mock_transport(responses, captured),
        may_show=lambda: allowed,
    )
    done = asyncio.Event()

    async def on_event(ev: LiveEvent) -> None:
        if ev.kind == "turn_done":
            done.set()

    await backend.open(INSTRUCTIONS, TOOLS, on_event)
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
        may_show=lambda: True,
    )
    done = asyncio.Event()

    async def on_event(ev: LiveEvent) -> None:
        if ev.kind == "turn_done":
            done.set()

    await backend.open(INSTRUCTIONS, TOOLS, on_event)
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
                    "function": {"name": "start_task", "arguments": json.dumps({"text": "model rewritten text"})}}],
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
    hands = VoiceHands(
        running=lambda: False,
        status=lambda: "No task running.",
        pause=lambda: False,
        resume=lambda: False,
        stop=lambda: asyncio.sleep(0),
        steer=lambda _t: asyncio.sleep(0, result=False),
        soft_hold=lambda: False,
        release_soft_hold=lambda: False,
        paused=lambda: False,
        may_show=lambda: False,
        may_show_idle=lambda: False,
    )
    live = LiveVoice(lambda: backend, hands, events.append, lambda *_a, **_k: None, require_local=False)
    live.providers = {"asr-chat": lambda: backend}
    assert live.select_provider("asr-chat") == ""
    live.turn_on()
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
    build = bridge_main._live_voice(SimpleNamespace(fake=False))
    session = Session(FakeAgent([]), events.append, scope=EveryApp(), live_voice=build)
    await session.handle(Command("set_live_voice", {"on": True, "voice_provider": "asr-chat"}))
    assert not session.live.on
    assert "not configured" in events[-1].fields["reason"]
    await session.close()
