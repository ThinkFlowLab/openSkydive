"""A provider that refuses to answer: the person reads why, and only what was used is counted. Simulated events; no network."""
import asyncio
import json
import logging

import pytest
import websockets
from websockets.datastructures import Headers
from websockets.http11 import Response

from openskydive_bridge import live_gemini, live_qwen, one_session, voice_refusal
from openskydive_bridge.live_gemini import GeminiLive
from openskydive_bridge.live_openai_realtime import OpenAIRealtime, Reply
from openskydive_bridge.live_openrouter import OpenRouterRealtime, Words
from openskydive_bridge.live_port import LiveEvent, SetupRefused
from openskydive_bridge.live_qwen import QwenLive
from openskydive_bridge.live_voice import NOT_CAUGHT, UNREPORTED_REPLY_USD, Ledger
from openskydive_bridge.voice_refusal import failed_reply

from .test_live_voice import SLOW, App, FakeBackend, Steerable, ear

ACCOUNT, KEY = "org-SeCrEt123", "sk-test-0123456789abcdef"  # what a provider's message may name


class Wire:
    """The provider's end of the socket: it answers each ``response.create`` with a reply that ended as ``ends``, after
    ``pieces`` of it."""

    def __init__(self, backend, ends, pieces=(), words="打开计算器"):
        self.backend, self.ends, self.pieces, self.words, self.n = backend, ends, pieces, words, 0

    async def send(self, raw):
        if json.loads(raw)["type"] != "response.create":
            return
        self.n += 1
        reply = f"r{self.n}"
        for event in ({"type": "input_audio_buffer.committed", "item_id": f"i{self.n}"},
                      {"type": "response.created", "response": {"id": reply}},
                      {"type": "conversation.item.input_audio_transcription.completed", "item_id": f"i{self.n}",
                       "transcript": self.words},
                      *({"response_id": reply, **piece} for piece in self.pieces),
                      {"type": "response.done", "response": {"id": reply, "output": [], **self.ends}}):
            asyncio.get_running_loop().call_soon(lambda e=event: asyncio.ensure_future(self.backend.receive(e)))

    async def close(self):
        pass


def failed(**error):
    return {"status": "failed", "status_details": {"type": "failed", "error": {
        "message": f"Refused for {ACCOUNT} with key {KEY}", **error}}}


MADE = {"openai": lambda: OpenAIRealtime({"OPENAI_API_KEY": KEY}),
        "openrouter": lambda: OpenRouterRealtime({"OPENROUTER_API_KEY": KEY}),
        "qwen": lambda: QwenLive({"DASHSCOPE_REGION": "cn-beijing"})}


async def talking_to(provider, ends, agent=None, **wire):
    """Cloud voice on, with the real backend of ``provider`` on a scripted socket."""
    backend = MADE[provider]()

    async def open_(instructions, tools, on_event):
        backend._instructions, backend._tools = instructions, tuple(tools)
        backend._configured = backend._state()
        backend.ws, backend.emit = Wire(backend, ends, **wire), on_event

    async def write_down(key, pcm):
        return Words(backend.ws.words, 0.0)

    backend.open, backend._write_down = open_, write_down  # OpenRouter's words come from a request of their own
    app = App(agent, backend=lambda: backend)
    app.live.providers = {provider: app.live._factory}
    await app.voice_on(voice_provider=provider)
    return app


async def until(true, most=3.0):
    async with asyncio.timeout(most):
        while not true():
            await asyncio.sleep(0.002)


async def sentence(app):
    n = sum(event == "live_turn_done" for event, _ in app.marks)
    await app.speak()
    await until(lambda: sum(event == "live_turn_done" for event, _ in app.marks) > n or not app.live.on)


NO_CREDIT = [("openai", {"type": "insufficient_quota", "code": "credit_balance_exhausted"}, "no credit left"),
             ("openai", {"code": "insufficient_quota"}, "no credit left"),
             ("openrouter", {"code": 402}, "openrouter.ai/settings/credits"),
             ("qwen", {"code": "Arrearage"}, "unpaid balance")]
