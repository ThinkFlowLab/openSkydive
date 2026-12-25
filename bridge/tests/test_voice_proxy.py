"""Cloud voice on a computer whose network goes through a SOCKS proxy: a stand-in proxy and provider, both local."""

import asyncio
import json
from contextlib import asynccontextmanager

import pytest
import websockets

from openskydive_bridge import live_openai_realtime, live_qwen, voice_check
from openskydive_bridge.voice_proxy import proxy_for

PROVIDER_HOST = "voice.invalid"  # resolves nowhere: only the proxy can reach it
ENV = {"DASHSCOPE_API_KEY": "sk-test", "OPENAI_API_KEY": "sk-test", "DASHSCOPE_REGION": "cn-beijing", "DASHSCOPE_WORKSPACE_ID": "llm-abc1"}


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except ConnectionError:
        pass
    finally:
        writer.close()


@asynccontextmanager
async def socks_proxy(provider_port: int):
    """A SOCKS5 proxy (RFC 1928, no sign-in) that takes every connection to the local provider; yields its port and the hosts asked for."""
    hosts: list[str] = []

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        _, methods = await reader.readexactly(2)
        await reader.readexactly(methods)
        writer.write(b"\x05\x00")
        *_, length = await reader.readexactly(5)
        hosts.append((await reader.readexactly(length)).decode())
        await reader.readexactly(2)
        there, back = await asyncio.open_connection("127.0.0.1", provider_port)
        writer.write(b"\x05\x00\x00\x01" + bytes(6))
        await asyncio.gather(_pipe(reader, back), _pipe(there, writer))

    async with await asyncio.start_server(serve, "127.0.0.1", 0) as server:
        yield server.sockets[0].getsockname()[1], hosts


def use_proxy(monkeypatch, port: int, socks: str = "http") -> None:
    for name in ("http_proxy", "https_proxy", "all_proxy", "ws_proxy", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.setenv("socks_proxy", f"{socks}://127.0.0.1:{port}")  # "http" is macOS' form, "socks" Windows'
    monkeypatch.setenv("https_proxy", f"http://127.0.0.1:{port}")  # proxy tools set both; SOCKS is the one taken


def reach(monkeypatch, port: int) -> None:
    url = f"ws://{PROVIDER_HOST}:{port}"
    monkeypatch.setattr(live_qwen, "address", lambda env: url)
    build = voice_check.create_backend
    monkeypatch.setattr(voice_check, "create_backend", lambda env, provider: (
        live_openai_realtime.OpenAIRealtime(env, url) if provider == "openai" else build(env, provider=provider)))


@pytest.mark.parametrize("socks", ["http", "socks"])
@pytest.mark.parametrize("provider", ["qwen", "openai", "qwen-omni"])
async def test_a_voice_session_opens_through_a_socks_proxy(monkeypatch, provider, socks):
    async def accept(socket) -> None:
        async for _ in socket:
            await socket.send(json.dumps({"type": "session.updated"}))

    async with websockets.serve(accept, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        async with socks_proxy(port) as (proxy_port, hosts):
            use_proxy(monkeypatch, proxy_port, socks)
            reach(monkeypatch, port)
            assert await voice_check.problem(provider, ENV) is None
    assert hosts == [PROVIDER_HOST]


def test_a_host_the_proxy_is_not_for_is_reached_without_it(monkeypatch):
    use_proxy(monkeypatch, 1, "socks")
    monkeypatch.setenv("no_proxy", PROVIDER_HOST)
    assert proxy_for(f"wss://{PROVIDER_HOST}/realtime") is True  # websockets' own choice, which is none for this host


@pytest.mark.parametrize("socks", ["http", "socks"])
def test_a_server_on_this_computer_is_never_reached_through_a_proxy(monkeypatch, socks):
    use_proxy(monkeypatch, 1, socks)
    assert proxy_for("ws://127.0.0.1:8000/realtime") is None


async def test_with_a_proxy_that_does_not_answer_the_person_is_told_to_check_it(monkeypatch):
    use_proxy(monkeypatch, 1)
    reach(monkeypatch, 443)
    assert await voice_check.problem("qwen", ENV) == (
        "Could not reach DashScope. Check the proxy this computer uses, the network, the region and the workspace ID.")


async def test_a_timeout_behind_a_proxy_names_the_proxy_too(monkeypatch):
    async def silent(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.read()
        writer.close()

    async with await asyncio.start_server(silent, "127.0.0.1", 0) as server:
        use_proxy(monkeypatch, server.sockets[0].getsockname()[1])
        reach(monkeypatch, 443)
        monkeypatch.setattr(voice_check, "LIMIT_S", 0.2)
        assert await voice_check.problem("qwen", ENV) == (
            "DashScope did not answer in time. Check the proxy this computer uses and the network, and try again.")
