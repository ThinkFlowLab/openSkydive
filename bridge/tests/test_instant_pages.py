"""How qa/live/instant_pages.py opens and asks its Chrome, with a made-up Chrome and debugging port."""

import http
import json
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

pytest.importorskip("websockets")  # not in every environment that runs these tests
from websockets.datastructures import Headers  # noqa: E402
from websockets.exceptions import ConnectionClosedOK, WebSocketException  # noqa: E402
from websockets.http11 import Response  # noqa: E402
from websockets.sync.server import serve  # noqa: E402

from tests import live_path  # noqa: E402, F401 - makes qa/live importable
import instant_browser  # noqa: E402
import instant_pages  # noqa: E402
from openskydive_bridge import instant  # noqa: E402
from openskydive_bridge.runs_commands import Apps  # noqa: E402
from instant_commands import SIDEWAYS, STEPS, Tab, Window, scrolling  # noqa: E402
from instant_live import Clock  # noqa: E402
from instant_pages import DevTools, bookmarks_in, page, port_in, titles_in, window_in  # noqa: E402

LOOK = {"shown": True, "title": "One", "width": 900, "scroll": 5, "bottom": 4000, "loaded": 1.5, "ready": True, "focused": True, "text": "abc",
        "values": "5,50", "view": 600, "pressed": [], "ticked": [], "side": 0,
        "active": "BODY", "texts": []}


COUNT = len(STEPS) + len(scrolling(sys.platform))


def look(id: str, window: int, **changed) -> dict:
    return {**LOOK, "id": id, "window": window, **changed}


def test_the_window_under_test_is_the_one_that_is_not_another():
    looks = [look("b", 2), look("a", 2, shown=False), look("z", 1)]
    assert window_in(looks, {1}) == Window(("a", "b"), Tab("One", 900, 5, 4000, 1.5, "abc", True, "5,50", 600, active="BODY"))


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


