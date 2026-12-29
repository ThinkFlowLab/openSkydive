"""The benchmarks' local servers start without the name lookup for which macOS asks about the local network."""

import http.server
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

import pytest

QA = Path(__file__).resolve().parents[2] / "qa"
sys.path[:0] = [str(QA / "live"), str(QA / "demo"), str(QA / "live" / "click_bench"), str(QA / "local-model")]

import common  # noqa: E402
import form_page  # noqa: E402
import key_relay  # noqa: E402
import model_proxy  # noqa: E402
import rerun  # noqa: E402
import screen_stream_measure  # noqa: E402
import server as demo_server  # noqa: E402
import slow_click  # noqa: E402
from tests.jiuwen_stand_ins import ScriptedModel  # noqa: E402


def _refused(name: str = "") -> str:
    raise AssertionError(f"looked up the full name of {name!r}")


@pytest.mark.parametrize("start", [lambda: demo_server.DemoServer().start(), lambda: form_page.DryPage().start()],
                         ids=["demo pages", "form page"])
def test_a_benchmark_page_is_served_without_a_name_lookup(monkeypatch, start: Callable):
    monkeypatch.setattr(socket, "getfqdn", _refused)
    page = start()
    try:
        name = "export.html" if isinstance(page, demo_server.DemoServer) else ""
        with urllib.request.urlopen(page.url + name, timeout=5) as answer:
            assert answer.status == 200 and b"<html" in answer.read().lower()
    finally:
        page.close()


@pytest.mark.parametrize("server", [model_proxy.S, key_relay.S], ids=["model proxy", "key relay"])
def test_a_proxy_listens_without_a_name_lookup(monkeypatch, server: type):
    monkeypatch.setattr(socket, "getfqdn", _refused)
    with server(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler) as proxy:
        with socket.create_connection(proxy.server_address[:2], timeout=5):
            assert proxy.server_name == "127.0.0.1" and proxy.server_port == proxy.server_address[1]


def test_the_pretend_model_listens_without_a_name_lookup(monkeypatch):
    monkeypatch.setattr(socket, "getfqdn", _refused)
    shopper = slow_click.Shopper()
    shopper.shutdown()
    shopper.server_close()


@pytest.mark.parametrize("start", [lambda: common.PageServer().server, lambda: rerun.Server({}).server, lambda: screen_stream_measure.serve("page")],
                         ids=["local model", "click bench", "screen stream"])
def test_a_hand_run_tool_serves_on_a_free_port_without_a_name_lookup(monkeypatch, start: Callable):
    monkeypatch.setattr(socket, "getfqdn", _refused)
    server = start()
    try:
        socket.create_connection(server.server_address[:2], timeout=5).close()
        assert server.server_port > 1023
    finally:
        server.shutdown()
        server.server_close()


def test_the_scripted_model_listens_without_a_name_lookup(monkeypatch):
    monkeypatch.setattr(socket, "getfqdn", _refused)
    model = ScriptedModel([])
    try:
        port = int(model.env["OPENSKYDIVE_API_BASE"].removesuffix("/v1").rpartition(":")[2])
        socket.create_connection(("127.0.0.1", port), timeout=5).close()
        assert port > 1023
    finally:
        model.close()


def test_the_live_tasks_proxy_listens_without_a_name_lookup(tmp_path):
    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
    code = ("import runpy, socket, sys; socket.getfqdn = None; sys.argv = sys.argv[1:]; sys.path.insert(0, sys.argv.pop(0)); "
            "runpy.run_path(sys.argv[0], run_name='__main__')")
    proxy = subprocess.Popen([sys.executable, "-c", code, str(QA / "live"), str(QA / "live" / "rec_proxy.py"), str(port), str(tmp_path / "log")])
    try:
        deadline = time.monotonic() + 10
        while proxy.poll() is None and time.monotonic() < deadline:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=1).close()
                break
            except OSError:
                time.sleep(0.05)
        assert proxy.poll() is None and time.monotonic() < deadline
    finally:
        proxy.kill()
        proxy.wait()