LIMITED = [("openai", {"code": "rate_limit_exceeded"}, "OpenAI is limiting"), ("openrouter", {"code": 429}, "OpenRouter is limiting"),
           ("qwen", {"code": "Throttling.RateQuota"}, "Alibaba Cloud is limiting")]


@pytest.mark.parametrize("provider, error, told", [*NO_CREDIT, *LIMITED])
async def test_a_refused_reply_says_why_costs_nothing_and_leaves_voice_on(provider, error, told, caplog):
    caplog.set_level(logging.DEBUG)
    app = await talking_to(provider, failed(**error), words="open the calculator")
    for _ in range(100):  # on main voice went off after 98, "it reached $5.00"
        await sentence(app)
    assert app.live.on and app.live.spent_usd == 0
    alerts = {e.fields["text"] for e in app.of("voice_alert")}
    assert len(alerts) == 1 and told in alerts.pop()
    assert told in app.of("live_voice")[-1].fields["reason"]
    everything = repr(app.events) + repr(app.marks) + caplog.text
    assert ACCOUNT not in everything and KEY not in everything and NOT_CAUGHT not in everything
    await app.session.close()


@pytest.mark.parametrize("provider, error, told", [("openai", NO_CREDIT[0][1], "没有余额"), ("qwen", LIMITED[2][1], "限制了请求次数")])
async def test_over_a_running_task_the_reason_is_told_and_the_task_stays_paused(provider, error, told):
    app = await talking_to(provider, failed(**error), Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW))
    await app.start()
    await sentence(app)
    assert app.session._arbiter.paused
    last = app.of("voice_alert")[-1].fields["text"]
    assert told in last and last.endswith("任务已暂停。")
    assert app.of("voice_intent")[-1].fields["note"] == last
    assert [f["undelivered"] for event, f in app.marks if event == "live_kept_held"] == [True]
    await app.session.close()


@pytest.mark.parametrize("provider", MADE)
@pytest.mark.parametrize("ends", [failed(type="server_error", code="server_error"), {"status": "completed"}, {"status": "cancelled"},
                                  failed(code="rate_limit_exceeded") | {"output": [{"type": "message"}]}])
async def test_a_reply_that_may_have_cost_something_still_counts_as_the_most_it_may_be(provider, ends):
    app = await talking_to(provider, ends)
    await sentence(app)
    assert app.live.spent_usd == pytest.approx(UNREPORTED_REPLY_USD)
    await app.session.close()


@pytest.mark.parametrize("provider, error, told", [*NO_CREDIT, *LIMITED])
async def test_a_refusal_that_ends_the_connection_says_why(provider, error, told):
    backend, heard = MADE[provider](), []

    class Ending:
        async def __aiter__(self):
            yield json.dumps({"type": "error", "error": {"message": f"for {ACCOUNT}", **error}})

    async def emit(event):
        heard.append(event)

    backend.ws, backend.emit = Ending(), emit
    await backend._read()
    assert heard[-1].kind == "closed" and told in heard[-1].text and ACCOUNT not in repr(heard)


class Closed(Exception):
    """As websockets' ConnectionClosed: ``rcvd`` is how the server closed the connection."""

    def __init__(self, code, reason):
        super().__init__(reason)
        self.rcvd = type("Close", (), {"code": code, "reason": reason})()


class Closing:
    def __init__(self, error):
        self.error = error

    async def __aiter__(self):
        raise self.error
        yield

    async def close(self):
        pass


QUOTA = f"You exceeded your current quota, please check your plan and billing details. {ACCOUNT}"


@pytest.mark.parametrize("code, reason, told", [(1011, QUOTA, "reached its quota"), (1011, "Internal error encountered.", ""),
                                                (1008, "quota", ""), (None, "", "")])
