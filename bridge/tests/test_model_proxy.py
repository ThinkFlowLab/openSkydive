"""The task's model on a computer whose network goes through a proxy: stand-in proxies and models, all local."""

import asyncio
import contextlib
import json
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace
from urllib.request import Request

import pytest

from openskydive_bridge import doctor, model_proxy
from openskydive_bridge.model_config import from_env
from openskydive_bridge.real_agent import RealAgent

from .socks_stand_in import socks_proxy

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
        settings = {"exclude_simple": False, "exceptions": left_out}

        def bypass(host, proxies=None):
            return urllib.request._proxy_bypass_macosx_sysconf(host, settings)  # the real matching, port and all  # noqa: SLF001
        monkeypatch.setattr(model_proxy, "proxy_bypass", bypass)
        for library in ("httpx", "httpx2"):
            monkeypatch.setattr(pytest.importorskip(library)._utils, "getproxies", lambda: proxies)
        monkeypatch.setattr("urllib.request.getproxies", lambda: proxies)
        monkeypatch.setattr("urllib.request.proxy_bypass", bypass)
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
        case "GNOME":
            return {"all": f"socks://{at}"}
        case "SOCKS4":
            return {"all": f"socks4://{at}"}
        case "no scheme":
            return {"http": at}
        case "http":
            return {"http": f"http://{at}"}


def custom(port, host=HOST):
    return {"OPENSKYDIVE_PROVIDER": "custom", "OPENSKYDIVE_MODEL": "m", "OPENSKYDIVE_API_BASE": f"http://{host}:{port}/v1"}


async def ask(env):
    pytest.importorskip("computer_use_agent")
    with contextlib.suppress(Exception):  # the stand-in's answer is not a whole one; what it was asked counts
        await RealAgent(env)._model(from_env(env)).invoke("Hello", timeout=5)


@pytest.mark.parametrize("kind", ["macOS", "Windows", "ALL_PROXY", "GNOME"])
async def test_a_task_and_the_check_reach_the_model_through_a_socks_proxy(system, kind):
    with serving() as model:
        async with socks_proxy(model.server_address[1]) as (port, hosts):
            system(as_system(kind, port))
            env = custom(model.server_address[1])
            await ask(env)
            assert hosts == [HOST] and model.seen == ["/v1/chat/completions"]
            ping = await asyncio.to_thread(doctor._ping, from_env(env), env, doctor.send_request)
            assert ping.ok and hosts == [HOST, HOST] and len(model.seen) == 2


@pytest.mark.parametrize("kind", ["macOS", "Windows", "ALL_PROXY", "GNOME", "SOCKS4", "no scheme", "http"])
async def test_a_model_on_this_computer_is_never_reached_through_a_proxy(system, kind):
    with serving() as model, serving() as proxy:
        port = proxy.server_address[1]
        system(as_system(kind, port))
        env = custom(model.server_address[1], "127.0.0.1")
        await ask(env)
        assert (await asyncio.to_thread(doctor._ping, from_env(env), env, doctor.send_request)).ok
        assert len(model.seen) == 2 and proxy.connections == 0


@pytest.mark.parametrize("kind", ["macOS", "http"])
@pytest.mark.parametrize("exception", ["127.0.0.*", "127.0.0.0/8"])
async def test_a_model_the_computers_settings_leave_out_is_reached_directly(system, monkeypatch, kind, exception):
    monkeypatch.setattr(model_proxy, "on_this_computer", lambda address: False)  # the only server a test has stands for one elsewhere
    with serving() as model, serving() as proxy:
        system(as_system(kind, proxy.server_address[1]), left_out=[exception])
        env = custom(model.server_address[1], "127.0.0.1")
        await ask(env)
        assert (await asyncio.to_thread(doctor._ping, from_env(env), env, doctor.send_request)).ok
        assert len(model.seen) == 2 and proxy.connections == 0


@pytest.mark.parametrize("address", ["http://studio.local:1234/v1", "http://studio.local/v1"])
def test_an_exception_counts_with_a_port_and_without(system, address):
    system({}, left_out=["*.local"])
    assert model_proxy.direct(address) and not model_proxy.direct("http://studio.example:1234/v1")


async def test_a_proxy_with_no_scheme_is_used(system):
    with serving() as proxy:
        system(as_system("no scheme", proxy.server_address[1]))
        await ask(custom(81))
        assert len(proxy.seen) == 1


async def test_a_socks4_proxy_is_an_unreached_model(system):
    system(as_system("SOCKS4", 1))
    env = custom(82)
    ping = await asyncio.to_thread(doctor._ping, from_env(env), env, doctor.send_request)
    assert not ping.ok and "socks4" in ping.reason


@pytest.mark.parametrize(("name", "value"), [("http_proxy", "127.0.0.1:{}"), ("ALL_PROXY", "socks4://127.0.0.1:{}")])
async def test_a_proxy_in_the_environment_is_kept_from_a_model_on_this_computer(system, monkeypatch, name, value):
    with serving() as model, serving() as proxy:
        at = value.format(proxy.server_address[1])
        system({name.split("_")[0].lower(): at})
        monkeypatch.setenv(name, at)
        env = custom(model.server_address[1], "127.0.0.1")
        await ask(env)
        assert len(model.seen) == 1 and proxy.connections == 0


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
    ({"all": "p:1"}, "https://a.example/v1", "http://p:1"),
    ({"all": "socks://p:1"}, "https://a.example/v1", "socks5h://p:1"),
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


def test_a_socks4_proxy_is_never_replaced_for_a_model_elsewhere(system):
    system(as_system("SOCKS4", 1))
    urls = SimpleNamespace(get_proxy_url=lambda address: None, get_global_proxy_url=None)
    model_proxy.give_to(urls)
    assert urls.get_global_proxy_url(f"http://{HOST}/v1") == "socks4://127.0.0.1:1"
    assert urls.get_global_proxy_url("http://127.0.0.1:1234/v1") == model_proxy.TAKEN_OUT


def test_http_all_proxy_also_carries_the_model_check(monkeypatch):
    with serving() as proxy:
        monkeypatch.setattr(model_proxy, "getproxies", lambda: {"all": f"http://127.0.0.1:{proxy.server_port}"})
        monkeypatch.setattr(model_proxy, "proxy_bypass", lambda host: False)
        env = custom(81)
        assert doctor._ping(from_env(env), env, doctor.send_request).ok
        assert proxy.seen == [f"http://{HOST}:81/v1/chat/completions"]
