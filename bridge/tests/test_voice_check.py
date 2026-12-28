"""Test connection in Settings: a real connection to a server on this computer, and what the person reads after it."""

import asyncio
import json

import pytest
import websockets
from websockets.datastructures import Headers
from websockets.http11 import Response

from openskydive_bridge import live_openai_realtime, live_qwen, realtime_backend, voice_check

SECRET = "account 1234 of someone@example.com"
ENV = {"DASHSCOPE_API_KEY": "sk-test", "OPENAI_API_KEY": "sk-test", "DASHSCOPE_REGION": "cn-beijing", "DASHSCOPE_WORKSPACE_ID": "llm-abc1"}


@pytest.fixture(autouse=True)
def no_proxy_here(monkeypatch):
    """Neither what is said nor the way to the local server depends on the proxy of the computer the tests run on."""
    monkeypatch.setattr(voice_check, "getproxies", dict)
    monkeypatch.setenv("no_proxy", "127.0.0.1")


async def checked(provider, monkeypatch, answer=None, status=None, close=None, body=SECRET):
    """What the check says of a server that answers the setup with ``answer``, the handshake with ``status`` or closes."""
    heard = []

    async def serve(socket):
        async for raw in socket:
            heard.append(json.loads(raw))
            if close is not None:
                await socket.close(*close)
            elif answer is not None:
                await socket.send(json.dumps(answer))

    refuse = None if status is None else lambda *_: Response(status, "No", Headers(), body.encode())
    async with websockets.serve(serve, "127.0.0.1", 0, process_request=refuse) as server:
        url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        monkeypatch.setattr(live_qwen, "address", lambda env: url)
        build = realtime_backend.create_backend
        monkeypatch.setattr(voice_check, "create_backend", lambda env, provider: (
            live_openai_realtime.OpenAIRealtime(env, url) if provider == "openai" else build(env, provider=provider)))
        return await voice_check.problem(provider, ENV), heard


@pytest.mark.parametrize("provider", ["qwen", "openai", "qwen-omni"])
async def test_a_session_that_opens_is_no_problem_and_gets_no_sound(monkeypatch, provider):
    problem, heard = await checked(provider, monkeypatch, {"type": "session.updated"})
    assert problem is None
    assert [message["type"] for message in heard] == ["session.update"]


@pytest.mark.parametrize(("provider", "answer", "said"), [
    ("qwen-omni", {"type": "error", "error": {"code": "InvalidApiKey", "message": SECRET}}, "DashScope refused the key."),
    ("qwen", {"code": "Arrearage", "message": SECRET}, "Your Alibaba Cloud account has an unpaid balance."),
    ("qwen", {"type": "error", "error": {"code": "Arrearage", "message": SECRET}}, "has an unpaid balance"),
    ("qwen", {"type": "error", "error": {"code": "InvalidApiKey", "message": SECRET}}, "DashScope refused the key."),
    ("openai", {"type": "error", "error": {"type": "invalid_request_error", "code": "invalid_api_key", "message": SECRET}}, "OpenAI refused the key."),
    ("openai", {"type": "error", "error": {"type": "insufficient_quota", "code": "insufficient_quota"}}, "Your OpenAI account has no credit left"),
    ("qwen", {"type": "error", "error": {"code": "insufficient_quota"}}, "DashScope is limiting your requests."),
    ("qwen", {"type": "error", "error": {"code": "Throttling.RateQuota"}}, "DashScope is limiting your requests."),
    ("qwen", {"type": "error", "error": {"code": "ModelNotFound", "message": SECRET}}, "DashScope refused the connection (ModelNotFound)."),
    ("openai", {"type": "error", "error": {"type": "server_error", "message": SECRET}}, "OpenAI refused the connection (server_error)."),
    ("qwen", {"type": "error", "error": {"code": SECRET}}, "DashScope refused the connection."),
])
async def test_the_servers_reason_is_told_in_our_words_alone(monkeypatch, provider, answer, said):
    problem, _ = await checked(provider, monkeypatch, answer)
    assert said in problem
    assert "someone" not in problem


@pytest.mark.parametrize(("status", "said"), [(401, "refused the key"), (403, "refused the key"), (402, "no credit left"), (429, "limiting your requests"), (500, "refused the connection (500)")])
async def test_a_refused_handshake_is_told_by_its_status(monkeypatch, status, said):
    problem, _ = await checked("openai", monkeypatch, status=status)
    assert said in problem
    assert "someone" not in problem


@pytest.mark.parametrize(("status", "body", "said"), [
    (403, {"code": "Arrearage", "message": SECRET}, "Your Alibaba Cloud account has an unpaid balance."),
    (403, {"error": {"code": "Arrearage", "message": SECRET}}, "Your Alibaba Cloud account has an unpaid balance."),
    (403, {"code": "Workspace.AccessDenied", "message": SECRET}, "DashScope refused access. Check the workspace ID"),
    (403, {"message": SECRET}, "DashScope refused access. Check the workspace ID"),
    (401, {"code": "Unheard.Of", "message": SECRET}, "DashScope refused the key."),
    (401, SECRET, "DashScope refused the key."),
])
async def test_the_code_in_a_refused_handshake_counts_before_its_status(monkeypatch, status, body, said):
    problem, _ = await checked("qwen", monkeypatch, status=status, body=json.dumps(body))
    assert problem.startswith(said)
    assert "someone" not in problem


