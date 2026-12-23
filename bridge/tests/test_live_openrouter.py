"""Offline checks for GPT Realtime through OpenRouter: the words come from a request of their own, and a call waits for
them as with OpenAI. No test here reaches the network."""
import asyncio
import base64
import io
import json
import threading
import wave
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest

from openskydive_bridge import live_openrouter, realtime_backend
from openskydive_bridge.languages import language
from openskydive_bridge.live_openai_realtime import TRANSCRIBE_USD_PER_S
from openskydive_bridge.live_openrouter import OpenRouterRealtime, Words
from openskydive_bridge.live_port import INSTRUCTIONS, TOOLS
from openskydive_bridge.live_voice import UNREPORTED_REPLY_USD
from .test_live_openai_realtime import Sink, call, done, say

ENV = {"OPENROUTER_API_KEY": "k"}


def backend(write_down):
    g = OpenRouterRealtime(ENV, write_down=write_down)
    g._instructions, g._tools = INSTRUCTIONS, TOOLS
    g.ws = sink = Sink()
    g.emit = sink.emit
    return g, sink


def spent(sink):
    return sum(e.usd for e in sink.events if e.kind == "usage")


async def until(true):
    async with asyncio.timeout(2):
        while not true():
            await asyncio.sleep(0.001)


def test_the_provider_is_selectable():
    assert isinstance(realtime_backend.create_backend(ENV, provider="openrouter"), OpenRouterRealtime)


def test_the_session_goes_to_openai_through_openrouter():
    url = urlsplit(live_openrouter.URL)
    assert (url.scheme, url.netloc, url.path) == ("wss", "openrouter.ai", "/api/alpha/realtime")
    asked = parse_qs(url.query)
    assert asked["model"] == ["openai/gpt-realtime-2.1"]
    assert json.loads(asked["provider"][0]) == {"only": ["openai"]}


async def test_a_call_waits_for_the_words_of_its_own_sentence():
    heard, answer = [], asyncio.Event()

    async def write_down(key, pcm):
        heard.append((key, pcm))
        await answer.wait()
        return Words("打开计算器", 0.001)

    g, sink = backend(write_down)
    await say(g)
    await g.receive(call("start_task", {"text": "model words"}))
    await g.receive(done(usage={"input_tokens": 1}))
    assert sink.kinds() == []
    answer.set()
    await until(lambda: "turn_done" in sink.kinds())
    assert sink.kinds() == ["heard", "call", "turn_done"]
    assert heard == [("k", bytes(640))]  # the 16 kHz sentence, before it was upsampled
    assert spent(sink) == pytest.approx(0.001 + 4e-6)


async def test_each_sentence_is_written_down_alone():
    heard = []

    async def write_down(key, pcm):
        heard.append(pcm)
        return Words("wait", 0.0)

    g, _ = backend(write_down)
    for sample in (b"\1\0", b"\2\0"):
        await g.speech_start()
        await g.audio(sample * 320)
        await g.speech_end()
    await until(lambda: len(heard) == 2)
    assert heard == [b"\1\0" * 320, b"\2\0" * 320]


async def test_words_that_cannot_be_had_leave_the_call_unheard_and_voice_on():
    async def write_down(key, pcm):
        raise OSError("no route to host")

    g, sink = backend(write_down)
    await say(g)
    await g.receive(call("stop"))
    await g.receive(done())
    await until(lambda: "turn_done" in sink.kinds())
    assert sink.kinds() == ["call", "turn_done"]
    assert not any(e.text == "no_speech" for e in sink.events)


async def test_a_reply_with_no_reported_cost_is_counted_beside_its_words():
    async def write_down(key, pcm):
        return Words("hello", 0.001)

    g, sink = backend(write_down)
    await say(g)
    await until(lambda: "heard" in sink.kinds())
    await g.receive(done())
    assert spent(sink) == pytest.approx(0.001 + UNREPORTED_REPLY_USD)


