"""Simulate Windows certificate enumeration in a fresh process for each agent import."""

import asyncio
import asyncio.sslproto
import http.client
import json
import os
import ssl
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

import certifi
import pytest

from openskydive_bridge import __main__ as bridge, chatgpt_account, doctor, voice_check
from openskydive_bridge.jiuwen_agent import JiuwenAgent
from openskydive_bridge.model_config import ModelSettings
from openskydive_bridge.real_agent import RealAgent

ENV = {"OPENSKYDIVE_PROVIDER": "ollama", "OPENSKYDIVE_MODEL": "qwen3.5:4b-4k"}


class ClientReady(Exception):
    pass


@pytest.mark.parametrize("case", ["jiuwen", "classic", "doctor"])
def test_bad_windows_certificate_allows_verified_startup(case: str) -> None:
    pytest.importorskip("computer_use_agent")
    result = subprocess.run([sys.executable, "-B", __file__, case], text=True, capture_output=True, timeout=60)
    assert result.returncode == 0, result.stderr
    if case == "doctor":
        answer = json.loads(result.stdout.splitlines()[-1])
        assert answer["runtime"] is None
        assert answer["bundled_certificates"] is True


def failure(code: int) -> OSError:
    error = OSError("certificate enumeration failed")
    error.winerror = code
    return error


@contextmanager
def windows_stores() -> Iterator[Mock]:
    with patch.object(ssl, "sys", SimpleNamespace(platform="win32")), patch.object(
        ssl, "enum_certificates", create=True, return_value=[]
    ) as stores:
        yield stores


@pytest.mark.parametrize("bad_store", ["CA", "ROOT"])
def test_voice_keeps_readable_stores_and_restores_the_loader(bad_store: str) -> None:
    def certificates(name: str) -> list:
        if name == bad_store:
            raise failure(-2146881269)
        return []

    async def open_voice(provider: str, env: object) -> None:
        check_trust(asyncio.sslproto._create_transport_context(False, "example.org"))

    with windows_stores() as stores, patch.object(voice_check, "problem", open_voice):
        stores.side_effect = certificates
        voice_check.main(["openai"])
        assert [args[0][0] for args in stores.call_args_list] == ["CA", "ROOT"]
        with pytest.raises(OSError):
            ssl.create_default_context()


@pytest.mark.parametrize("broken", [True, False])
def test_https_ping_warns_only_on_fallback(broken: bool, capsys: pytest.CaptureFixture[str]) -> None:
    def ping(request: object, timeout: float) -> bytes:
        context = http.client.HTTPSConnection("example.org")._context
        if broken:
            check_trust(context)
        return b'{"choices": [{}]}'

    with (
        windows_stores() as stores,
        patch.object(doctor, "send_request", ping),
        patch.object(doctor, "runtime_problem", return_value=None),
        patch.dict(os.environ, ENV),
        patch.object(sys, "argv", ["doctor", "--ping"]),
    ):
        if broken:
            stores.side_effect = failure(-2146881269)
        doctor.main()
    answer = json.loads(capsys.readouterr().out)
    assert answer["ping"]["ok"] and answer.get("bundled_certificates", False) is broken


def test_account_client_uses_verified_roots() -> None:
    with (
        windows_stores() as stores,
        patch.object(sys, "stdin", SimpleNamespace(buffer=BytesIO(b"{}"))),
        patch.object(chatgpt_account, "_answer", return_value={}) as answer,
    ):
        stores.side_effect = failure(-2146881269)
        assert chatgpt_account.main() == 0
    check_trust(answer.call_args.args[1]._transport._pool._ssl_context)


@pytest.mark.parametrize("code,purpose", [(5, ssl.Purpose.SERVER_AUTH), (-2146881269, ssl.Purpose.CLIENT_AUTH)])
def test_other_failures_and_client_authentication_propagate(code: int, purpose: ssl.Purpose) -> None:
    error = failure(code)

    async def open_voice(provider: str, env: object) -> None:
        ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).load_default_certs(purpose)

    with windows_stores() as stores, patch.object(voice_check, "problem", open_voice), pytest.raises(OSError) as exc:
        stores.side_effect = error
        voice_check.main(["openai"])
    assert exc.value is error


def check_trust(context: ssl.SSLContext) -> None:
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    assert context.cert_store_stats()["x509_ca"] > 0
    roots = ssl.create_default_context(cafile=certifi.where()).get_ca_certs(binary_form=True)
    assert set(roots) <= set(context.get_ca_certs(binary_form=True))


def start(case: str) -> None:
    if case == "doctor":
        with patch.object(sys, "argv", ["doctor"]), patch.dict(os.environ, ENV):
            doctor.main()
        return
    agent = (JiuwenAgent if case == "jiuwen" else RealAgent)(ENV)
    build = agent._model

    def connect(settings: ModelSettings) -> None:
        client = build(settings)._client._build_async_openai_client()
        try:
            context = client._client._transport._pool._ssl_context
            check_trust(context)
            assert context.minimum_version >= ssl.TLSVersion.TLSv1_2
            assert context.options & ssl.OP_NO_RENEGOTIATION
        finally:
            asyncio.run(client.close())
        raise ClientReady

    async def run(args: object, redactor: object) -> None:
        with patch.object(agent, "_model", side_effect=connect) as called, pytest.raises(ClientReady):
            await asyncio.to_thread(agent._build)
        called.assert_called_once()

    with patch.object(bridge, "_run", run):
        bridge.main([])


def simulate_windows() -> None:
    with windows_stores() as stores:
        stores.side_effect = failure(-2146881269)
        start(sys.argv[1])
        check_trust(sys.modules["aiohttp.connector"]._SSL_CONTEXT_VERIFIED)


if __name__ == "__main__":
    simulate_windows()
