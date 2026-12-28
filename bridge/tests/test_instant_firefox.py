"""How qa/live/instant_firefox.py opens and asks its Firefox, with a made-up Firefox behind a real WebSocket."""

import json
import sqlite3
import subprocess
import threading
from pathlib import Path

import pytest

pytest.importorskip("websockets")  # not in every environment that runs these tests
from websockets.sync.server import serve  # noqa: E402

from tests import live_path  # noqa: E402, F401 - makes qa/live importable
import instant_firefox  # noqa: E402
import instant_pages  # noqa: E402
from instant_live import Clock  # noqa: E402

LOOK = {"width": 900, "side": 0, "scroll": 5, "bottom": 4000, "loaded": 1.5, "ready": True, "text": "abc", "values": "5,50", "view": 600, "pressed": [], "ticked": [], "active": "BODY", "texts": []}


class FakeFirefox:
    """Its windows and tabs as WebDriver BiDi changes them. ``front`` is the tab that is shown."""

    def __init__(self) -> None:
        self.tabs = [{"context": "t0", "url": "about:blank", "clientWindow": "w0", "children": None}]
        self.front, self.starts, self.asked, self.pid = "t0", [], [], 99
        self.server = serve(self._answer, "127.0.0.1", 0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def start(self, command: list[str], env: dict[str, str], **_: object) -> "FakeFirefox":
        assert env["MOZ_REMOTE_ALLOW_SYSTEM_ACCESS"] == "1" and "PATH" in env
        self.starts.append(command)
        self.profile = Path(command[command.index("-profile") + 1])
        host, port = self.server.socket.getsockname()[:2]
        (self.profile / "WebDriverBiDiServer.json").write_text(json.dumps({"ws_host": host, "ws_port": port}))
        return self

    def _answer(self, line) -> None:
        for number, text in enumerate(line, 1):
            asked = json.loads(text)
            assert asked["id"] == number
            line.send(json.dumps({"type": "event", "method": "log.entryAdded", "params": {}}))
            try:
                line.send(json.dumps({"type": "success", "id": asked["id"], "result": self._do(asked["method"], asked["params"])}))
            except KeyError as error:
                line.send(json.dumps({"type": "error", "id": asked["id"], "error": "unknown command", "message": str(error)}))

    def _tab(self, context: str) -> dict:
        return next(tab for tab in self.tabs if tab["context"] == context)

    def _do(self, method: str, params: dict) -> dict:
        self.asked.append((method, params))
        match method:
            case "browsingContext.getTree":
                return {"contexts": self.tabs}
            case "browsingContext.create":
                place = len(self.tabs) if params["type"] == "window" else self.tabs.index(self._tab(params["referenceContext"])) + 1
                made = {"context": f"t{len(self.tabs)}", "url": "about:blank", "children": None,
                        "clientWindow": f"w{place}" if params["type"] == "window" else self._tab(params["referenceContext"])["clientWindow"]}
                self.tabs.insert(place, made)
                return {"context": made["context"]}
            case "browsingContext.navigate":
                self._tab(params["context"])["url"] = params["url"]
            case "browsingContext.activate":
                self.front = params["context"]
            case "browsingContext.close":
                self.tabs.remove(self._tab(params["context"]))
            case "script.evaluate":
                return self._evaluate(self._tab(params["target"]["context"]), params["expression"])
            case "session.new" | "browser.close" | "input.performActions":
                pass
            case _:
                raise KeyError(method)
        return {}

    def _evaluate(self, tab: dict, expression: str) -> dict:
        title = tab["url"].rsplit("/", 1)[1] if "//" in tab["url"] else ""
        shown = tab["context"] == self.front or tab["clientWindow"] == "w0"
        if expression == "document.title":
            return {"type": "success", "result": {"type": "string", "value": title}}
        if expression == instant_pages.LOOK:
            look = json.dumps({**LOOK, "title": title, "shown": shown, "focused": tab["context"] == self.front})
            return {"type": "success", "result": {"type": "string", "value": look}}
        if expression.startswith("give("):
            return {"type": "success", "result": {"type": "boolean", "value": True}}
        return {"type": "exception", "exceptionDetails": {"text": "not defined"}}

    def kill(self) -> None:
        self.server.shutdown()

    def wait(self, timeout: float | None = None) -> None:
        return


@pytest.fixture
def firefox(monkeypatch):
    fake, at = FakeFirefox(), [0.0]
    monkeypatch.setattr(instant_pages, "_test_browser", lambda: "firefox")
    monkeypatch.setattr(instant_pages, "platform", "win32")
    monkeypatch.setattr(instant_pages, "_activate_pid_macos", lambda pid: None)
    monkeypatch.setattr(subprocess, "Popen", fake.start)
    browser = instant_firefox.Firefox((), Clock(lambda: at[0], lambda seconds: at.__setitem__(0, at[0] + seconds)))
    yield fake, browser
    browser.close()


def test_two_windows_open_with_the_tabs_in_order(firefox):
    fake, browser = firefox
    assert [tab["url"].rsplit("/", 1)[1] for tab in fake.tabs] == ["Other", "One", "Two", "Three"]
    assert browser.window().front.name == "One" and browser.window().front.focused and len(browser.window().tabs) == 3
    assert [row[0] for row in browser.others()] == ["Other"]
    assert all(params == {"maxDepth": 0} for method, params in fake.asked if method == "browsingContext.getTree")
    assert [params["background"] for method, params in fake.asked if method == "browsingContext.create" and params["type"] == "tab"] == [True, True]
    assert len(fake.starts) == 1 and fake.starts[0][0] == "firefox"


def test_its_own_settings_leave_the_keyboard_and_the_wheel_as_they_are(firefox):
    fake, _ = firefox
    settings = (fake.profile / "user.js").read_text().splitlines()
    assert 'user_pref("remote.prefs.recommended", false);' in settings
    assert 'user_pref("browser.startup.page", 0);' in settings


def test_the_page_is_clicked_and_gets_the_keyboard(firefox):
    fake, browser = firefox
    fake.asked.clear()
    browser.back_to_the_page(())
    clicks = [params for method, params in fake.asked if method == "input.performActions"]
    assert [click["context"] for click in clicks] == [fake.front] * 2
    assert [click["actions"][0]["actions"] for click in clicks] == [
        [{"type": "pointerMove", "x": 5, "y": 5}, {"type": kind, "button": 0}] for kind in ("pointerDown", "pointerUp")]
    browser.give_the_keyboard("check box")
    assert fake.asked[-1] == ("script.evaluate", {"expression": 'give("check box")', "target": {"context": fake.front}, "awaitPromise": True})


def test_the_other_window_closes_alone(firefox):
    _, browser = firefox
    browser.close_others()
    assert browser.others() == [] and len(browser.window().tabs) == 3


def test_a_tab_that_cannot_be_asked_is_left_out(firefox, monkeypatch):
    fake, browser = firefox
    monkeypatch.setattr(fake, "_evaluate", lambda tab, expression: {"type": "exception", "exceptionDetails": {}})
    assert browser._devtools.looks() == [] and {target["title"] for target in browser._devtools.targets()} == {""}


def test_what_firefox_refuses_is_an_error(firefox):
    _, browser = firefox
    with pytest.raises(ValueError, match="browsingContext.reload: unknown command"):
        browser._devtools.send("browsingContext.reload", {})
    with pytest.raises(ValueError, match="Page.reload"):
        browser._devtools.ask({"id": "t0"}, "Page.reload", {})


def test_only_bookmarks_of_the_test_pages_count(firefox):
    fake, browser = firefox
    with sqlite3.connect(fake.profile / "places.sqlite") as places:
        places.executescript("""CREATE TABLE moz_places (id INTEGER, url TEXT); CREATE TABLE moz_bookmarks (fk INTEGER);
            INSERT INTO moz_places VALUES (1, 'http://127.0.0.1:4711/One'), (2, 'https://www.mozilla.org/'), (3, 'http://127.0.0.1:4711/Two');
            INSERT INTO moz_bookmarks VALUES (1), (2), (NULL);""")
    places.close()
    assert browser.quit() == 1 and fake.asked[-1] == ("browser.close", {})


def test_the_port_is_not_known_until_firefox_wrote_it(firefox):
    fake, browser = firefox
    path = fake.profile / "WebDriverBiDiServer.json"
    path.write_text("")
    assert browser._reader() is None
    path.unlink()
    assert browser._reader() is None
