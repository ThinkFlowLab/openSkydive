"""How qa/live/instant_pages.py opens and asks its Chrome, with a made-up Chrome and debugging port."""

import http
import json
import signal
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

pytest.importorskip("websockets")  # not in every environment that runs these tests
from websockets.datastructures import Headers  # noqa: E402
from websockets.exceptions import ConnectionClosedOK, WebSocketException  # noqa: E402
from websockets.http11 import Response  # noqa: E402
from websockets.sync.server import serve  # noqa: E402

from openskydive_bridge.commands.sound import Level  # noqa: E402
from tests import live_path  # noqa: E402, F401 - makes qa/live importable
from tests.test_sound import FakeSound  # noqa: E402
import instant_browser  # noqa: E402
import instant_pages  # noqa: E402
from instant_commands import STEPS, Tab, Window, steps_here  # noqa: E402
from instant_live import Clock  # noqa: E402
from instant_pages import DevTools, bookmarks_in, page, port_in, titles_in, window_in  # noqa: E402

LOOK = {"shown": True, "title": "One", "width": 900, "scroll": 5, "bottom": 4000, "loaded": 1.5, "ready": True, "focused": True, "text": "abc"}


def look(id: str, window: int, **changed) -> dict:
    return {**LOOK, "id": id, "window": window, **changed}


def test_the_window_under_test_is_the_one_that_is_not_another():
    looks = [look("b", 2), look("a", 2, shown=False), look("z", 1)]
    assert window_in(looks, {1}) == Window(("a", "b"), Tab("One", 900, 5, 4000, 1.5, "abc", True))


@pytest.mark.parametrize("looks", (
    [], [look("z", 1)], [look("a", 2, shown=False)], [look("a", 2, ready=False)], [look("a", 2), look("b", 2)],
))
def test_no_page_or_two_in_front_is_no_window_yet(looks):
    assert window_in(looks, {1}) is None


def test_the_titles_are_those_that_have_loaded():
    assert titles_in([look("a", 2), look("b", 2, title="B"), look("c", 2, ready=False), look("z", 1)], {1}) == ["B", "One"]


def test_bookmarks_and_port_are_read_from_the_profile(tmp_path):
    assert bookmarks_in(tmp_path) == 0 and port_in(tmp_path) is None
    (tmp_path / "Default").mkdir()
    (tmp_path / "Default/Bookmarks").write_text('{"type": "url"} {"type": "folder"} {"type": "url"}', encoding="utf-8")
    (tmp_path / "DevToolsActivePort").write_text("")
    assert bookmarks_in(tmp_path) == 2 and port_in(tmp_path) is None
    (tmp_path / "DevToolsActivePort").write_text("4711\n/devtools/browser/x")
    assert port_in(tmp_path) == 4711


def test_only_the_third_page_has_a_field():
    assert "<title>One</title>" in page("One") and "textarea" not in page("One") and ">29</p>" in page("One") and ">30<" not in page("One")
    assert ">abc</textarea>" in page("Three")


@pytest.fixture
def port():
    """A debugging port with a page, one that closes when it is asked, and a worker."""
    def answer(line) -> None:
        asked = json.loads(line.recv())
        line.send(json.dumps({"method": "Page.loaded"}))
        if line.request.path == "/gone":
            line.send(json.dumps({"id": asked["id"], "error": {"message": "no such page"}}))
            return
        if line.request.path == "/closing":
            line.close()
            return
        results = {"Runtime.evaluate": {"result": {"value": json.dumps(LOOK)}}, "Browser.getWindowForTarget": {"windowId": 7}}
        line.send(json.dumps({"id": asked["id"], "result": results.get(asked["method"], {"got": asked["params"]})}))

    def listed(line, request) -> Response | None:
        if request.path != "/json/list":
            return None
        at = f"ws://127.0.0.1:{server.socket.getsockname()[1]}"
        body = json.dumps([{"type": kind, "id": kind[0] + path, "title": path, "webSocketDebuggerUrl": f"{at}/{path}"}
                           for kind, path in (("page", "one"), ("page", "gone"), ("page", "closing"), ("worker", "w"))]).encode()
        return Response(http.HTTPStatus.OK, "OK", Headers({"Content-Length": str(len(body))}), body)

    server = serve(answer, "127.0.0.1", 0, process_request=listed)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.socket.getsockname()[1]
    server.shutdown()


