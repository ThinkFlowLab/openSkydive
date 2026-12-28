import json
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from tests import live_path  # noqa: F401 - makes qa/live importable

pytest.importorskip("websockets")  # not in every environment that runs these tests
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "qa" / "linux-remote-start"))
import typed_commands  # noqa: E402

APP, BROWSER, OTHER, TERMINAL, BAR = 77, "11", "12", "13", "14"
TITLES = {OTHER: "Other - Google Chrome", TERMINAL: "a terminal", BAR: "openSkydive"}
EVERY_CASE = typed_commands.CASES + typed_commands.IN_SAFE_MODE

class Desktop:
    def __init__(self, app: Callable[["Desktop"], str | None], *, shy: bool, height: int, loses: bool) -> None:
        self._app, self._shy, self._height, self._loses, self.clicks = app, shy, height, loses, 0
        self.active, self.last, self.minimized, self.workspace, self.bar, self.words = BROWSER, BROWSER, None, "0", False, ""
        self.pages, self.front, self.other, self.model, self.at = ["One", "Two", "Three"], 0, 900, [], None
        self.now, self.question = 0.0, False
        self.guard_checks, self.safe = 0, False

    def starts(self, *, safe: bool) -> None:
        """A new app: its bar is not open yet. The browser stays as the last one left it."""
        self.safe, self.bar = safe, False
        self.active = self.last if self.active == BAR else self.active

    def titles(self) -> dict[str, str]:
        return {BROWSER: f"{self.shown_id()} - Google Chrome", **TITLES}  # Chrome names the page in front

    def close_tab(self) -> None:
        self.question = False
        del self.pages[self.front]
        self.front = min(self.front, len(self.pages) - 1)  # Chrome shows the page to the right

    def shown_id(self) -> str:
        return self.pages[self.front]

    signal = property(lambda self: "confirm" if self.question else "done")
    requests = property(lambda self: [words for words, at in self.model if at <= self.now])  # the driver starts first

    def window(self) -> SimpleNamespace:
        assert self.minimized is None and self.workspace == "0"
        return SimpleNamespace(front=SimpleNamespace(name=self.pages[self.front], width=1000), tabs=tuple(self.pages))

    def others(self) -> list[tuple]:
        return [("Other", self.other)]

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        if seconds == typed_commands.STAYS_FOR_S:
            self.guard_checks += 1
        self.now += seconds

    def activate(self, window: str) -> None:
        self.last = self.active if self.active != BAR else self.last
        self.active = window
        self.minimized = None if window == self.minimized else self.minimized

    def run(self, command: list[str], **given: object) -> SimpleNamespace:
        assert given["check"] if command[0] == "wmctrl" else given["capture_output"] and given["text"]
        said = "" if command[0] == "wmctrl" else self._xdotool(*command[1:])
        return SimpleNamespace(stdout=f"{said}\n")

    def _xdotool(self, *args: str) -> str:
        match args:
            case ["search", *flags, title]:
                shown = {window: name for window, name in self.titles().items() if window != BAR or self.bar or "--onlyvisible" not in flags}
                found = [window for window, name in shown.items() if name.startswith(title.strip("^$"))]
                return "\n".join(["9", "10", *found]) if found else ""  # older ones with such a name
            case ["getactivewindow", "getwindowpid"]:
                return str(APP if self.active == BAR else 1)
            case ["getactivewindow"]:
                return self.active
            case ["windowactivate", "--sync", window]:
                self.activate(window)
            case ["windowminimize", window]:
                self.minimized = window
            case ["set_desktop", number]:
                self.workspace = number
                if number == "1" and self._loses:
                    self.active, self.last = "0", self.active if self.active != BAR else self.last
            case ["get_desktop"]:
                return self.workspace
            case ["getwindowgeometry", "--shell", "14"]:
                return f"WINDOW=14\nX=400\nY=300\nWIDTH=680\nHEIGHT={self._height}"
            case ["mousemove", x, y, "click", "1"]:
                self.at, self.clicks = (int(x), int(y)), self.clicks + 1
                self.activate(BAR)
            case ["key", "ctrl+shift+space"]:
                self.bar = not self.bar
                if not self._shy:
                    self.activate(BAR)
            case ["type", "--delay", "30", words]:
                self.words = words
            case ["key", "Return"] if self.active == BAR:
                self._command()
            case ["key", "ctrl+Return"] if self.active == BAR and self.question:
                self.close_tab()
        return ""

    def _command(self) -> None:
        target = self._app(self)
        match self.words, target:
            case _, None:
                self.model.append((self.words, self.now + 8))
            case "zoom in", "12":
                self.other -= 90
            case "next tab", "11":
                self.front = min(self.front + 1, len(self.pages) - 1)
            case "previous tab", "11":
                self.front -= 1
            case "close this tab", "11" if self.safe:
                self.question = True
            case "close this tab", "11":
                self.close_tab()
        if target is not None:
            self.activate(target)