def test_only_the_third_page_has_a_field_and_the_second_the_controls():
    assert [name for name in instant_pages.COLOURS if "<select" in page(name)] == ["Two"] and "%" + "%" not in page("Two")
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
        body = json.dumps([{"type": kind, "id": kind[0] + path, "title": path, "url": f"http://127.0.0.1/{path}", "webSocketDebuggerUrl": f"{at}/{path}"}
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


@pytest.mark.parametrize("shown", (True, False))
def test_a_start_page_that_opera_keeps_hidden_is_no_tab(monkeypatch, shown):
    opera = DevTools(4711)
    monkeypatch.setattr(opera, "targets", lambda: [{"id": "s", "url": "chrome://startpage/"}, {"id": "one", "url": "http://127.0.0.1/One"}])
    answers = {"Runtime.evaluate": {"result": {"value": json.dumps({**LOOK, "shown": shown})}}, "Browser.getWindowForTarget": {"windowId": 7}}
    monkeypatch.setattr(opera, "ask", lambda target, method, params: answers[method])
    assert [each["id"] for each in opera.looks()] == (["s", "one"] if shown else ["one"])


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
        if method == "Runtime.evaluate":
            return {"result": {"value": True}}
        if method == "Browser.getWindowForTarget":
            return {"windowId": target["window"]}
        if method == "Page.close":
            if self._never == "close":
                raise WebSocketException("connection failed")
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
    monkeypatch.setattr(instant_pages, "platform", "win32")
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


@pytest.mark.parametrize("stuck", [False, True])
def test_popup_cleanup_waits_for_the_two_mac_windows(monkeypatch, stuck):
    browser, at = opened(monkeypatch, FakeChrome())
    monkeypatch.setattr(instant_pages, "platform", "darwin")
    windows = iter([None, (3, ()), (2, (True, False, True)), (2, ())])

    def observe(pid):
        counts = next(windows, None) if not stuck else None
        return ("Chrome", 2, "One", *counts) if counts else None

    monkeypatch.setattr(instant, "_mac_front_window", observe)
    start = at[0]
    try:
        if stuck:
            with pytest.raises(SystemExit, match="The browser.*popup"):
                browser.back_to_the_page(())
            assert at[0] - start == instant_pages.OPENS_WITHIN_S
        else:
            browser.back_to_the_page(())
            assert list(windows) == []
    finally:
        browser.close()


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
    browser.back_to_the_page(())
    click = {"x": 5, "y": 5, "button": "left", "clickCount": 1}
    assert chrome.asked[2:] == [("Before", "Page.bringToFront", {}),
                                ("Before", "Input.dispatchMouseEvent", {"type": "mousePressed", **click}),
                                ("Before", "Input.dispatchMouseEvent", {"type": "mouseReleased", **click})]
    browser.give_the_keyboard("check box")
    assert chrome.asked[5:] == [("Before", "Runtime.evaluate", {"expression": 'give("check box")'})]
    browser.close_others()
    assert browser.others() == [] and browser.window().tabs == ("Before", "Three", "Two")
    with urllib.request.urlopen(second[-1]) as answer:
        assert "<title>Three</title>" in answer.read().decode() and answer.headers["Cache-Control"] == "no-store"
    with pytest.raises(urllib.error.HTTPError, match="404"):
        urllib.request.urlopen(second[-1] + "x")
    browser.close()
    assert chrome.killed == 11 and not chrome.profile.exists()


@pytest.mark.parametrize("initially_unreadable", [True, False])
def test_an_unreadable_tab_is_still_open(monkeypatch, initially_unreadable: bool) -> None:
    chrome = FakeChrome(never="close")
    browser, _ = opened(monkeypatch, chrome)
    looks = chrome.looks

    def incomplete() -> list[dict]:
        if initially_unreadable or any(method == "Page.close" for _, method, _ in chrome.asked):
            return [row for row in looks() if row["title"] != "Other"]
        return looks()

    monkeypatch.setattr(chrome, "looks", incomplete)
    try:
        with pytest.raises(SystemExit, match="the other window did not close"):
            browser.close_others()
    finally:
        browser.close()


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
    ("port", "The browser opened no debugging port"), ("window 1", "the first window did not open"),
    ("window 2", "the pages ['Before', 'Three', 'Two'] did not open"), ("front", "did not come to the front"),
))
def test_what_does_not_open_ends_the_run_and_chrome(monkeypatch, never, said):
    with pytest.raises(SystemExit) as ended:
        opened(monkeypatch, FakeChrome(never=never))
    assert said in str(ended.value) and "within 25 s" in str(ended.value)


class Parts:
    """Stands for the bridge, the model, the browser and the film in ``instant_browser.run``."""

    def __init__(self, kept: int = 1) -> None:
        self.done: list[str] = []
        self.bridge_env: dict[str, str] = {}
        self.kept = kept  # bookmarks in Chrome's file once it quit
        self.env, self.requests = {"OPENSKYDIVE_TEST_MODEL": "stand-in", "OPENSKYDIVE_RUN_LOGS": "off"}, []

    def part(self, name: str):
        parts = self

        class Part:
            env, requests = parts.env, parts.requests

            def __init__(self, *given: object, **named: object) -> None:
                if name == "bridge":
                    parts.bridge_env = dict(instant_browser.os.environ)
                parts.done.append(f"{name} {given[0]!r}" if name == "browser" else f"{name} {named['closes_small_windows']}" if name == "session" else name)

            def start(self) -> None:
                parts.done.append("film starts")

            def save(self, path: Path) -> None:
                parts.done.append(f"film saved as {path.name}")

            def say(self, step: object) -> dict:
                parts.done.append(f"said {step.words}")
                return {"words": step.words, "keyboard_in": "", "mode": step.mode, "faults": [], "seconds": 1.0, "said": "Zoomed."}

            def quit(self) -> int:
                parts.done.append(f"{name} quits")
                return parts.kept

            def close(self) -> None:
                parts.done.append(f"{name} closed")

        return Part


NO_BOOKMARK = "FAIL 'bookmark this page': The browser quit with 0 bookmark(s) in its file\n"


