import asyncio
import contextlib
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from openskydive_bridge import doctor, real_agent
from openskydive_bridge.model_config import from_env
from openskydive_bridge.openjiuwen_shapes import AgentFailed
from openskydive_bridge.real_agent import RealAgent


PROXIES = ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "no_proxy", "ALL_PROXY", "all_proxy")


@pytest.fixture(autouse=True)
def without_proxies(monkeypatch):
    for name in PROXIES:
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)


@pytest.fixture(autouse=True)
def servers():
    yield
    while SERVERS:
        SERVERS.pop().close()


def settings_env(provider, model, **more):
    listed = json.loads((Path(doctor.__file__).parent / "providers.json").read_text(encoding="utf-8"))
    key = next(item["keyVariable"] for item in listed if item["id"] == provider)
    return {"OPENSKYDIVE_PROVIDER": provider, "OPENSKYDIVE_MODEL": model, key: "sk-secret", **more}


def client_of(env):
    pytest.importorskip("computer_use_agent")
    return RealAgent(env)._model(from_env(env))._client


@pytest.mark.parametrize("provider, model", [
    ("openrouter", "qwen/qwen4-35b-a3b"), ("openrouter", "deepseek/deepseek-v4-pro"),
    ("openrouter", "moonshotai/kimi-k3"), ("openrouter", "meta/muse-ember-1.1"), ("deepseek", "deepseek-v4-pro"),
    ("openai", "gpt-5.5"), ("google", "gemini-3-pro")])
@pytest.mark.parametrize("effort", [None, "none", "minimal", "high"])
def test_a_gateway_is_sent_what_the_provider_would_be(provider, model, effort):
    env = settings_env(provider, model, **({"OPENSKYDIVE_REASONING": effort} if effort else {}))
    asked = dict(messages=[{"role": "system", "content": "Be brief."}, {"role": "user", "content": "Hello"}],
                 tools=None, temperature=None, top_p=None, model=None, stop=None, max_tokens=None, stream=True)
    plain, through = (client_of(e)._build_request_params(**asked)
                      for e in (env, {**env, "OPENSKYDIVE_GATEWAY_URL": "https://gateway.example/v1"}))
    assert through == plain


SERVERS = []


class Server(HTTPServer):
    def __init__(self, status, headers=None):
        self.seen, self.status, self.headers = [], status, headers or {}
        super().__init__(("127.0.0.1", 0), Answer)
        self.serving = threading.Thread(target=self.serve_forever, args=(0.01,), daemon=True)
        self.serving.start()
        SERVERS.append(self)

    def close(self):
        self.shutdown()
        self.serving.join()
        self.server_close()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server_address[1]}"


class Answer(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.server.seen.append((self.path, dict(self.headers)))
        self.send_response(self.server.status)
        for name, value in self.server.headers.items():
            self.send_header(name, value)
        body = json.dumps({"choices": [{"message": {"content": "OK"}}]}).encode()
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST

    def log_message(self, *_):
        pass


def test_a_gateway_on_this_computer_is_reached_past_a_proxy(monkeypatch):
    proxy, gateway = Server(200), Server(200)
    for name in ("http_proxy", "HTTPS_PROXY"):
        monkeypatch.setenv(name, proxy.url)
    monkeypatch.setenv("NO_PROXY", "kept.example")
    env = settings_env("openai", "m", OPENSKYDIVE_GATEWAY_URL=gateway.url + "/v1")
    assert doctor._ping(from_env(env), env, doctor.send_request).ok
    assert len(gateway.seen) == 1 and proxy.seen == []
    before = dict(os.environ)
    for provider in ("openai", "anthropic", "google", "openrouter"):
        env = settings_env(provider, "m", OPENSKYDIVE_GATEWAY_URL=gateway.url + "/v1")
        asyncio.run(sent(client_of(env)))
    assert len(gateway.seen) == 5 and proxy.seen == []
    assert dict(os.environ) == before


async def sent(client):
    names = ("_build_async_anthropic_client", "_build_async_openai_client")
    http = getattr(client, next(name for name in names if hasattr(client, name)))()._client
    await http.post(str(http.base_url) or client.model_client_config.api_base, json={})
    await http.aclose()


def test_without_a_gateway_here_the_clients_keep_their_proxies(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:3128")
    for more in ({}, {"OPENSKYDIVE_GATEWAY_URL": "https://gateway.example/v1"}):
        made = client_of(settings_env("openai", "m", **more))._build_async_openai_client()
        assert made._client._mounts


def ask(env, stream=False):
    pytest.importorskip("computer_use_agent")
    model = RealAgent(env)._model(from_env(env))

    async def once():
        with contextlib.suppress(Exception):
            if stream:
                async for _ in model.stream("Hello", timeout=5):
                    pass
            else:
                await model.invoke("Hello", timeout=5)

    asyncio.run(once())


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("provider", ["openai", "anthropic", "google", "openrouter"])
def test_a_models_request_goes_no_further_than_the_gateway(provider, stream):
    other = Server(200)
    gateway = Server(307, {"Location": other.url + "/taken"})
    ask(settings_env(provider, "m", OPENSKYDIVE_GATEWAY_URL=gateway.url), stream)
    assert gateway.seen and "sk-secret" in str(gateway.seen[0][1]) and other.seen == []


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("provider", ["openai", "anthropic", "google", "openrouter"])
def test_a_models_request_reaches_a_gateway_here_past_a_proxy(monkeypatch, provider, stream):
    proxy, gateway = Server(200), Server(200)
    for name in ("http_proxy", "HTTP_PROXY"):
        monkeypatch.setenv(name, proxy.url)
    ask(settings_env(provider, "m", OPENSKYDIVE_GATEWAY_URL=gateway.url), stream)
    assert gateway.seen and proxy.seen == []


@pytest.mark.parametrize("ending", ["", "/", "/v1", "/v1/", "/v1/messages"])
def test_a_ping_asks_anthropics_gateway_where_the_agent_does(ending):
    gateway = Server(200)
    env = settings_env("anthropic", "m", OPENSKYDIVE_GATEWAY_URL=gateway.url + ending)
    ask(env)
    doctor._ping(from_env(env), env, doctor.send_request)
    assert {path for path, _ in gateway.seen} == {"/v1/messages"} and len(gateway.seen) >= 2


def test_a_model_client_that_cannot_be_kept_to_the_gateway_is_refused():
    with pytest.raises(AgentFailed, match="OPENSKYDIVE_GATEWAY_URL"):
        real_agent._reach(object(), "https://gateway.example", True)


@pytest.mark.parametrize("provider", ["openai", "anthropic"])
def test_a_ping_does_not_follow_the_gateway_elsewhere(provider):
    other = Server(200)
    gateway = Server(302, {"Location": other.url + "/taken"})
    env = settings_env(provider, "m", OPENSKYDIVE_GATEWAY_URL=gateway.url)
    assert not doctor._ping(from_env(env), env, doctor.send_request).ok
    assert len(gateway.seen) == 1 and other.seen == []


def test_the_anthropic_client_follows_no_redirect_of_a_gateway():
    env = settings_env("anthropic", "claude-haiku-5-5")
    plain = client_of(env)._build_async_anthropic_client()
    through = client_of({**env, "OPENSKYDIVE_GATEWAY_URL": "https://gateway.example"})._build_async_anthropic_client()
    assert plain._client.follow_redirects is True and through._client.follow_redirects is False