async def test_gemini_closing_for_its_quota_says_so_on_both_kinds_of_session(code, reason, told):
    error = OSError("gone") if code is None else Closed(code, reason)
    heard = []

    async def emit(event):
        heard.append(event)

    alone = GeminiLive({"GEMINI_API_KEY": KEY})
    alone._ws, alone._on_event = Closing(error), emit
    await alone._read()
    session = one_session.OneSession({"GEMINI_API_KEY": KEY})
    ear = one_session.SessionVoice(session, {"GEMINI_API_KEY": KEY}, "")
    ear._on_event = emit
    session.ear, session.link = ear, one_session._Link(session, Closing(error), None)
    await session.link._read()
    assert [e.kind for e in heard] == ["closed", "closed"] and ACCOUNT not in repr(heard)
    assert all(told in e.text and bool(e.text) == bool(told) for e in heard)


async def test_a_hundred_coughs_on_gemini_cost_their_audio_alone(monkeypatch):
    monkeypatch.setattr(live_gemini, "UNHEARD_WAIT_S", 0.0)
    gemini = GeminiLive({"GEMINI_API_KEY": KEY})

    class Silent:
        async def send(self, raw):
            pass

        async def ping(self):
            return asyncio.sleep(0)

        async def close(self):
            pass

    async def open_(instructions, tools, on_event):
        gemini._instructions, gemini._tools = instructions, tuple(tools)
        gemini._configured = gemini._state()
        gemini._ws, gemini._on_event = Silent(), on_event

    gemini.open = open_
    app = App(backend=lambda: gemini)
    app.live.providers = {"gemini": app.live._factory}
    await app.voice_on(voice_provider="gemini")
    for _ in range(100):
        n = sum(event == "live_turn_done" for event, _ in app.marks)
        await app.speak(pcm=bytes(32000))  # one second
        await until(lambda: sum(event == "live_turn_done" for event, _ in app.marks) > n)
    assert app.live.on and app.live.spent_usd == pytest.approx(100 * 32 * 3e-6)
    await app.session.close()


def test_a_cough_after_a_dear_reply_does_not_let_the_next_one_pass_the_cap():
    ledger = Ledger(None)
    ledger.add(0.05)
    ledger.add(0.0001)
    assert ledger.dearest() == 0.05


async def test_a_sentence_is_counted_by_its_own_audio():
    gemini = GeminiLive({"GEMINI_API_KEY": KEY})
    for seconds in (2, 1):
        gemini.speaking = True
        await gemini.audio(bytes(32000 * seconds))
        await gemini.speech_end()
        assert gemini.pending.pop().sent_bytes == 32000 * seconds
        await gemini.speech_start()


@pytest.mark.parametrize("spent, ends", [((0.4, 0.0001), False), ((0.5,), True), ((0.5, 0.0001), True)])
async def test_voice_ends_when_a_reply_twice_as_dear_as_the_hour_s_dearest_would_reach_the_cap(spent, ends):
    app = App(cap=1.5)
    for usd in spent:  # a cough as the last entry changes nothing
        app.live._ledger.add(usd)
    await app.voice_on()
    assert await app.live._would_pass_cap() is ends and app.live.on is not ends
    await app.session.close()


async def test_closing_while_a_reply_is_still_owed_bills_the_refused_one_behind_it():
    backend, heard = MADE["openai"](), []

    async def emit(event):
        heard.append(event)

    backend.ws, backend.emit = Wire(backend, {}), emit
    backend.pending.extend([Reply(), Reply(done=failed(code="rate_limit_exceeded"), usd=0.001)])
    await backend.close()
    assert [e.usd for e in heard] == [0.001]


@pytest.mark.parametrize("response", [None, {}, failed(code="something_new"), {"status": "failed", "status_details": None}])
def test_a_reply_that_names_no_known_reason_is_no_refusal(response):
    assert failed_reply("openai", response) == ""


PIECES = {"sound": {"openai": "response.output_audio.delta", "openrouter": "response.output_audio.delta", "qwen": "response.audio.delta"},
          "text": {"openai": "response.output_text.delta", "openrouter": "response.output_text.delta", "qwen": "response.text.delta"}}