def test_chrome_is_asked_over_its_port(port):
    chrome = DevTools(port)
    assert [target["title"] for target in chrome.targets()] == ["one", "gone", "closing"]
    assert chrome.ask(chrome.targets()[0], "Page.navigate", {"url": "x"}) == {"got": {"url": "x"}}
    assert chrome.looks() == [{**LOOK, "id": "pone", "window": 7}]


class FakeChrome:
    """Chrome's windows and pages as its starts and the debugging port change them."""

    def __init__(self, profile_slow: int = 0, never: str = "", no_answer: Exception | None = None) -> None:
        self.starts, self.asked, self.pages, self.killed = [], [], [], 0
        self.focused, self._slow, self._never, self.quit = False, profile_slow, never, False
        self._no_answer = no_answer  # to the request to quit
        self.pid = 99

    def start(self, command: list[str], **_: object) -> "FakeChrome":
        self.starts.append(command)
        window = len(self.starts)
        if self._never != f"window {window}":
            self.pages += [look(url.rsplit("/", 1)[1], window, title=url.rsplit("/", 1)[1], shown=n == 0)
                           for n, url in enumerate(c for c in command if c.startswith("http"))]
        profile = next(Path(c.partition("=")[2]) for c in command if c.startswith("--user-data-dir="))
        if self._never != "port":
            (profile / "DevToolsActivePort").write_text("4711\n/x")
        self.profile = profile
        return self

    def __call__(self, port: int) -> "FakeChrome":
        assert port == 4711
        return self

    def targets(self) -> list[dict]:
        return self.pages

    def looks(self) -> list[dict]:
        return [{**each, "focused": self.focused} for each in self.pages]

    def ask(self, target: dict, method: str, params: dict) -> dict:
        self.asked.append((target["id"], method, params))
        if method == "Page.close":
            self.pages.remove(target)
            raise WebSocketException("the page is gone")
        if method == "Page.navigate":
            target["title"] = params["url"].rsplit("/", 1)[1]
        if method == "Browser.close" and self._never != "quit":
            self.quit = True
            if self._no_answer is not None:
                raise self._no_answer
        return {}

    def to_front(self, pid: int) -> None:
        self.focused = pid == self.pid and self._never != "front"

    def kill(self) -> None:
        self.killed += 1

    def wait(self, timeout: float | None = None) -> None:
        if timeout is None:
            self.killed += 10
        elif self.quit:  # its bookmarks are in the file once it is gone, and perhaps no earlier
            (self.profile / "Default").mkdir()
            (self.profile / "Default/Bookmarks").write_text('{"type": "url"}', encoding="utf-8")
        else:
            raise subprocess.TimeoutExpired("chrome", timeout)


def opened(monkeypatch, chrome: FakeChrome) -> tuple[instant_pages.Browser, list[float]]:
    at = [0.0]
    monkeypatch.setattr(instant_pages, "_find_chrome", lambda: "chrome")
    monkeypatch.setattr(instant_pages.subprocess, "Popen", chrome.start)
    monkeypatch.setattr(instant_pages, "DevTools", chrome)
    monkeypatch.setattr(instant_pages, "_activate_pid_macos", chrome.to_front)
    clock = Clock(lambda: at[0], lambda seconds: at.__setitem__(0, at[0] + seconds))
    try:
        return instant_pages.Browser(("--no-sandbox",), clock), at
    except SystemExit:
        assert at[0] == 25.0 and chrome.killed == 11
        raise