def right(desktop: Desktop) -> str | None:
    gone = desktop.last == TERMINAL or desktop.last == desktop.minimized or desktop.workspace != "0"
    return None if gone else desktop.last

def tried(monkeypatch, tmp_path, desktop: Desktop) -> list[bool]:
    monkeypatch.setattr(typed_commands, "time", desktop)
    monkeypatch.setattr(typed_commands.subprocess, "run", desktop.run)
    monkeypatch.setattr(typed_commands, "ImageGrab", Mock())
    async def messages():
        yield {"type": "thinking"}
        if desktop.signal == "timeout":
            raise TimeoutError
        if desktop.signal:
            yield {"type": desktop.signal}

    link = SimpleNamespace(messages=messages, close=AsyncMock())
    monkeypatch.setattr(typed_commands.AppLink, "open", AsyncMock(return_value=link))
    monkeypatch.setattr(typed_commands, "read_endpoint", str)
    passed, windows = [], {"terminal": TERMINAL, "other": OTHER, "browser": BROWSER}
    for safe, cases in ((False, typed_commands.CASES), (True, typed_commands.IN_SAFE_MODE)):
        desktop.starts(safe=safe)
        desk = typed_commands.Desk(APP, desktop, desktop, windows, tmp_path / "mcp.json")
        passed += [typed_commands.judge(case, desk, tmp_path / "x.png")[0] for case in cases]
    return passed

@pytest.mark.parametrize("shy, height, loses, y, clicks", (
    (False, 98, False, 325, 8), (False, 98, True, 325, 9), (True, 129, False, 325, 10), (True, 130, False, 368, 10)))
def test_an_app_that_does_it_right_passes_every_case(monkeypatch, tmp_path, shy, height, loses, y, clicks):
    desktop = Desktop(right, shy=shy, height=height, loses=loses)
    assert tried(monkeypatch, tmp_path, desktop) == [True] * len(EVERY_CASE)
    assert desktop.guard_checks == 3
    assert (desktop.at, desktop.clicks) == ((550, y), clicks)

@pytest.mark.parametrize("app, passed", (
    (lambda desktop: None, [False, False, False, True, False, True, True, False, False]),
    (lambda desktop: BROWSER, [True, True, True, False, False, False, False, True, True]),  # to the browser, whatever was in front
    (lambda desktop: "0", [False] * 9),  # to nobody
))
def test_an_app_that_does_it_wrong_fails(monkeypatch, tmp_path, app, passed):
    assert tried(monkeypatch, tmp_path, Desktop(app, shy=False, height=98, loses=False)) == passed

def test_fallback_requires_a_request_and_an_unchanged_browser():
    before = typed_commands.Seen("One", ("One", "Two"), "One", 1000, (), 1)
    assert not typed_commands.went_to_the_model(before, before)
    assert not typed_commands.went_to_the_model(before, typed_commands.Seen("Two", before.tabs, "Two", 1000, (), 2))