@pytest.mark.parametrize("provider", MADE)
@pytest.mark.parametrize("piece", PIECES)
async def test_a_refusal_after_part_of_the_reply_came_still_counts_and_says_why(provider, piece):
    code = {"code": "Throttling.RateQuota" if provider == "qwen" else "rate_limit_exceeded"}
    app = await talking_to(provider, failed(**code), pieces=[{"type": PIECES[piece][provider], "delta": "AAAA"}])
    await sentence(app)
    assert app.live.spent_usd == pytest.approx(UNREPORTED_REPLY_USD)
    assert "限制了请求次数" in app.of("voice_alert")[-1].fields["text"]
    await app.session.close()


async def test_a_connection_refused_again_and_again_with_nobody_speaking_says_so_once():
    app = App()
    await app.voice_on()
    why = "Your Gemini key reached its quota."
    for _ in range(19):
        await app.live._connect()
        await app.backend.says(LiveEvent("closed", reason="too_many_requests", text=why))
    assert [e.fields["text"] for e in app.of("voice_alert")] == [why]
    assert app.of("live_voice")[-1].fields["reason"] == why  # the panel keeps it
    await app.speak("open the calculator")  # the user speaks: they are told why nothing comes of it
    await app.backend.says(LiveEvent("closed", reason="too_many_requests", text=why))
    await until(lambda: app.live._turn is None)  # told why, the sentence waits for nothing more
    assert len(app.of("voice_alert")) == 2
    await app.speak("open the calculator")
    await app.backend.says(ear("ack", "open the calculator"), LiveEvent("turn_done"))  # a reply works again
    await app.backend.says(LiveEvent("closed", reason="too_many_requests", text=why))
    assert len(app.of("voice_alert")) == 3
    await app.session.close()


@pytest.mark.parametrize("provider", MADE)
async def test_a_refused_cough_is_shown_in_the_panel_and_not_on_the_bar(provider):
    code = {"code": "Throttling" if provider == "qwen" else "slow_down"}
    app = await talking_to(provider, failed(**code), words="")
    for _ in range(5):
        await sentence(app)
    assert not app.of("voice_alert") and "is limiting" in app.of("live_voice")[-1].fields["reason"]
    await app.session.close()


@pytest.mark.parametrize("details", ["failed", ["failed"], 7])
@pytest.mark.parametrize("provider", MADE)
async def test_details_in_another_form_end_the_reply_as_on_main(provider, details):
    app = await talking_to(provider, {"status": "failed", "status_details": details})
    await sentence(app)
    assert app.live.on and app.live._turn is None and app.live.spent_usd == pytest.approx(UNREPORTED_REPLY_USD)
    await app.session.close()


async def test_a_piece_of_a_reply_belongs_to_its_own_sentence_alone():
    backend = MADE["openai"]()
    first, second = Reply(response="r1"), Reply(response="r2")
    backend.pending.extend([Reply(), first, second])
    await backend.receive({"type": "response.output_item.added", "response_id": "r2"})
    assert [reply.made for reply in backend.pending] == [False, False, True]


def test_every_reason_has_its_chinese_sentence():
    for reason in voice_refusal._WHY.values():
        assert voice_refusal.in_chinese(reason) != reason
    assert voice_refusal.in_chinese("Your chat server gave no usable answer") == "Your chat server gave no usable answer"


@pytest.mark.parametrize("reason", ["dropped", "replaced"])  # live_port.DROPPED and REPLACED: the text is what the user said
async def test_a_reply_that_ended_for_another_reason_than_a_refusal_shows_none(reason):
    app = App()
    await app.voice_on()
    await app.speak()
    turn = app.live._turn
    await app.backend.says(LiveEvent("turn_done", reason=reason, text="open the calculator"))
    assert not turn.failed and turn.why == ""
    assert not any(event == "live_reply_refused" for event, _ in app.marks)
    assert all(e.fields["reason"] == "" for e in app.of("live_voice"))
    assert all(e.fields["text"] != "open the calculator" for e in app.of("voice_alert"))
    await app.session.close()