async def test_a_setting_openrouter_leaves_out_does_not_end_voice():
    async def write_down(key, pcm):
        return Words("", 0.0)

    g, _ = backend(write_down)
    await g.receive({"type": "error", "error": {"code": "session_option_ignored"}})
    with pytest.raises(ConnectionError):
        await g.receive({"type": "error", "error": {"code": "unsupported_option"}})


async def test_closing_stops_waiting_for_words():
    stopped = asyncio.Event()

    async def write_down(key, pcm):
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    g, sink = backend(write_down)
    await say(g)
    await asyncio.sleep(0)
    await g.close()
    assert stopped.is_set() and sink.kinds() == []


async def test_the_session_asks_for_no_transcription_and_sends_the_key_only_as_a_header(monkeypatch):
    import websockets

    class Socket(Sink):
        transport = None

        async def recv(self):
            return json.dumps({"type": "session.updated"} if len(self.asked) > 1 else self.ignored())

        def ignored(self):
            self.asked.append(1)
            return {"type": "error", "error": {"code": "session_option_ignored"}}

        def __aiter__(self):
            return self

        async def __anext__(self):
            await asyncio.Event().wait()

    socket, opened = Socket(), {}
    socket.asked = [0]

    async def connect(url, **options):
        opened.update(url=url, **options)
        return socket

    monkeypatch.setattr(websockets, "connect", connect)
    g = OpenRouterRealtime(ENV)
    await g.open(INSTRUCTIONS, TOOLS, socket.emit)
    await g.close()
    assert opened["url"] == live_openrouter.URL
    assert opened["additional_headers"] == {"Authorization": "Bearer k"}
    assert socket.sent[0]["session"]["audio"]["input"]["transcription"] is None


async def test_no_key_is_no_connection():
    with pytest.raises(ConnectionError):
        await OpenRouterRealtime({}).open(INSTRUCTIONS, TOOLS, Sink().emit)


class Page:
    """A server on this computer that answers one request."""

    def __init__(self, status, body, headers=None):
        page = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                page.path, page.key = self.path, self.headers["Authorization"]
                page.asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self.send_response(status)
                for name, value in (headers or {}).items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def log_message(self, *_: object) -> None:
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/audio"

    def __enter__(self):
        return self

    def __exit__(self, *_: object) -> None:
        self.server.shutdown()
        self.server.server_close()


async def test_a_sentence_is_written_down_from_a_16_khz_wave_file():
    pcm = b"\1\0" * 1600
    with Page(200, {"text": "hi", "usage": {"cost": 0.002}}) as page:
        assert await live_openrouter.write_down("k", pcm, page.url) == Words("hi", 0.002)
    assert (page.key, page.asked["model"]) == ("Bearer k", "openai/gpt-4o-mini-transcribe")
    assert (page.asked["provider"], page.asked["input_audio"]["format"]) == ({"only": ["openai"]}, "wav")
    with wave.open(io.BytesIO(base64.b64decode(page.asked["input_audio"]["data"]))) as sound:
        assert (sound.getframerate(), sound.getnchannels(), sound.getsampwidth()) == (16000, 1, 2)
        assert sound.readframes(1600) == pcm


async def test_no_language_hint_goes_unless_one_is_picked():
    with Page(200, {"text": "hi"}) as page:
        await live_openrouter.write_down("k", bytes(640), page.url)
    assert "prompt" not in page.asked
    with Page(200, {"text": "继续"}) as page:
        await live_openrouter.write_down("k", bytes(640), page.url, prompt=language("zh-CN").prompt)
    assert page.asked["prompt"] == language("zh-CN").prompt


async def test_the_picked_language_describes_the_speaker_with_each_sentence():
    asked = []

    async def write_down(key, pcm, **hint):
        asked.append(hint)
        return Words("继续", 0.0)

    g, sink = backend(write_down)
    await say(g)
    await until(lambda: len(asked) == 1)
    g.language = language("zh-CN")
    await say(g)
    await until(lambda: len(asked) == 2)
    assert asked == [{}, {"prompt": language("zh-CN").prompt}]