@pytest.mark.parametrize("given", (["--app", "a"], ["--out", "b"]))
def test_both_paths_must_be_given(monkeypatch, given):
    monkeypatch.setattr(typed_commands.sys, "argv", ["x", *given])
    monkeypatch.setattr(typed_commands, "require_test_display", lambda: pytest.fail("it began"))
    with pytest.raises(SystemExit, match="2"):
        typed_commands.main()

def test_a_window_that_does_not_come_is_named(monkeypatch):
    desktop = Desktop(right, shy=False, height=98, loses=False)
    monkeypatch.setattr(typed_commands, "time", desktop)
    monkeypatch.setattr(typed_commands.subprocess, "run", desktop.run)
    with pytest.raises(SystemExit, match="no window 'Paint'"):
        typed_commands.window_of("Paint")
    assert 20 <= desktop.now < 21

@pytest.mark.parametrize("safe", [False, True])
def test_the_app_gets_the_stand_in_and_no_key_of_the_person(monkeypatch, tmp_path, safe):
    started = []
    monkeypatch.setattr(typed_commands.subprocess, "Popen", lambda command, **given: started.append((command, given["env"])))
    monkeypatch.setenv("OPENAI_API_KEY", "the person's")
    model = SimpleNamespace(env={"OPENSKYDIVE_API_BASE": "http://127.0.0.1:1/v1"})
    typed_commands.start_app("app", model, tmp_path, tmp_path, safe)
    (command, env), settings = started[0], json.loads((tmp_path / "settings.json").read_text())
    assert settings["confirmRisky"] is safe
    assert settings["mcpEnabled"] and env["OPENSKYDIVE_MCP_FILE"] == str(tmp_path / "mcp.json")
    assert command == ["app"] and "OPENAI_API_KEY" not in env and env["OPENSKYDIVE_HOME"] == str(tmp_path)
    assert settings["customAddress"] == "http://127.0.0.1:1/v1" and settings["setupSeen"] and not settings["micOn"] and not settings["checkUpdates"]

@pytest.mark.parametrize("wrong, ended, code, told", (((), None, 0, 9), ((0, 5), None, 1, 7), ((8,), None, 1, 8), ((), 1, 1, 7)))
def test_the_script_says_how_many_went_right_and_ends_what_it_started(monkeypatch, tmp_path, capsys, wrong, ended, code, told):
    closed, pictures, modes, browsers = [], [], [], []

    def part(name: str) -> SimpleNamespace:
        return SimpleNamespace(pid=APP, poll=lambda: ended, wait=lambda timeout: None, **{end: lambda: closed.append(name) for end in ("terminate", "kill", "close")})

    def judge(case: object, desk: object, picture: Path) -> tuple[bool, str, str]:
        pictures.append(picture.name)
        browsers.append(desk.browser)
        desktop.front = 2  # the cases leave another page in front than the one the window was found by
        if EVERY_CASE.index(case) == 5 and 5 in wrong:
            raise SystemExit("no bar")
        return EVERY_CASE.index(case) not in wrong, "before", "now"

    def browser(flags: object, clock: object) -> SimpleNamespace:
        desktop.front = 0
        return part("browser")

    def start_app(*given: object) -> SimpleNamespace:
        modes.append(given[-1])
        return part("app")

    desktop = Desktop(right, shy=False, height=98, loses=False)
    monkeypatch.setattr(typed_commands.subprocess, "run", desktop.run)
    for name, value in (("time", desktop), ("require_test_display", lambda: None), ("ScriptedModel", lambda replies: part("model")),
                        ("Browser", browser), ("start_app", start_app), ("judge", judge)):
        monkeypatch.setattr(typed_commands, name, value)
    monkeypatch.setattr(typed_commands.subprocess, "Popen", lambda command, **_: part("terminal"))
    monkeypatch.setattr(typed_commands.sys, "argv", ["x", "--app", "a", "--out", str(tmp_path / "a" / "b")])
    assert typed_commands.main() == code and typed_commands.main() == code  # into the same folder
    out = capsys.readouterr().out
    assert f"\n{told} of 9 went where they should\n" in out and out.count("FAIL  ") == 2 * (9 - told)
    assert pictures == [f"{number}.png" for number in range(1, 10)] * 2 and closed == ["app", "app", "browser", "terminal", "model"] * 2
    assert modes == [False, True] * 2 and browsers == [BROWSER] * 18