def test_two_windows_open_and_the_second_has_a_way_back(monkeypatch):
    chrome = FakeChrome()
    browser, _ = opened(monkeypatch, chrome)
    assert all(thread.daemon for thread in threading.enumerate() if thread.name == "instant-pages")
    assert browser._folder._ignore_cleanup_errors  # Windows keeps files of a closed Chrome a moment longer
    first, second = chrome.starts
    assert first[0] == "chrome" and "--no-sandbox" in first and "--new-window" in second and "--remote-debugging-port=0" in first
    assert first[-1].startswith("http://localhost:") and all(url.startswith("http://127.0.0.1:") for url in second[-3:])
    assert [(id, method) for id, method, _ in chrome.asked] == [("Before", "Page.navigate"), ("Before", "Page.bringToFront")]
    assert browser.window().front.name == "One" and browser.window().tabs == ("Before", "Three", "Two")
    assert browser.others() == [("Other", 900, 5, 1.5)]
    browser.back_to_the_page()
    click = {"x": 5, "y": 5, "button": "left", "clickCount": 1}
    assert chrome.asked[2:] == [("Before", "Page.bringToFront", {}),
                                ("Before", "Input.dispatchMouseEvent", {"type": "mousePressed", **click}),
                                ("Before", "Input.dispatchMouseEvent", {"type": "mouseReleased", **click})]
    browser.close_others()
    assert browser.others() == [] and browser.window().tabs == ("Before", "Three", "Two")
    with urllib.request.urlopen(second[-1]) as answer:
        assert "<title>Three</title>" in answer.read().decode() and answer.headers["Cache-Control"] == "no-store"
    with pytest.raises(urllib.error.HTTPError, match="404"):
        urllib.request.urlopen(second[-1] + "x")
    browser.close()
    assert chrome.killed == 11 and not chrome.profile.exists()


@pytest.mark.parametrize("no_answer", (None, ConnectionClosedOK(None, None), TimeoutError()), ids=("answers", "is gone", "is slow"))
def test_chrome_is_closed_as_a_person_would_before_its_bookmarks_are_counted(monkeypatch, no_answer):
    chrome = FakeChrome(no_answer=no_answer)
    browser, _ = opened(monkeypatch, chrome)
    assert browser.quit() == 1 and chrome.killed == 0
    browser.close()
    assert not chrome.profile.exists()


def test_a_chrome_that_does_not_quit_is_an_error(monkeypatch):
    browser, _ = opened(monkeypatch, FakeChrome(never="quit"))
    with pytest.raises(subprocess.TimeoutExpired, match="60"):
        browser.quit()
    browser.close()


@pytest.mark.parametrize("never, said", (
    ("port", "Chrome opened no debugging port"), ("window 1", "the first window did not open"),
    ("window 2", "the pages ['Before', 'Three', 'Two'] did not open"), ("front", "did not come to the front"),
))
def test_what_does_not_open_ends_the_run_and_chrome(monkeypatch, never, said):
    with pytest.raises(SystemExit) as ended:
        opened(monkeypatch, FakeChrome(never=never))
    assert said in str(ended.value) and "within 25 s" in str(ended.value)


@pytest.fixture
def interruptible():
    """As in a terminal: a program that a shell starts in the background ignores Ctrl+C from the beginning."""
    earlier = signal.signal(signal.SIGINT, signal.default_int_handler)
    yield
    signal.signal(signal.SIGINT, earlier)


@pytest.mark.usefixtures("interruptible")
@pytest.mark.parametrize("ends", (lambda: signal.raise_signal(signal.SIGTERM), lambda: signal.raise_signal(signal.SIGINT)))
def test_an_interrupted_run_puts_the_sound_back_whatever_comes_next(ends):
    sound = FakeSound(50, True)
    puts_back = sound.set_percent

    def interrupted(wanted: int, now: int) -> None:
        ends()  # once more, while it is put back
        puts_back(wanted, now)

    before = signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)
    with pytest.raises((SystemExit, KeyboardInterrupt)):
        with instant_browser.put_back(sound, sound.now):
            sound.now, sound.set_percent = Level(80, False), interrupted
            ends()
            time.sleep(1)
    assert sound.now == Level(50, True) and (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)) == before


class Parts:
    """Stands for the bridge, the model, the browser and the film in ``instant_browser.run``."""

    def __init__(self, kept: int = 1) -> None:
        self.done: list[str] = []
        self.kept = kept  # bookmarks in Chrome's file once it quit
        self.env, self.requests = {"OPENSKYDIVE_TEST_MODEL": "stand-in", "OPENSKYDIVE_RUN_LOGS": "off"}, []

    def part(self, name: str):
        parts = self

        class Part:
            env, requests = parts.env, parts.requests

            def __init__(self, *given: object) -> None:
                parts.done.append(f"{name} {given[0]!r}" if name == "browser" else name)

            def start(self) -> None:
                parts.done.append("film starts")

            def save(self, path: Path) -> None:
                parts.done.append(f"film saved as {path.name}")

            def say(self, step: object) -> dict:
                parts.done.append(f"said {step.words}")
                return {"words": step.words, "mode": step.mode, "faults": [], "seconds": 1.0, "said": "Zoomed."}

            def quit(self) -> int:
                parts.done.append(f"{name} quits")
                return parts.kept

            def close(self) -> None:
                parts.done.append(f"{name} closed")

        return Part


