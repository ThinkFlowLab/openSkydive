"""How qa/live/instant_safari.py opens and hears its Safari, with made-up tabs that report to the real local server."""

import json
import re
import socket
import subprocess
import threading
import time
import urllib.request

import pytest

pytest.importorskip("websockets")  # not in every environment that runs these tests
from tests import live_path  # noqa: E402, F401 - makes qa/live importable
import instant_pages  # noqa: E402
import instant_safari  # noqa: E402
from instant_live import Clock  # noqa: E402

LOOK = {"width": 900, "side": 0, "scroll": 5, "bottom": 4000, "ready": True, "text": "abc", "values": "5,50", "view": 600, "pressed": [], "ticked": []}


class FakeSafari:
    """Windows with tabs, of which one is shown. Each tab with a page of the server reports in a thread of its own."""

    def __init__(self) -> None:
        self.windows: list[list[dict]] = []
        self.shown: list[dict] = []
        self.starts, self.over, self.pid = [], threading.Event(), 99

    def start(self, command: list[str], **_: object) -> "FakeSafari":
        self.starts.append(command)
        if not self.windows:
            self.windows.append([])
        self._add({"url": command[-1], "loads": 1})
        return self

    def _add(self, tab: dict) -> None:
        tab["id"] = f"t{sum(map(len, self.windows))}{len(self.starts)}"
        self.windows[-1].append(tab)
        self.shown[len(self.windows) - 1:] = [tab]
        if tab["url"]:
            threading.Thread(target=self._report, args=(tab,), daemon=True).start()

    def run(self, command: list[str], **_: object) -> None:
        assert command[2].endswith('tell process "Safari"') and command[-1] == "end tell"
        for line in command[4:]:
            if typed := re.fullmatch(r'keystroke "(http[^"]*)"', line):
                self.shown[-1]["goes"] = typed[1]
            if key := re.fullmatch(r'keystroke "(.)" using command down', line):
                self._press(key[1])

    def _press(self, key: str) -> None:
        match key:
            case "n":
                self.windows.append([])
                self._add({"url": "", "loads": 1})
            case "1":
                self.shown[-1] = self.windows[-1][0]
            case "w":
                closed = self.windows[-1].pop(self.windows[-1].index(self.shown[-1]))
                closed["closed"] = True
                self.shown[-1] = self.windows[-1][0]
            case "q":
                self.over.set()

    def post(self, tab: dict, path: str, said: dict) -> dict | None:
        origin = "/".join(tab["url"].split("/")[:3])
        with urllib.request.urlopen(urllib.request.Request(f"{origin}/{path}", json.dumps(said).encode()), timeout=5) as answer:
            return json.load(answer)

    def look(self, tab: dict) -> dict:
        return {**LOOK, "title": tab["url"].rsplit("/", 1)[1], "shown": any(tab is one for one in self.shown), "focused": tab is self.shown[-1], "loaded": tab["loads"]}

    def _report(self, tab: dict) -> None:
        answer = None
        while not self.over.is_set() and "closed" not in tab:
            asked = self.post(tab, "report", {"tab": tab["id"], "url": tab["url"], "look": self.look(tab), "answer": answer})
            answer = {"number": asked["number"], "value": True} if asked else None
            if url := tab.pop("goes", None):
                left = {"tab": tab["id"], "loaded": tab["loads"]}
                tab.update(url=url, loads=tab["loads"] + 1)
                self.post(tab, "report", {"tab": tab["id"], "url": tab["url"], "look": self.look(tab), "answer": None})
                self.post(tab, "gone", left)

    def kill(self) -> None:
        self.over.set()

    def wait(self, timeout: float | None = None) -> None:
        assert timeout is None or self.over.is_set()


@pytest.fixture
def safari(monkeypatch):
    fake, at = FakeSafari(), [0.0]
    monkeypatch.setenv("RUNNER_ENVIRONMENT", "github-hosted")
    monkeypatch.setattr(instant_pages, "_test_browser", lambda: "/Applications/Safari.app/Contents/MacOS/Safari")
    monkeypatch.setattr(instant_pages, "_activate_pid_macos", lambda pid: None)
    monkeypatch.setattr(subprocess, "Popen", fake.start)
    monkeypatch.setattr(subprocess, "run", fake.run)
    pause = threading.Event()

    def sleep(seconds: float) -> None:
        at[0] += seconds
        pause.wait(0.02)

    browser = instant_safari.Safari((), Clock(lambda: at[0], sleep))
    yield fake, browser
    browser.close()