@pytest.mark.parametrize("start, finish", [(1.0, 1.0), (0.5, 1.0), (0.5, 2.0)])
def test_a_late_observation_cannot_verify_a_command(monkeypatch, start, finish):
    moments = iter([0.0, start, finish])
    monkeypatch.setattr(typed_commands.time, "monotonic", lambda: next(moments))
    observe = Mock(return_value=True)
    assert not typed_commands.until(observe, 1) and observe.called == (start < 1)

@pytest.mark.parametrize("event, closes", [("confirm", True), ("timeout", True), ("done", True), (None, True), ("done", False)])
def test_closing_without_asking_cannot_pass_in_safe_mode(monkeypatch, tmp_path, event, closes):
    class NoQuestion(Desktop):
        signal = event

        def _command(self) -> None:
            super()._command()
            if closes and self.question:
                self.close_tab()

    desktop = NoQuestion(right, shy=False, height=98, loses=False)
    assert tried(monkeypatch, tmp_path, desktop)[-2:] == [True, False]
    assert len(desktop.pages) == (1 if closes else 2)

def test_asking_before_closing_cannot_pass_in_normal_mode(monkeypatch, tmp_path):
    class Asks(Desktop):
        def _command(self) -> None:
            mode, self.safe = self.safe, True
            super()._command()
            self.safe = mode

    desktop = Asks(right, shy=False, height=98, loses=False)
    assert tried(monkeypatch, tmp_path, desktop)[-2:] == [False, True]
    assert len(desktop.pages) == 2  # only the one closed after the yes in Safe mode

def test_a_late_tab_change_fails(monkeypatch, tmp_path):
    desk = Mock()
    desk.seen.side_effect = [typed_commands.Seen(page, ("One", "Two", "Three"), page, 1000, (), 0) for page in ("One", "Two")]
    case = typed_commands.Case("late", lambda _: None, typed_commands.CASES[0].right)
    monkeypatch.setattr(typed_commands, "until", lambda check, seconds: False)
    monkeypatch.setattr(typed_commands, "ImageGrab", Mock())
    assert not typed_commands.judge(case, desk, tmp_path / "late.png")[0]
    desk.back.assert_called_once()

def test_only_the_requested_change_can_pass():
    before = typed_commands.Seen("Two", ("A", "B", "C"), "B", 900, (("Other", 700),), 0)
    closed = replace(before, tabs=("A", "C"), front="Three", active="C")
    zoomed = replace(before, others=(("Other", 600),))
    assert not typed_commands.closed_front(before, replace(closed, tabs=("B", "C")))
    assert not typed_commands.closed_front(before, replace(closed, others=zoomed.others))
    assert not typed_commands.only_the_other_zoomed(before, replace(zoomed, tabs=("A", "B")))
    assert not typed_commands.only_the_other_zoomed(before, replace(zoomed, width=800))
    assert not typed_commands.only_the_other_zoomed(before, replace(zoomed, others=()))
    assert not typed_commands.only_the_other_zoomed(replace(before, others=()), zoomed)

def test_a_window_that_was_found_counts_when_the_next_search_misses_it(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = iter(["", "5\n7"])
    monkeypatch.setattr(typed_commands, "xdotool", lambda *args: next(answers, ""))
    assert typed_commands.window_of("^a terminal$") == "7"