@pytest.mark.parametrize("failed, kept, count, said, code", (
    ([], 1, 0, "", 0), (["next tab"], 1, 1, "", 1), (["next tab", "next tab", "paste"], 1, 3, "", 1),
    ([], 0, 1, NO_BOOKMARK, 1), (["paste"], 0, 2, NO_BOOKMARK, 1), (["bookmark this page"], 0, 1, NO_BOOKMARK, 1),
))
@pytest.mark.parametrize("platform, closes", (("win32", False), ("darwin", True), ("linux", True)))
def test_the_script_opens_everything_and_closes_it_again(monkeypatch, tmp_path, capsys, failed, kept, count, said, code, platform, closes):
    parts = Parts(kept)
    monkeypatch.setattr(instant_browser, "report_selectors", lambda: pytest.fail("diagnosed a regular run"))
    monkeypatch.setattr(instant_browser.sys, "platform", platform)
    for name, part in (("Browser", "browser"), ("Bridge", "bridge"), ("ScriptedModel", "model"), ("Film", "film"), ("Session", "session")):
        monkeypatch.setattr(instant_browser, name, parts.part(part))
    monkeypatch.setattr(instant_browser.os, "environ", {})
    monkeypatch.setattr(instant_browser, "say_all", lambda *given: list(failed))
    out = tmp_path / "a" / "b"
    monkeypatch.setattr(instant_browser.sys, "argv", ["x", "--out", str(out), "--chrome-flag=--no-sandbox"])
    assert instant_browser.main() == code
    assert parts.done == ["model", "film", "film starts", "browser ('--no-sandbox',)", "bridge", f"session {closes}", "said reset zoom",
                          "browser quits", "bridge closed", "browser closed", "model closed", "film saved as film.gif"]
    assert parts.bridge_env == {**parts.env, "OPENSKYDIVE_RUN_LOGS": str(out.resolve() / "logs"), "OPENSKYDIVE_WEATHER": "met.no"}
    assert instant_browser.os.environ == {} and (out / "events.jsonl").exists()
    total = len(STEPS) + len(SIDEWAYS) + 2 if platform == "linux" else COUNT
    assert capsys.readouterr().out == f"warm-up: PASS  1 'reset zoom' (act) 1.00 s: Zoomed.\n{said}{total - count} of {total} commands did what they say\n"
    assert instant_browser.main() == code  # into the same folder


def test_a_bridge_that_does_not_start_leaves_nothing_open(monkeypatch, tmp_path):
    parts = Parts()
    for name, part in (("Browser", "browser"), ("ScriptedModel", "model"), ("Film", "film")):
        monkeypatch.setattr(instant_browser, name, parts.part(part))

    def no_bridge(*given: object) -> None:
        raise OSError("no such program")

    monkeypatch.setattr(instant_browser, "Bridge", no_bridge)
    monkeypatch.setattr(instant_browser.os, "environ", {"OPENSKYDIVE_WEATHER": "off"})
    with pytest.raises(OSError):
        instant_browser.run(tmp_path, ())
    assert instant_browser.os.environ == {"OPENSKYDIVE_WEATHER": "off"}
    assert parts.done[-3:] == ["browser closed", "model closed", "film saved as film.gif"]


def test_the_script_needs_a_folder(monkeypatch, capsys):
    monkeypatch.setattr(instant_browser.sys, "argv", ["x"])
    with pytest.raises(SystemExit) as ended:
        instant_browser.main()
    assert ended.value.code == 2 and "--out" in capsys.readouterr().err

@pytest.mark.parametrize("reply", [{"exceptionDetails": {"text": "Uncaught"}}, {"result": {"value": False}}, {}])
def test_scroll_setup_requires_focus(monkeypatch: pytest.MonkeyPatch, reply: dict[str, object]) -> None:
    chrome = FakeChrome()
    browser, _ = opened(monkeypatch, chrome)
    try:
        monkeypatch.setattr(chrome, "ask", lambda *args: reply)
        with pytest.raises(RuntimeError, match="slider"):
            browser.give_the_keyboard("slider")
    finally:
        browser.close()


def test_mac_popup_closes_while_the_capture_indicator_remains(monkeypatch: pytest.MonkeyPatch) -> None:
    browser, _ = opened(monkeypatch, FakeChrome())
    monkeypatch.setattr(instant_pages, "platform", "darwin")
    badge = (False, True, True)
    rows = iter([badge, (False, False, True, True), (True, False, True), badge])
    monkeypatch.setattr(instant, "_mac_front_window", lambda pid: ("Chrome", 2, "One", 2, next(rows)))
    try:
        browser.back_to_the_page(browser.extra_rows())
        assert list(rows) == []
    finally:
        browser.close()


