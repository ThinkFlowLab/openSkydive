"""A provider that refuses to answer: the person reads why, and only what was used is counted. Simulated events; no network."""
import asyncio
import json
import logging

import pytest

from openskydive_bridge import live_gemini, one_session
from openskydive_bridge.live_gemini import GeminiLive
from openskydive_bridge.live_openai_realtime import OpenAIRealtime, Reply
from openskydive_bridge.live_openrouter import OpenRouterRealtime, Words
from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_qwen import QwenLive
from openskydive_bridge.live_voice import NOT_CAUGHT, UNREPORTED_REPLY_USD, Ledger
from openskydive_bridge.voice_refusal import failed_reply

from .test_live_voice import SLOW, App, Steerable

ACCOUNT, KEY = "org-SeCrEt123", "sk-test-0123456789abcdef"  # what a provider's message may name


class Wire:
    """The provider's end of the socket: it answers each ``response.create`` with a reply that ended as ``ends``."""

    def __init__(self, backend, ends):
        self.backend, self.ends, self.n = backend, ends, 0

    async def send(self, raw):
        if json.loads(raw)["type"] != "response.create":
            return
        self.n += 1
        reply = f"r{self.n}"
        for event in ({"type": "input_audio_buffer.committed", "item_id": f"i{self.n}"},
                      {"type": "response.created", "response": {"id": reply}},
                      {"type": "conversation.item.input_audio_transcription.completed", "item_id": f"i{self.n}",
                       "transcript": "打开计算器"},
                      {"type": "response.done", "response": {"id": reply, "output": [], **self.ends}}):
            asyncio.get_running_loop().call_soon(lambda e=event: asyncio.ensure_future(self.backend.receive(e)))

    async def close(self):
        pass


def failed(**error):
    return {"status": "failed", "status_details": {"type": "failed", "error": {
        "message": f"Refused for {ACCOUNT} with key {KEY}", **error}}}


async def no_words(key, pcm):
    return Words("打开计算器", 0.0)


MADE = {"openai": lambda: OpenAIRealtime({"OPENAI_API_KEY": KEY}),
        "openrouter": lambda: OpenRouterRealtime({"OPENROUTER_API_KEY": KEY}, write_down=no_words),
        "qwen": lambda: QwenLive({"DASHSCOPE_REGION": "cn-beijing"})}


async def talking_to(provider, ends, agent=None):
    """Cloud voice on, with the real backend of ``provider`` on a scripted socket."""
    backend = MADE[provider]()

    async def open_(instructions, tools, on_event):
        backend._instructions, backend._tools = instructions, tuple(tools)
        backend._configured = backend._state()
        backend.ws, backend.emit = Wire(backend, ends), on_event

    backend.open = open_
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
    app = await talking_to(provider, failed(**error))
    for _ in range(100):  # on main voice went off after 98, "it reached $5.00"
        await sentence(app)
    assert app.live.on and app.live.spent_usd == 0
    alerts = {e.fields["text"] for e in app.of("voice_alert")}
    assert len(alerts) == 1 and told in alerts.pop()
    assert told in app.of("live_voice")[-1].fields["reason"]
    everything = repr(app.events) + repr(app.marks) + caplog.text
    assert ACCOUNT not in everything and KEY not in everything and NOT_CAUGHT not in everything
    await app.session.close()


@pytest.mark.parametrize("provider, error, told", [NO_CREDIT[0], LIMITED[2]])
async def test_over_a_running_task_the_reason_is_told_and_the_task_stays_paused(provider, error, told):
    app = await talking_to(provider, failed(**error), Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW))
    await app.start()
    await sentence(app)
    assert app.session._arbiter.paused
    last = app.of("voice_alert")[-1].fields["text"]
    assert told in last and last.endswith("The task is paused.")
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