NO_BOOKMARK = "FAIL 'bookmark this page': Chrome quit with 0 bookmark(s) in its file\n"


@pytest.mark.usefixtures("interruptible")
@pytest.mark.parametrize("has_sound", (True, False))
@pytest.mark.parametrize("failed, kept, count, said, code", (
    ([], 1, 0, "", 0), (["next tab"], 1, 1, "", 1), (["next tab", "next tab", "paste"], 1, 3, "", 1),
    ([], 0, 1, NO_BOOKMARK, 1), (["paste"], 0, 2, NO_BOOKMARK, 1), (["bookmark this page"], 0, 1, NO_BOOKMARK, 1),
))
def test_the_script_opens_everything_and_closes_it_again(monkeypatch, tmp_path, capsys, failed, kept, count, said, code, has_sound):
    parts, tried, sound = Parts(kept), [], FakeSound(50, True, "" if has_sound else "reading")
    monkeypatch.setattr(instant_browser, "computer_sound", lambda platform: sound)

    def say_all(_session: object, steps: tuple, *_: object) -> list[str]:
        tried.append(steps)
        sound.now = Level(30, False)
        return list(failed)

    for name, part in (("Browser", "browser"), ("Bridge", "bridge"), ("ScriptedModel", "model"), ("Film", "film"), ("Session", "session")):
        monkeypatch.setattr(instant_browser, name, parts.part(part))
    monkeypatch.setattr(instant_browser.os, "environ", {})
    monkeypatch.setattr(instant_browser, "say_all", say_all)
    out = tmp_path / "a" / "b"
    monkeypatch.setattr(instant_browser.sys, "argv", ["x", "--out", str(out), "--chrome-flag=--no-sandbox"])
    assert instant_browser.main() == code
    assert parts.done == ["model", "film", "film starts", "browser ('--no-sandbox',)", "bridge", "session", "said reset zoom",
                          "bridge closed", "browser quits", "browser closed", "model closed", "film saved as film.gif"]
    assert instant_browser.os.environ == {**parts.env, "OPENSKYDIVE_RUN_LOGS": str(out.resolve() / "logs")} and (out / "events.jsonl").exists()
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler and signal.getsignal(signal.SIGTERM) is signal.SIG_DFL
    assert tried == [steps_here(has_sound)] and sound.now == (Level(50, True) if has_sound else Level(30, False))
    told = "" if has_sound else "no sound output (no output): the commands for it must go to the model\n"
    assert capsys.readouterr().out == (f"{told}warm-up: PASS  1 'reset zoom' (act) 1.00 s: Zoomed.\n{said}"
                                       f"{len(STEPS) - count} of {len(STEPS)} commands did what they say\n")
    assert instant_browser.main() == code  # into the same folder


def test_a_bridge_that_does_not_start_leaves_nothing_open(monkeypatch, tmp_path):
    parts = Parts()
    for name, part in (("Browser", "browser"), ("ScriptedModel", "model"), ("Film", "film")):
        monkeypatch.setattr(instant_browser, name, parts.part(part))

    def no_bridge(*given: object) -> None:
        raise OSError("no such program")

    monkeypatch.setattr(instant_browser, "Bridge", no_bridge)
    monkeypatch.setattr(instant_browser.os, "environ", {})
    with pytest.raises(OSError):
        instant_browser.run(tmp_path, ())
    assert parts.done[-3:] == ["browser closed", "model closed", "film saved as film.gif"]


def test_the_script_needs_a_folder(monkeypatch, capsys):
    monkeypatch.setattr(instant_browser.sys, "argv", ["x"])
    with pytest.raises(SystemExit) as ended:
        instant_browser.main()
    assert ended.value.code == 2 and "--out" in capsys.readouterr().err