INSTALLED = [("edge", "Microsoft/Edge/Application/msedge.exe"), ("brave", "brave-browser"), ("opera", "Programs/Opera/opera.exe"), ("opera", "Opera/opera.exe")]


@pytest.fixture
def own_computer(monkeypatch, tmp_path):
    for name in ("PATH", "ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setattr(instant_pages, "PROGRAMS", {name: tuple(place for place in places if not place.startswith("/Applications"))
                                                    for name, places in instant_pages.PROGRAMS.items()})
    return tmp_path


@pytest.mark.parametrize(("name", "place"), INSTALLED)
def test_selected_browser_is_the_one_that_opens(monkeypatch, own_computer, name, place):
    program = own_computer / (f"{place}.exe" if sys.platform == "win32" and "." not in place else place)
    program.parent.mkdir(parents=True, exist_ok=True)
    program.touch(mode=0o755)
    monkeypatch.setenv("OPENSKYDIVE_TEST_BROWSER", name)
    assert Path(instant_pages._test_browser()) == program


def test_both_windows_use_the_same_isolated_profile(monkeypatch):
    chrome = FakeChrome()
    browser, _ = opened(monkeypatch, chrome)
    try:
        assert len(chrome.starts) == 2 and all(f"--user-data-dir={chrome.profile}" in command for command in chrome.starts)
    finally:
        browser.close()


@pytest.mark.parametrize(("name", "place"), INSTALLED)
def test_missing_browser_stops_before_opening_a_different_browser(monkeypatch, own_computer, name, place):
    monkeypatch.setenv("OPENSKYDIVE_TEST_BROWSER", name)
    chrome = FakeChrome()
    with pytest.raises(FileNotFoundError, match=Path(place).name):
        opened(monkeypatch, chrome)
    assert not chrome.starts


@pytest.mark.parametrize("reply,visible", [("Three - Microsoft Edge\r\n", True), ("", False), ("Other - Microsoft Edge", False),
                                              ("Three and 2 more pages - Profile 1 - Microsoft Edge", True), ("Other and 2 more pages - Edge", False),
                                              ("Three and 1 more page - Edge", True), ("Three and more pages - Edge", False),
                                              ("Three more - Microsoft Edge", False), ("Three\nOther", False)])
def test_edge_panel_probe_uses_the_test_browser_process(monkeypatch, reply: str, visible: bool) -> None:
    chrome = FakeChrome()
    browser, _ = opened(monkeypatch, chrome)

    def probe(args: list[str], **options: object) -> subprocess.CompletedProcess[str]:
        assert args[-2:] == [str(chrome.pid), "Downloads"]
        assert Path(args[-3]).is_file()
        assert options == {"capture_output": True, "text": True, "check": True, "timeout": 5.0}
        return subprocess.CompletedProcess(args, 0, stdout=reply)
    try:
        monkeypatch.setattr(subprocess, "run", probe)
        assert browser.panel_visible("Downloads", "Three") is visible
    finally:
        browser.close()


def test_linux_browser_diagnosis_reports_only_name_matches(monkeypatch, capsys) -> None:
    monkeypatch.setattr(instant_browser, "_linux_target_reader", lambda: lambda: instant.Target(
        "brave", 5, "Private title", program="Brave-browser"))
    monkeypatch.setattr(instant_browser, "LinuxApps", lambda: lambda: Apps(
        others=frozenset({"brave-browser", "brave", "private title"})))
    instant_browser.report_selectors()
    assert capsys.readouterr().out == "Browser match: process=True class=True spaced=False\n"


@pytest.mark.parametrize("reader", [None, lambda: None, lambda: instant.Target("brave", 5, "Private title")])
def test_browser_diagnosis_without_a_window_class(monkeypatch, capsys, reader) -> None:
    monkeypatch.setattr(instant_browser, "_linux_target_reader", lambda: reader)
    instant_browser.report_selectors()
    assert capsys.readouterr().out == "Browser match: no window class\n"