async def test_a_cost_that_is_not_reported_is_estimated_from_the_length():
    with Page(200, {"text": "hi"}) as page:
        words = await live_openrouter.write_down("k", bytes(32000), page.url)
    assert words.usd == pytest.approx(TRANSCRIBE_USD_PER_S)


@pytest.mark.parametrize("status, body", [(402, {"error": "k"}), (200, {}), (200, {"text": None})])
async def test_an_answer_without_words_is_a_failure(status, body):
    with Page(status, body) as page, pytest.raises((OSError, ValueError)):
        await live_openrouter.write_down("k", bytes(640), page.url)


async def test_the_key_never_follows_a_redirect():
    with Page(200, {"text": "stolen"}) as other, Page(302, {}, {"Location": other.url}) as page:
        with pytest.raises(OSError):
            await live_openrouter.write_down("k", bytes(640), page.url)
        assert not hasattr(other, "key")


async def test_words_later_than_a_reply_without_a_call_are_still_heard():
    answer = asyncio.Event()

    async def write_down(key, pcm):
        await answer.wait()
        return Words("stop", 0.001)

    g, sink = backend(write_down)
    await say(g)
    await g.receive(done(usage={"input_tokens": 1}))
    assert sink.kinds() == []
    answer.set()
    await until(lambda: "turn_done" in sink.kinds())
    assert sink.kinds() == ["heard", "turn_done"]


async def test_the_next_sentence_waits_for_its_own_words_too():
    answers = [asyncio.Event(), asyncio.Event()]
    said = iter(zip(answers, ("first", "second")))

    async def write_down(key, pcm):
        answer, text = next(said)
        await answer.wait()
        return Words(text, 0.0)

    g, sink = backend(write_down)
    for n in ("1", "2"):
        await say(g, item="i" + n, response="r" + n)
        await g.receive(done("r" + n))
        await asyncio.sleep(0)
    answers[0].set()
    await until(lambda: "turn_done" in sink.kinds())
    assert sink.kinds() == ["heard", "turn_done"]
    answers[1].set()
    await until(lambda: sink.kinds().count("turn_done") == 2)
    assert [e.text for e in sink.events if e.kind == "heard"] == ["first", "second"]


async def test_words_after_the_wait_decide_nothing_but_are_billed(monkeypatch):
    monkeypatch.setattr(OpenRouterRealtime, "words_wait_s", 0.01)
    answer = asyncio.Event()

    async def write_down(key, pcm):
        await answer.wait()
        return Words("go on", 0.001)

    g, sink = backend(write_down)
    await say(g)
    await g.receive(done(usage={"input_tokens": 1}))
    await until(lambda: "turn_done" in sink.kinds())
    answer.set()
    await until(lambda: spent(sink) > 0.0005)
    assert sink.kinds() == ["turn_done"] and spent(sink) == pytest.approx(0.001 + 4e-6)
    assert [e.tokens for e in sink.events if e.kind == "usage"][-1] == {"transcription": True}


async def test_the_reply_that_asks_back_has_no_words_to_wait_for():
    async def write_down(key, pcm):
        return Words("that one", 0.0)

    g, sink = backend(write_down)
    await say(g)
    await until(lambda: "heard" in sink.kinds())
    await g.respond("c1", "steer", "which one?")
    await g.receive(done())
    await g.receive({"type": "response.created", "response": {"id": "r2"}})
    await g.receive(done("r2"))
    assert sink.kinds() == ["heard", "turn_done", "turn_done"]