class AsksWhich(Wire):
    """Its first reply finds the sentence vague; the next one, which owes the question, is refused."""

    async def send(self, raw):
        call = {"type": "response.function_call_arguments.done", "call_id": "c1", "name": "intent",
                "arguments": json.dumps({"kind": "change", "evidence": self.words, "needs_which": True})}
        refused, self.ends, self.pieces = self.ends, *(({"status": "completed"}, [call]) if self.n == 0 else (self.ends, ()))
        await super().send(raw)
        self.ends = refused


@pytest.mark.parametrize("task", [False, True])
@pytest.mark.parametrize("provider", MADE)
async def test_a_refused_which_one_leaves_the_reason_on_the_bar(provider, task, monkeypatch):
    monkeypatch.setitem(globals(), "Wire", AsksWhich)
    code = {"code": "Throttling" if provider == "qwen" else "slow_down"}
    agent = Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW)
    app = await talking_to(provider, failed(**code), agent, words="把那个删掉")
    if task:
        await app.start()
    await sentence(app)
    assert app.backend.ws.n == 2 and app.live._vague is not None  # the next sentence can still say which
    assert [e.fields["text"] for e in app.of("voice_alert")] == [app.of("live_voice")[-1].fields["reason"]]
    assert "限制了请求次数" in app.of("voice_alert")[-1].fields["text"]
    await app.session.close()


SAID = f"Access denied, please make sure your account {ACCOUNT} is in good standing. {KEY}"


@pytest.mark.parametrize(("status", "answer", "kind", "told"), [
    (None, {"code": "Arrearage", "message": SAID}, "no_credit", "unpaid balance"),
    (403, {"code": "Arrearage", "message": SAID}, "no_credit", "unpaid balance"),
    (None, {"type": "error", "error": {"code": "InvalidApiKey", "message": SAID}}, "bad_key", "refused the key"),
    (None, {"code": "Workspace.AccessDenied", "message": SAID}, "no_access", "workspace ID"),
    (429, {"message": SAID}, "too_many_requests", "limiting your requests"),
])
async def test_a_connection_that_is_refused_is_told_and_logged_by_its_kind(status, answer, kind, told, monkeypatch, caplog):
    async def serve(socket):
        async for _ in socket:
            await socket.send(json.dumps(answer))

    refuse = None if status is None else lambda *_: Response(status, "No", Headers(), json.dumps(answer).encode())
    async with websockets.serve(serve, "127.0.0.1", 0, process_request=refuse) as server:
        url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        monkeypatch.setattr(live_qwen, "address", lambda env: url)
        app = App(backend=lambda: QwenLive({"DASHSCOPE_API_KEY": KEY, "DASHSCOPE_REGION": "cn-beijing"}))
        app.live.providers = {"qwen": app.live._factory}
        with caplog.at_level(logging.INFO, "openskydive_bridge"):
            await app.voice_on(voice_provider="qwen")
            await app.live._connect()
        assert told in app.of("live_voice")[-1].fields["reason"]
        await app.session.close()
    assert kind in [fields["error"] for event, fields in app.marks if event == "live_connect_failed"]
    assert f"could not connect: {kind}" in caplog.text
    seen = caplog.text + repr(app.events) + repr(app.marks)
    assert KEY not in seen and ACCOUNT not in seen


async def test_a_refusal_with_no_type_in_a_conversation_ends_the_connection_for_its_reason():
    with pytest.raises(voice_refusal.Refused, match="^no_credit$"):
        await MADE["qwen"]().receive({"code": "Arrearage", "message": SAID})


async def test_a_refused_key_is_not_tried_again_without_the_language():
    class BadKey(FakeBackend):
        language = None

        async def open(self, instructions, tools, on_event):
            closed = websockets.exceptions.ConnectionClosedError(
                websockets.frames.Close(1007, "API key not valid. Please pass a valid API key."), None)
            raise SetupRefused("ConnectionClosedError") from closed

    app = App(backend=BadKey)
    app.live.providers = {"gemini": app.live._factory}
    await app.voice_on(voice_provider="gemini", language="ja")
    await app.live._connect()
    assert app.live.language is not None and len(app.backends) == 1
    assert "refused the key" in app.of("live_voice")[-1].fields["reason"]
    await app.session.close()
