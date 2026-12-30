"""A stand-in model server for tests that run the real agent."""

import asyncio
import json
import re
import sys
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from openskydive_bridge import messages
from openskydive_bridge.messages import Message
from openskydive_bridge.protocol import Event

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


@pytest.fixture
def pass_time(monkeypatch: pytest.MonkeyPatch) -> Callable[[float], None]:
    """Moves the running loop's clock forward, so that a limit ends exactly when the test says."""
    def forward(seconds: float) -> None:
        loop = asyncio.get_running_loop()
        clock = loop.time
        monkeypatch.setattr(loop, "time", lambda: clock() + seconds)

    return forward


@pytest.fixture
def no_front_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """As on Linux: no app's keys go through the person's keyboard, so the window in front is not read or asked about."""
    monkeypatch.setattr(sys, "platform", "linux")


@pytest.fixture(autouse=True)
def _no_earlier_imports():
    """code_check.KNOWN holds what earlier calls imported, process-wide: each test starts with none."""
    from openskydive_bridge import code_check

    code_check.KNOWN.clear()
    yield
    code_check.KNOWN.clear()


@pytest.fixture(autouse=True)
def _no_earlier_passwords():
    """redact.GIVEN holds the passwords of earlier requests, process-wide: each test starts with none."""
    from openskydive_bridge.redact import GIVEN

    GIVEN.clear()
    yield
    GIVEN.clear()


@pytest.fixture(autouse=True)
def _no_default_browser(monkeypatch):
    """No test reads this computer's default browser (test_default_browser.py says what Windows answers)."""
    monkeypatch.setattr("openskydive_bridge.default_browser.name", lambda: None)


@pytest.fixture(autouse=True)
def _no_early_driver(monkeypatch):
    """On Windows the driver's server starts beside the agent's build: no test starts the one installed here."""
    from openskydive_bridge.real_agent import RealAgent

    def none(self):
        raise RuntimeError("no driver in a test")

    monkeypatch.setattr(RealAgent, "_new_connection", none)


@pytest.fixture(autouse=True)
def _driver_patched(monkeypatch, request):
    """The tests stand in for the driver (or run an unpatched one): the check for its patches is
    test_driver_patches.py's to test."""
    if request.node.get_closest_marker("driver_patches") is None:
        monkeypatch.setattr("openskydive_bridge.driver_patches.REQUIRED", {})
        monkeypatch.setattr("openskydive_bridge.driver_patches.shortcut_driver_ready", lambda: True)
        # Nor does a test depend on whether the driver installed here has patch 0009, which adds a mark to each call: one
        # about the marks says so itself (test_element_baseline_marks.py).
        monkeypatch.setattr("openskydive_bridge.driver_patches.offers_element_baseline", lambda: False)
        # Nor on patch 0011, which offers the ear two more fields on Linux and Windows (test_open_first.py).
        monkeypatch.setattr("openskydive_bridge.driver_patches.offers_closed_apps", lambda: False)
        # Tests opt into driver-side shortcut checks explicitly.
        monkeypatch.setattr("openskydive_bridge.driver_patches.offers_ask_first", lambda: False)


@pytest.fixture(autouse=True)
def _driver_without_quick_options(monkeypatch):
    """Tests run as with a driver that lacks patch 0002's options, whatever is installed and on whatever system: on
    Windows with the patched driver, the loop's clicks and background reads would carry them, and the tests' code
    shapes and stand-in reads are the plain ones. Tests of the options set ``driver_options.supported`` themselves."""
    from openskydive_bridge import driver_options

    monkeypatch.setattr(driver_options, "supported", lambda: False)
    monkeypatch.setattr(driver_options, "element_click_supported", lambda option: False)  # patches 0013, 0027


# The fields of an event that a person reads, where the bridge writes the words itself. Tests make pauses with words of
# their own, so test_messages.py looks at each of those.
READ = {"failed": ("reason", "detail"), "helper_ended": ("reason",), "live_voice": ("reason",),
        "voice_alert": ("text",), "voice_intent": ("note",)}
# What the tests' stand-ins for a provider, a driver or a model say there: such words have no code.
OTHERS = re.compile(r"helper crashed|TimeoutError|The window closed|model down|the model failed|driver exited|"
                    r"NameError: \S+|Model refused|broken|The driver went away|The other agent left\.|"
                    r"Couldn't find Export in Ledger|No model|Connection lost|No credit left\.|Your Gemini key reached its quota\.")

# Fields with words of the model, a person or another agent, and of the bridge: one that says what a sentence of the bridge
# says must be that sentence.
MIXED = {"confirm": ("question", "allow"), "guide": ("title", "label"), "done": ("summary",)}


def _sentences(node: str | list | dict) -> list[str]:
    if isinstance(node, str):
        return [node]
    return [text for each in (node.values() if isinstance(node, dict) else node) for text in _sentences(each)]


def _forms(texts: list[str]) -> re.Pattern[str]:
    return re.compile("|".join(r"(?s:.+)".join(map(re.escape, re.split(r"\{\w+\}", text))) for text in texts))


QUESTIONS = _forms([text for text in _sentences([*messages._SENTENCES["ask"].values(), *messages._SENTENCES["allow"].values()])
                    if text[0].isalpha()])
# A model may say "Done" or name a step as the bridge does: only a longer sentence is surely the bridge's.
OWN = {"confirm": QUESTIONS, **dict.fromkeys(("guide", "done"), _forms(
    [text for text in _sentences(messages._SENTENCES) if len(re.sub(r"\{\w+\}", "", text)) > 20]))}


@pytest.fixture(autouse=True)
def _own_sentences_have_codes(monkeypatch):
    """Whatever a test makes the bridge do: a sentence of its own that a person reads goes out with its code."""
    bare: list[str] = []
    made = Event.__init__

    def note(event: Event, kind: str, fields: dict = {}) -> None:  # noqa: B006 - only read
        made(event, kind, fields)
        if not sys._getframe(1).f_globals["__name__"].startswith("openskydive_bridge."):
            return  # an event a test makes itself
        texts = [(name, fields.get(name)) for name in READ.get(kind, ())]
        bare.extend(f"{kind}.{name}: {text}" for name, text in texts
                    if text and not isinstance(text, Message) and not OTHERS.fullmatch(text))
        mixed = [(name, fields.get(name)) for name in MIXED.get(kind, ())]
        bare.extend(f"{kind}.{name}: {text}" for name, text in mixed
                    if text and not isinstance(text, Message) and OWN[kind].fullmatch(text.rstrip("?")))

    monkeypatch.setattr(Event, "__init__", note)
    yield
    assert bare == []