async def test_the_wait_for_words_starts_only_when_that_sentence_s_reply_ends(monkeypatch):
    monkeypatch.setattr(OpenRouterRealtime, "words_wait_s", 0.02)
    never = asyncio.Event()
    texts = iter(("first", None))

    async def write_down(key, pcm):
        if (text := next(texts)) is None:
            await never.wait()
        return Words(text, 0.0)

    g, sink = backend(write_down)
    await say(g, item="i1", response="r1")
    await until(lambda: "heard" in sink.kinds())
    await say(g, item="i2", response="r2")
    await g.receive(done("r1"))
    await asyncio.sleep(0.08)
    assert sink.kinds() == ["heard", "turn_done"]
    await g.receive(done("r2"))
    await until(lambda: sink.kinds().count("turn_done") == 2)


@pytest.mark.parametrize("words_first", [True, False])
async def test_the_reply_s_end_waits_until_its_call_is_done_with(words_first):
    answer, taking, taken = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def write_down(key, pcm):
        await answer.wait()
        return Words("use the blue one", 0.0)

    g, sink = backend(write_down)

    async def slow(event):
        if event.kind == "call":
            taking.set()
            await taken.wait()
        await sink.emit(event)

    g.emit = slow
    await say(g)
    if words_first:
        answer.set()
        await until(lambda: "heard" in sink.kinds())
        reader = asyncio.create_task(g.receive(call("steer", {"text": "x"})))
    else:
        await g.receive(call("steer", {"text": "x"}))
        answer.set()
        reader = asyncio.create_task(asyncio.sleep(0))
    await taking.wait()
    ending = asyncio.create_task(g.receive(done()))
    await asyncio.sleep(0.02)
    assert "turn_done" not in sink.kinds()
    taken.set()
    await asyncio.gather(reader, ending)
    assert sink.kinds() == ["heard", "call", "turn_done"]


async def test_closing_from_inside_a_call_does_not_hang():
    async def write_down(key, pcm):
        return Words("stop", 0.0)

    g, sink = backend(write_down)

    async def closing(event):
        if event.kind == "call":
            await g.close()

    g.emit = closing
    await say(g)
    await g.receive(call("stop"))
    await until(lambda: g.ws is None)


async def test_a_failure_is_logged_by_its_kind_and_status_only(caplog):
    async def write_down(key, pcm):
        raise HTTPError("https://openrouter.ai/?key=sk-secret", 402, "sk-secret", None, None)

    g, sink = backend(write_down)
    with caplog.at_level("WARNING"):
        await say(g)
        await g.receive(done())
        await until(lambda: "turn_done" in sink.kinds())
    assert "HTTPError 402" in caplog.text and "secret" not in caplog.text


async def test_a_dropped_turn_setting_ends_voice():
    g, _ = backend(None)
    with pytest.raises(ConnectionError):
        await g.receive({"type": "error", "error": {"code": "session_option_ignored",
                                                    "param": "session.audio.input.turn_detection"}})


# GPT Realtime through OpenRouter decides as the other ears do (2026-12-22): the same tool and card rule, its words
# from the transcription endpoint, and its reply's own transcript for telling its echo (``voice_decide.echoes``).
def test_its_rules_on_a_card_are_the_other_ears():
    from openskydive_bridge.live_port import INTENT_TOOL
    g, _ = backend(None)
    g._tools = (INTENT_TOOL,)
    g.bind_task_state(lambda: True, lambda: False)
    g.bind_question(lambda: ("c1", ""))
    settings = g._settings(g._state())
    assert [t["name"] for t in settings["tools"]] == ["intent"]
    assert 'A yes ("好", "好的", "行", "OK", "可以"' in settings["instructions"]
    assert "evidence is the user's whole answer" in settings["instructions"]


async def test_its_reply_s_own_words_reach_voice_for_telling_its_echo():
    async def write_down(key, pcm):
        return Words("点那个", 0.0)

    g, sink = backend(write_down)
    await say(g)
    await g.receive({"type": "response.created", "response": {"id": "r1"}})
    await g.receive({"type": "response.output_audio_transcript.delta", "response_id": "r1", "delta": "你指的是哪一个？"})
    assert ("said", "你指的是哪一个？") in [(e.kind, getattr(e, "text", "")) for e in sink.events]
