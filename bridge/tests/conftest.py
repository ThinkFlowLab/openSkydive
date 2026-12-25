"""A stand-in model server for tests that run the real agent."""

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

ANSWER = {
    "id": "stand-in",
    "object": "chat.completion",
    "created": 0,
    "model": "stand-in",
    "choices": [{"index": 0, "message": {"role": "assistant", "content": "Done."}, "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
}


class _StandInModel(BaseHTTPRequestHandler):
    requests: list[dict] = []

    def log_message(self, *args: object) -> None:
        return

    def do_POST(self) -> None:
        self.requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        body = json.dumps(ANSWER).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def model_server() -> Iterator[tuple[str, list[dict]]]:
    _StandInModel.requests = []
    server = HTTPServer(("127.0.0.1", 0), _StandInModel)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/v1", _StandInModel.requests
    server.shutdown()


@pytest.fixture(autouse=True)
def _no_earlier_imports():
    """code_check.KNOWN holds what earlier calls imported, process-wide: each test starts with none."""
    from openskydive_bridge import code_check

    code_check.KNOWN.clear()
    yield
    code_check.KNOWN.clear()


@pytest.fixture(autouse=True)
def _no_default_browser(monkeypatch):
    """No test reads this computer's default browser (test_default_browser.py says what Windows answers)."""
    monkeypatch.setattr("openskydive_bridge.default_browser.name", lambda: None)


@pytest.fixture(autouse=True)
def _driver_patched(monkeypatch, request):
    """The tests stand in for the driver (or run an unpatched one): the check for its patches is
    test_driver_patches.py's to test."""
    if request.node.get_closest_marker("driver_patches") is None:
        monkeypatch.setattr("openskydive_bridge.driver_patches.REQUIRED", {})
        # Nor does a test depend on whether the driver installed here has patch 0009, which adds a mark to each call: one
        # about the marks says so itself (test_element_baseline_marks.py).
        monkeypatch.setattr("openskydive_bridge.driver_patches.offers_element_baseline", lambda: False)
        # Nor on patch 0011, which offers the ear two more fields on Linux and Windows (test_open_first.py).
        monkeypatch.setattr("openskydive_bridge.driver_patches.offers_closed_apps", lambda: False)


@pytest.fixture(autouse=True)
def _driver_without_quick_options(monkeypatch):
    """Tests run as with a driver that lacks patch 0002's options, whatever is installed and on whatever system: on
    Windows with the patched driver, the loop's clicks and background reads would carry them, and the tests' code
    shapes and stand-in reads are the plain ones. Tests of the options set ``driver_options.supported`` themselves."""
    from openskydive_bridge import driver_options

    monkeypatch.setattr(driver_options, "supported", lambda: False)
    monkeypatch.setattr(driver_options, "element_click_supported", lambda option: False)  # patches 0013, 0027
