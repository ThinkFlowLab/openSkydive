"""The task's model on a computer whose network goes through a proxy: stand-in proxies and models, all local."""

import asyncio
import contextlib
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.request import Request

import pytest

from openskydive_bridge import doctor, model_proxy
from openskydive_bridge.model_config import from_env
from openskydive_bridge.real_agent import RealAgent

from .test_voice_proxy import socks_proxy

HOST = "model.invalid"  # resolves nowhere: only the proxy can reach it
ANSWER = {"choices": [{"message": {"role": "assistant", "content": "OK"}}]}


class Model(BaseHTTPRequestHandler):
    timeout = 2  # a SOCKS greeting is no whole line, and would be waited on for ever

    def setup(self):
        self.server.connections += 1
        super().setup()

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"] or 0))
        self.server.seen.append(self.path)
        body = json.dumps(ANSWER).encode()
        moved = self.path == "/moves"
        self.send_response(302 if moved else self.server.status)
        if moved:
            self.send_header("Location", "/there")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST

    def log_message(self, *_):
        pass


@contextlib.contextmanager
def serving(status=200):
    server = HTTPServer(("127.0.0.1", 0), Model)
    server.seen, server.connections, server.status = [], 0, status
    thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


@pytest.fixture
def system(monkeypatch):
    """Sets the computer's own proxy settings, as Python reads them, with none in the environment."""
    for name in ("http_proxy", "https_proxy", "all_proxy", "socks_proxy", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)

    def use(proxies, left_out=()):
        monkeypatch.setattr(model_proxy, "getproxies", lambda: proxies)
        monkeypatch.setattr(model_proxy, "proxy_bypass", lambda host: host.split(":")[0] in left_out)
        for library in ("httpx", "httpx2"):
            monkeypatch.setattr(pytest.importorskip(library)._utils, "getproxies", lambda: proxies)
        monkeypatch.setattr("urllib.request.getproxies", lambda: proxies)
        monkeypatch.setattr("urllib.request.proxy_bypass", lambda host, proxies=None: host.split(":")[0] in left_out)
    return use


def as_system(kind, port):
    at = f"127.0.0.1:{port}"
    match kind:
        case "macOS":
            return {"socks": f"http://{at}"}
        case "Windows":
            return {"socks": f"socks://{at}", "http": f"socks4://{at}", "https": f"socks4://{at}"}
        case "ALL_PROXY":
            return {"all": f"socks5h://{at}"}


def custom(port, host=HOST):
    return {"OPENSKYDIVE_PROVIDER": "custom", "OPENSKYDIVE_MODEL": "m", "OPENSKYDIVE_API_BASE": f"http://{host}:{port}/v1"}


async def ask(env):
    pytest.importorskip("computer_use_agent")
    with contextlib.suppress(Exception):  # the stand-in's answer is not a whole one; what it was asked counts
        await RealAgent(env)._model(from_env(env)).invoke("Hello", timeout=5)


@pytest.mark.parametrize("kind", ["macOS", "Windows", "ALL_PROXY"])
async def test_a_task_and_the_check_reach_the_model_through_a_socks_proxy(system, kind):
    with serving() as model:
        async with socks_proxy(model.server_address[1]) as (port, hosts):
            system(as_system(kind, port))
            env = custom(model.server_address[1])
            await ask(env)
            assert hosts == [HOST] and model.seen == ["/v1/chat/completions"]
            ping = await asyncio.to_thread(doctor._ping, from_env(env), env, doctor.send_request)
            assert ping.ok and hosts == [HOST, HOST] and len(model.seen) == 2


@pytest.mark.parametrize("kind", ["macOS", "Windows", "ALL_PROXY", "http"])
async def test_a_model_on_this_computer_is_never_reached_through_a_proxy(system, kind):
    with serving() as model, serving() as proxy:
        port = proxy.server_address[1]
        system({"http": f"http://127.0.0.1:{port}"} if kind == "http" else as_system(kind, port))
        env = custom(model.server_address[1], "127.0.0.1")
        await ask(env)
        assert (await asyncio.to_thread(doctor._ping, from_env(env), env, doctor.send_request)).ok
        assert len(model.seen) == 2 and proxy.connections == 0


async def test_a_model_the_computers_settings_leave_out_is_reached_directly(system):
    with serving() as model, serving() as proxy:
        system({"http": f"http://127.0.0.1:{proxy.server_address[1]}"}, left_out=("localtest.me",))
        client = RealAgent(custom(1, "localtest.me"))._model(from_env(custom(1, "localtest.me")))._client
        assert client._build_async_openai_client()._client._mounts == {}
        assert model.connections == proxy.connections == 0


async def test_a_model_elsewhere_keeps_the_http_proxy(system):
    with serving() as proxy:
        port = proxy.server_address[1]
        system({"http": f"http://127.0.0.1:{port}", "socks": "socks://127.0.0.1:1"})
        await ask(custom(80))
        assert len(proxy.seen) == 1


@pytest.mark.parametrize(("proxies", "address", "expected"), [
    ({}, "https://a.example/v1", None),
    ({"https": "http://p:1", "http": "http://p:2"}, "https://a.example/v1", "http://p:1"),
    ({"https": "http://p:1", "http": "http://p:2"}, "http://a.example/v1", "http://p:2"),
    ({"http": "http://p:2"}, "https://a.example/v1", None),
    ({"all": "socks4://p:1"}, "https://a.example/v1", "socks4://p:1"),
])
def test_which_proxy_an_address_gets(monkeypatch, proxies, address, expected):
    monkeypatch.setattr(model_proxy, "getproxies", lambda: proxies)
    assert model_proxy.proxy_of(address) == expected


async def test_the_check_tells_what_a_model_behind_a_socks_proxy_refused(system):
    with serving(401) as model:
        async with socks_proxy(model.server_address[1]) as (port, _):
            system(as_system("macOS", port))
            request = Request(f"http://{HOST}/v1", b"{}")
            with pytest.raises(doctor.PingError, match="HTTP 401") as refused:
                await asyncio.to_thread(doctor.send_request, request, 5)
            assert refused.value.body == ANSWER


async def test_a_socks_proxy_that_does_not_answer_is_an_unreached_model(system):
    system({"socks": "http://127.0.0.1:1"})
    with pytest.raises(OSError):
        await asyncio.to_thread(doctor.send_request, Request(f"http://{HOST}/v1", b"{}"), 5)


@pytest.mark.parametrize("socks", [True, False])
@pytest.mark.parametrize(("gateway", "reached"), [(None, ["/moves", "/there"]), (False, ["/moves", "/there"]), (True, ["/moves"])])
async def test_only_a_gateways_check_follows_no_redirect(system, socks, gateway, reached):
    with serving() as model:
        port = model.server_address[1]
        async with socks_proxy(port) as (proxy, _):
            system(as_system("macOS", proxy) if socks else {})
            request = Request(f"http://{HOST if socks else '127.0.0.1'}:{port}/moves", b"{}")
            if gateway is not None:
                request.through_gateway = gateway
            with contextlib.suppress(doctor.PingError):
                await asyncio.to_thread(doctor.send_request, request, 5)
            assert model.seen == reached
