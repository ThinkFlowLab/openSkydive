"""How qa/linux-remote-start/typed_commands.py uses a desktop and judges the app, on a made-up one."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests import live_path  # noqa: F401 - makes qa/live importable

pytest.importorskip("websockets")  # not in every environment that runs these tests
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "qa" / "linux-remote-start"))
import typed_commands  # noqa: E402
from typed_commands import CASES  # noqa: E402

APP, BROWSER, OTHER, TERMINAL, BAR = 77, "11", "12", "13", "14"
TITLES = {BROWSER: "One - Google Chrome", OTHER: "Other - Google Chrome", TERMINAL: "a terminal", BAR: "openSkydive"}


class Desktop:
    """A window manager, Chrome and the app, as xdotool and the debugging port show them.

    ``app``: which window a typed command goes to, given the one that was active before the bar; None: to the model.
    ``shy``: the shortcut shows the bar and does not give it the keyboard."""

    def __init__(self, app, *, shy: bool = False, panel: bool = False) -> None:
        self._app, self._shy, self._height = app, shy, 210 if panel else 98
        self.active, self.last, self.minimized, self.workspace, self.bar, self.words = BROWSER, BROWSER, None, "0", False, ""
        self.pages, self.front, self.other, self.model, self.at = ["One", "Two", "Three"], 0, 900, [], None
        self.now, self.question = 0.0, False
        self.pid = APP

    # Chrome's debugging port, the model's stand-in and the clock
    requests = property(lambda self: self.model)

    def window(self) -> SimpleNamespace:
        return SimpleNamespace(front=SimpleNamespace(name=self.pages[self.front]), tabs=tuple(self.pages))

    def others(self) -> list[tuple]:
        return [("Other", self.other)]

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def activate(self, window: str) -> None:
        self.last = self.active if self.active != BAR else self.last
        self.active = window
        self.minimized = None if window == self.minimized else self.minimized

    def run(self, command: list[str], **_: object) -> SimpleNamespace:
        said = "" if command[0] == "wmctrl" else self._xdotool(*command[1:])
        return SimpleNamespace(stdout=f"{said}\n")

    def _xdotool(self, *args: str) -> str:
        match args:
            case ["search", *flags, title]:
                shown = {window: name for window, name in TITLES.items() if window != BAR or self.bar or "--onlyvisible" not in flags}
                found = [window for window, name in shown.items() if name.startswith(title.strip("^$"))]
                return "\n".join(["10", *found]) if found else ""  # 10: an older one with such a name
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
            case ["get_desktop"]:
                return self.workspace
            case ["getwindowgeometry", "--shell", _]:
                return f"WINDOW=14\nX=400\nY=300\nWIDTH=680\nHEIGHT={self._height}"
            case ["mousemove", x, y, "click", "1"]:
                self.at = int(x), int(y)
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
                self.question = False
                del self.pages[self.front]
                self.front = 0
        return ""

    def _command(self) -> None:
        target = self._app(self)
        match self.words, target:
            case _, None:
                self.model.append(self.words)
            case "zoom in", "12":
                self.other -= 90
            case "next tab", "11":
                self.front = min(self.front + 1, len(self.pages) - 1)
            case "previous tab", "11":
                self.front -= 1
            case "close this tab", "11":
                self.question = True
        if target is not None:
            self.activate(target)


def right(desktop: Desktop) -> str | None:
    gone = desktop.last == TERMINAL or desktop.last == desktop.minimized or desktop.workspace != "0"
    return None if gone else desktop.last


def tried(monkeypatch, tmp_path, desktop: Desktop) -> list[bool]:
    monkeypatch.setattr(typed_commands, "time", desktop)
    monkeypatch.setattr(typed_commands.subprocess, "run", desktop.run)
    monkeypatch.setattr(typed_commands, "ImageGrab", SimpleNamespace(grab=lambda: SimpleNamespace(convert=lambda mode: SimpleNamespace(save=lambda path: None))))
    desk = typed_commands.Desk(APP, desktop, desktop, typed_commands.window_of("^a terminal$"))
    return [typed_commands.judge(case, desk, tmp_path / "x.png")[0] for case in CASES]


@pytest.mark.parametrize("shy, panel, y", ((False, False, 325), (True, False, 325), (True, True, 368)))
def test_an_app_that_does_it_right_passes_every_case(monkeypatch, tmp_path, shy, panel, y):
    desktop = Desktop(right, shy=shy, panel=panel)
    assert tried(monkeypatch, tmp_path, desktop) == [True] * len(CASES)
    assert desktop.at == (550, y)


@pytest.mark.parametrize("app, passed", (
    (lambda desktop: None, [False, False, False, True, False, True, True, False]),  # as on Linux before: all to the model
    (lambda desktop: BROWSER, [True, True, True, False, False, False, False, True]),  # to the browser, whatever was in front
    (lambda desktop: "0", [False] * 8),  # to nobody
))
def test_an_app_that_does_it_wrong_fails(monkeypatch, tmp_path, app, passed):
    assert tried(monkeypatch, tmp_path, Desktop(app)) == passed


def test_a_window_that_does_not_come_is_named(monkeypatch):
    desktop = Desktop(right)
    monkeypatch.setattr(typed_commands, "time", desktop)
    monkeypatch.setattr(typed_commands.subprocess, "run", desktop.run)
    with pytest.raises(SystemExit, match="no window 'Paint'"):
        typed_commands.window_of("Paint")
    assert 20 <= desktop.now < 21


def test_the_app_gets_the_stand_in_and_no_key_of_the_person(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(typed_commands.subprocess, "Popen", lambda command, **given: started.append((command, given["env"])))
    monkeypatch.setenv("OPENAI_API_KEY", "the person's")
    model = SimpleNamespace(env={"OPENSKYDIVE_API_BASE": "http://127.0.0.1:1/v1"})
    typed_commands.start_app("app", model, tmp_path, tmp_path)
    (command, env), settings = started[0], json.loads((tmp_path / "settings.json").read_text())
    assert command == ["app"] and "OPENAI_API_KEY" not in env and env["OPENSKYDIVE_HOME"] == str(tmp_path)
    assert settings["customAddress"] == "http://127.0.0.1:1/v1" and settings["setupSeen"] and not settings["micOn"] and not settings["checkUpdates"]


@pytest.mark.parametrize("wrong, ended, code, told", (((), None, 0, 8), ((0, 5), None, 1, 6), ((), 1, 1, 7)))
def test_the_script_says_how_many_went_right_and_ends_what_it_started(monkeypatch, tmp_path, capsys, wrong, ended, code, told):
    closed = []

    def part(name: str) -> SimpleNamespace:
        return SimpleNamespace(pid=APP, poll=lambda: ended, **{end: lambda: closed.append(name) for end in ("terminate", "kill", "close")})

    def judge(case: object, desk: object, picture: Path) -> tuple[bool, str, str]:
        if CASES.index(case) == 5 and wrong:
            raise SystemExit("no bar")
        return CASES.index(case) not in wrong, "before", "now"

    desktop = Desktop(right)
    for name, value in (("time", desktop), ("require_test_display", lambda: None), ("ScriptedModel", lambda replies: part("model")),
                        ("Browser", lambda flags, clock: part("browser")), ("start_app", lambda *given: part("app")),
                        ("window_of", lambda title: title), ("judge", judge)):
        monkeypatch.setattr(typed_commands, name, value)
    monkeypatch.setattr(typed_commands.subprocess, "Popen", lambda command, **_: part("terminal"))
    monkeypatch.setattr(typed_commands.sys, "argv", ["x", "--app", "a", "--out", str(tmp_path / "a" / "b")])
    assert typed_commands.main() == code and typed_commands.main() == code  # into the same folder
    out = capsys.readouterr().out
    assert f"\n{told} of 8 went where they should\n" in out and out.count("FAIL  ") == 2 * (8 - told)
    assert closed == ["app", "browser", "terminal", "model"] * 2
