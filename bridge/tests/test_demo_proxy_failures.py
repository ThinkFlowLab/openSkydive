"""What qa/demo/model_proxy.py logs for a call that the model's provider did not answer in full."""

import http.client
import json
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from tests import release_path  # noqa: F401 - makes qa/demo importable

import model_proxy

HEAD = b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\n"
EVENT = b'data: {"model": "m", "provider": "host"}\n\n'
OVERLOADED = b'data: {"error": {"code": 502, "message": "secret words"}}\n\n'


def chunk(data: bytes) -> bytes:
    return b"%x\r\n%s\r\n" % (len(data), data)


@contextmanager
def provider(answer: bytes, stays_open: bool) -> Iterator[tuple[str, threading.Event]]:
    """Takes one request, sends these bytes and hangs up, or keeps the line open. The event says that the request came."""
    over, came = threading.Event(), threading.Event()
    with socket.create_server(("127.0.0.1", 0)) as server:
        def serve() -> None:
            line, _ = server.accept()
            with line:
                asked = b""
                while not asked.endswith(b"}"):  # hanging up on unread bytes resets the line, another failure
                    asked += line.recv(65536) or b"}"
                came.set()
                line.sendall(answer)
                if stays_open:
                    over.wait(20)
        threading.Thread(target=serve, daemon=True).start()
        try:
            yield f"127.0.0.1:{server.getsockname()[1]}", came
        finally:
            over.set()


def ask(port: int) -> None:
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        client.request("POST", "/api/v1/chat/completions", json.dumps({"model": "m"}))
        client.getresponse().read()
    except (OSError, http.client.HTTPException):
        pass
    finally:
        client.close()


def wait_for(what: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 10
    while not what():
        assert time.monotonic() < deadline, "it did not happen within 10 s"
        time.sleep(0.02)


def logged(log: Path) -> dict:
    wait_for(lambda: log.exists() and log.read_text(encoding="utf-8").endswith("\n"))  # the file is there before its line
    [line] = log.read_text(encoding="utf-8").splitlines()
    return json.loads(line)


class Tape:
    """What a recording would keep."""

    def __init__(self) -> None:
        self.kept: list[tuple[bytes, str]] = []

    def capture(self, req: dict, body: bytes, ctype: str) -> None:
        self.kept.append((body, ctype))


def line_after(answer: bytes, tape: Tape | None, log: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    """What the proxy logs for one call that the provider answers with these bytes."""
    with provider(answer, stays_open=False) as (address, _):
        monkeypatch.setattr(model_proxy, "TEST_UPSTREAM", address)
        with model_proxy.S(("127.0.0.1", 0), model_proxy.handler("m", None, str(log), tape=tape)) as proxy:
            proxy.handle_error = lambda *_: None  # it prints the traceback
            threading.Thread(target=proxy.serve_forever, daemon=True).start()
            ask(proxy.server_port)
            line = logged(log)
            proxy.shutdown()
    return line


@pytest.mark.parametrize(("answer", "why"), [(b"", "RemoteDisconnected"), (HEAD + chunk(EVENT), "IncompleteRead")])
def test_a_call_that_was_cut_is_logged_as_failed(tmp_path, monkeypatch, answer, why):
    line = line_after(answer, None, tmp_path / "proxy.jsonl", monkeypatch)
    assert (line["failed"], line["status"], line["model_ok"]) == (why, None, None)
    assert line["end"] >= line["start"] and line["ms"] >= 0


@pytest.mark.parametrize(("head", "status", "model_ok", "kept"), [
    (HEAD, 200, True, [(EVENT, "text/event-stream")]),
    (HEAD.replace(b"200 OK", b"400 Bad Request"), 400, None, []),
])
def test_only_a_good_answer_is_checked_and_recorded(tmp_path, monkeypatch, head, status, model_ok, kept):
    tape = Tape()
    line = line_after(head + chunk(EVENT) + b"0\r\n\r\n", tape, tmp_path / "proxy.jsonl", monkeypatch)
    assert (line["status"], line["model_ok"], tape.kept) == (status, model_ok, kept)
    assert "failed" not in line and "error_body" not in line


def test_an_answer_without_a_content_type_is_logged(tmp_path, monkeypatch):
    answer = b'{"model": "m"}'
    head = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
    line = line_after(head + chunk(answer) + b"0\r\n\r\n", None, tmp_path / "proxy.jsonl", monkeypatch)
    assert (line["status"], line["model_ok"]) == (200, True)


def test_a_failed_call_took_the_time_until_it_failed(monkeypatch):
    monkeypatch.setattr(model_proxy.time, "time", lambda: 12.3456)
    line = model_proxy.failed_line({"start": 10.0, "path": "/x"}, "open")
    assert (line["end"], line["ms"], line["path"]) == (12.3456, 2345.6, "/x")


def test_an_error_inside_a_stream_is_logged_by_its_code_alone(tmp_path):
    said = model_proxy.summarize(EVENT + OVERLOADED, "text/event-stream")
    assert said["error"] == "502" and "secret" not in json.dumps(said)
    assert model_proxy.summarize(b'data: {"choices": [{"error": {"message": "x"}}]}', "text/event-stream")["error"] == "unknown"
    assert model_proxy.summarize(EVENT, "text/event-stream")["error"] is None


def listens(port: int) -> bool:
    with socket.socket() as knock:
        return knock.connect_ex(("127.0.0.1", port)) == 0


def test_a_call_still_open_when_the_proxy_is_ended_is_logged(tmp_path):
    log = tmp_path / "proxy.jsonl"
    with socket.create_server(("127.0.0.1", 0)) as free:
        port = free.getsockname()[1]
    with provider(HEAD, stays_open=True) as (address, came):
        env = {"DEMO_PROXY_TEST_UPSTREAM": address}
        if sys.platform == "win32":
            env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]  # no sockets there without it
        proxy = model_proxy.start(str(port), str(log), "m", stdout=subprocess.DEVNULL, env=env)
        try:
            wait_for(lambda: listens(port))
            threading.Thread(target=ask, args=(port,), daemon=True).start()
            assert came.wait(10)
            model_proxy.end(proxy)
            assert proxy.wait(10) == 0
        finally:
            proxy.kill()
            proxy.wait()
    line = logged(log)
    assert (line["failed"], line["status"]) == ("open", None)