async def test_a_refused_workspace_is_named_after_the_handshake_too(monkeypatch):
    problem, _ = await checked("qwen", monkeypatch, {"code": "Workspace.AccessDenied", "message": SECRET})
    assert problem.startswith("DashScope refused access. Check the workspace ID")


async def test_a_server_that_never_answers_ends_the_check(monkeypatch):
    monkeypatch.setattr(voice_check, "LIMIT_S", 0.2)
    problem, _ = await checked("qwen", monkeypatch)
    assert problem == "DashScope did not answer in time. Check the network and try again."


async def test_an_address_that_leads_nowhere_names_what_to_check(monkeypatch):
    monkeypatch.setattr(live_qwen, "address", lambda env: "ws://127.0.0.1:1")
    assert await voice_check.problem("qwen", ENV) == "Could not reach DashScope. Check the network, the region and the workspace ID."


@pytest.mark.parametrize(("reason", "said"), [
    ("API key not valid. Please pass a valid API key.", "Gemini refused the key."),
    ("You exceeded your current quota", "Gemini is limiting your requests."),
])
def test_geminis_closing_words_are_read_and_not_repeated(reason, said):
    closed = websockets.exceptions.ConnectionClosedError(websockets.frames.Close(1007, reason), None)
    error = ConnectionError("ConnectionClosedError")
    error.__context__ = closed
    assert voice_check.why("gemini", error).startswith(said)


def test_the_command_prints_one_line_and_never_the_key(monkeypatch, capsys):
    async def refused(provider, env):
        return f"{provider}: no"

    monkeypatch.setattr(voice_check, "problem", refused)
    assert voice_check.main(["qwen"]) == 0
    assert json.loads(capsys.readouterr().out) == {"problem": "qwen: no"}


async def test_the_check_of_gemini_goes_to_the_address_that_is_set(monkeypatch):
    reached = []

    async def serve(socket):
        reached.append((socket.request.headers["x-goog-api-key"], list(json.loads(await socket.recv()))))
        await socket.send(json.dumps({"setupComplete": {}}))
        await socket.wait_closed()

    dial = websockets.connect

    def here(address, **how):
        assert address.startswith("ws://127.0.0.1:"), "nothing else may get the key"
        return dial(address, **how)

    async with websockets.serve(serve, "127.0.0.1", 0) as server:
        monkeypatch.setattr(websockets, "connect", here)
        url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/live"
        assert await voice_check.problem("gemini", {"GEMINI_API_KEY": "k", "OPENSKYDIVE_GEMINI_URL": url}) is None
    assert reached == [("k", ["setup"])]


@pytest.mark.parametrize("url", ["ws://example.com/live", "https://example.com/live", "wss://example.com/live?key=secret",
                                 "wss://example.com/live?", "wss://example.com/live#",
                                 "wss://someone:secret@example.com/live"])
async def test_an_address_that_is_not_allowed_gets_no_key_and_its_variable_is_named(monkeypatch, url):
    monkeypatch.setattr(websockets, "connect", lambda *a, **k: pytest.fail("a connection was opened"))
    said = await voice_check.problem("gemini", {"GEMINI_API_KEY": "k", "OPENSKYDIVE_GEMINI_URL": url})
    assert said.startswith("OPENSKYDIVE_GEMINI_URL must be a wss:// address") and "network" not in said
    assert "example.com" not in said and "secret" not in said


@pytest.mark.parametrize(("status", "body", "expected"), [
    (200, {"choices": [{"message": {"content": "Hello"}}]}, None),
    (200, {"error": SECRET}, "no usable answer"),
    (401, {"error": SECRET}, "HTTP 401"),
    (307, {}, "HTTP 307"),
])
async def test_chat_check_sends_only_a_fixed_greeting_and_never_repeats_the_server_text(monkeypatch, status, body, expected):
    import httpx
    from openskydive_bridge.live_asr_chat import API_BASE_VARIABLE, CHAT_MODEL_VARIABLE, Server

    sent = []

    def answer(request):
        sent.append((str(request.url), json.loads(request.content)))
        return httpx.Response(status, json=body, headers={"Location": "https://other.example/"})

    client = Server.client
    monkeypatch.setattr(Server, "client", lambda server, transport, timeout_s: client(server, httpx.MockTransport(answer), timeout_s))
    result = await voice_check.problem("asr-chat", {API_BASE_VARIABLE: "http://localhost:8080/v1", CHAT_MODEL_VARIABLE: "local"})
    assert sent == [("http://localhost:8080/v1/chat/completions", {
        "model": "local", "messages": [{"role": "user", "content": "Hi"}], "max_tokens": 1,
    })]
    assert SECRET not in str(result)
    if expected is None:
        assert result is None
    else:
        assert expected in str(result)