def test_two_windows_open_and_the_empty_tab_is_gone(safari):
    fake, browser = safari
    assert [[tab["url"].rsplit("/", 1)[1] for tab in window] for window in fake.windows] == [["Other"], ["One", "Two", "Three"]]
    window = browser.window()
    assert (window.front.name, len(window.tabs), window.front.focused) == ("One", 3, True)
    assert [row[0] for row in browser.others()] == ["Other"]
    assert all(command[:4] == ["open", "-W", "-a", "/Applications/Safari.app"] for command in fake.starts)


def test_a_page_can_be_asked_and_safari_quits(safari):
    fake, browser = safari
    browser.give_the_keyboard("slider")
    browser.back_to_the_page(browser.extra_rows())
    browser.quit()
    assert fake.over.is_set()


def test_a_page_that_left_does_not_take_the_next_one_in_its_tab_with_it():
    reports = instant_safari.Reports()
    said = {"tab": "a", "url": "http://127.0.0.1:1/One", "answer": None}
    for loaded in (1.0, 2.0):
        reports.heard({**said, "look": {**LOOK, "title": "One", "shown": True, "focused": True, "loaded": loaded}})
    reports.gone({"tab": "a", "loaded": 1.0})
    assert [look["loaded"] for look in reports.looks()] == [2.0]
    reports.gone({"tab": "a", "loaded": 2.0})
    reports.gone({"tab": "b", "loaded": 2.0})
    assert reports.looks() == []


def test_a_window_whose_pages_are_all_hidden_shows_the_start_page():
    reports = instant_safari.Reports()
    reports.heard({"tab": "a", "url": "http://127.0.0.1:1/One", "answer": None, "look": {**LOOK, "title": "One", "shown": False, "focused": False, "loaded": 1.0}})
    assert [(look["title"], look["shown"]) for look in reports.looks()] == [("One", False), ("Start Page", True)]


def test_the_page_heard_last_is_in_front_when_a_sleeping_one_still_says_so():
    reports = instant_safari.Reports()
    for tab, name in (("a", "Two"), ("b", "One"), ("a", "Two")):
        reports.heard({"tab": tab, "url": f"http://127.0.0.1:1/{name}", "answer": None,
                       "look": {**LOOK, "title": name, "shown": True, "focused": True, "loaded": 1.0}})
    reports.heard({"tab": "o", "url": "http://localhost:1/Other", "answer": None, "look": {**LOOK, "title": "Other", "shown": True, "focused": False, "loaded": 1.0}})
    assert {look["title"]: look["shown"] for look in reports.looks()} == {"Two": True, "One": False, "Other": True}


def test_a_page_that_hangs_up_is_gone(safari):
    fake, browser = safari
    said = json.dumps({"tab": "late", "url": browser._url("Two"), "look": {**LOOK, "title": "Two", "shown": False, "focused": False, "loaded": 7}, "answer": None}).encode()
    with socket.create_connection(browser._server.server_address, timeout=5) as line:
        line.sendall(b"POST /report HTTP/1.0\r\nContent-Length: %d\r\n\r\n%s" % (len(said), said))
    deadline = time.monotonic() + 5
    time.sleep(0.3)
    while len(browser.window().tabs) != 3 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert len(browser.window().tabs) == 3 and "late" not in browser.window().tabs


def test_it_never_opens_a_persons_own_safari(monkeypatch):
    monkeypatch.delenv("RUNNER_ENVIRONMENT", raising=False)
    monkeypatch.setattr(instant_pages, "_test_browser", lambda: "/Applications/Safari.app/Contents/MacOS/Safari")
    monkeypatch.setattr(subprocess, "Popen", lambda *given, **named: pytest.fail("opened Safari"))
    with pytest.raises(SystemExit, match="GitHub's Macs"):
        instant_safari.Safari((), Clock(lambda: 0.0, lambda seconds: None))
