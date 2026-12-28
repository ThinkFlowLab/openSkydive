from collections.abc import Callable
from unittest.mock import Mock

import pytest

from openskydive_bridge import instant, linux_window, window_size, x11
from tests.test_local_answers import Told

EDITOR, NOTES, BAR, ROOT = 21, 22, 23, 1
VERT, HORZ, FULL, HIDDEN = (f"_NET_WM_STATE_{name}" for name in ("MAXIMIZED_VERT", "MAXIMIZED_HORZ", "FULLSCREEN", "HIDDEN"))
EVERY_ACTION = [f"_NET_WM_ACTION_{name}" for name in ("MAXIMIZE_VERT", "MAXIMIZE_HORZ", "FULLSCREEN", "MINIMIZE")]


class Manager:
    """An X server with a window manager. Its windows are listed from back to front."""

    root = ROOT

    def __init__(self) -> None:
        self.names: list[str] = [""]
        self.states: dict[int, set[str]] = {EDITOR: set(), NOTES: set()}
        self.of: dict[int, dict[str, list]] = {
            ROOT: {"_NET_ACTIVE_WINDOW": [EDITOR], "_NET_CLIENT_LIST_STACKING": [NOTES, EDITOR], "_NET_CURRENT_DESKTOP": [0]},
            EDITOR: self.window(501), NOTES: self.window(502)}
        self.asked: list[tuple[int, str]] = []
        self.obeys = True
        self.opened = 0
        self.before_ask: Callable[[], None] = lambda: None

    def window(self, pid: int) -> dict[str, list]:
        return {"_NET_WM_PID": [pid], "_NET_WM_DESKTOP": [0], "_NET_WM_WINDOW_TYPE": self.atoms("_NET_WM_WINDOW_TYPE_NORMAL"),
                "_NET_WM_ALLOWED_ACTIONS": self.atoms(*EVERY_ACTION), "WM_CLASS": ["editor", "Editor"]}

    def atom(self, name: str) -> int:
        if name not in self.names:
            self.names.append(name)
        return self.names.index(name)

    def atoms(self, *names: str) -> list[int]:
        return [self.atom(name) for name in names]

    def cardinals(self, window: int, name: str) -> list[int] | None:
        return self.atoms(*sorted(self.states[window])) if name == "_NET_WM_STATE" else self.of[window].get(name)

    def texts(self, window: int, name: str) -> list[str]:
        return self.of[window].get(name, [])

    def text(self, window: int, name: str) -> str | None:
        return next(iter(self.texts(window, name)), None)

    def wait_for_switch(self, window: int, seconds: float) -> bool:
        return False

    def close(self) -> None:
        self.opened -= 1

    def ask(self, window: int, message: str, values: tuple[int, ...]) -> None:
        self.asked.append((window, message))
        if not self.obeys:
            return
        match message:
            case "_NET_WM_STATE":
                on, first, second, source = values
                assert source == 2
                change = {self.names[atom] for atom in (first, second) if atom}
                self.states[window] = self.states[window] | change if on else self.states[window] - change
            case "WM_CHANGE_STATE":
                assert values == (3,)
                self.states[window].add(HIDDEN)
            case "_NET_ACTIVE_WINDOW":
                assert values == (2,)
                self.of[ROOT]["_NET_ACTIVE_WINDOW"] = [window]
                self.of[ROOT]["_NET_CLIENT_LIST_STACKING"].sort(key=lambda each: each == window)


@pytest.fixture
def manager(monkeypatch: pytest.MonkeyPatch) -> Manager:
    manager = Manager()

    def opened() -> Manager:
        manager.opened += 1
        return manager

    monkeypatch.setattr(x11, "open_display", opened)
    monkeypatch.setattr(x11, "session_problem", lambda: None)
    monkeypatch.setattr(instant, "_linux_program", {501: "editor", 502: "notes", 503: "openskydive"}.get)
    monkeypatch.setattr(linux_window, "settled", lambda look: look())
    return manager


async def asks(*words: str, app: str | None = "editor") -> Told:
    trial = Told()
    trial.session.use_window_size(window_size.for_platform("linux"))
    trial.session._instant_target = lambda: app and instant.Target(app, EDITOR, "Notes", x11_pid=501)
    return await trial.says(*words)


@pytest.mark.asyncio
@pytest.mark.parametrize("words,before,after,said", [
    ("maximize", set(), {VERT, HORZ}, "Maximized the window."), ("最大化", {VERT}, {VERT, HORZ}, "已最大化窗口。"),
    ("restore this window", {VERT, HORZ}, set(), "Restored the window."),
    ("full screen", {VERT, HORZ}, {VERT, HORZ, FULL}, "The window is full screen."), ("全屏", set(), {FULL}, "窗口已全屏显示。"),
    ("exit full screen", {FULL, VERT}, {VERT}, "Left full screen."), ("退出全屏", {FULL}, set(), "已退出全屏。"),
    ("minimize", set(), {HIDDEN}, "Minimized the window."),
    ("maximize", {VERT, HORZ}, {VERT, HORZ}, "The window is already maximized."),
])
async def test_the_window_manager_sizes_the_window(manager: Manager, words: str, before: set, after: set, said: str) -> None:
    manager.states[EDITOR] = set(before)
    trial = await asks(words)
    assert trial.said == [said] and not trial.planner.queries
    assert manager.states == {EDITOR: after, NOTES: set()} and manager.opened == 0
    assert len(manager.asked) == int(before != after)


@pytest.mark.asyncio
@pytest.mark.parametrize("app", ("Google Chrome", "chrome", "chromium-browse", "Firefox", "firefox-esr", "firefox.real", "vivaldi-bin", "opera", "brave", "msedge",
                                 "zen-bin", "librewolf", "epiphany", "floorp", "midori", None))
@pytest.mark.parametrize("words", ("exit full screen", "退出全屏"))
async def test_the_model_leaves_full_screen_where_a_video_can_be_what_is_full_screen(manager: Manager, words: str, app: str | None) -> None:
    manager.states[EDITOR] = {FULL}
    trial = await asks(words, app=app)
    assert len(trial.planner.queries) == 1 and not manager.asked and manager.states[EDITOR] == {FULL}


@pytest.mark.asyncio
async def test_the_window_class_tells_a_browser_too(manager: Manager) -> None:
    manager.states[EDITOR] = {FULL}
    trial = Told()
    trial.session.use_window_size(window_size.for_platform("linux"))
    trial.session._instant_target = lambda: instant.Target("wrapper", EDITOR, "Notes", x11_pid=501, program="Navigator")
    await trial.says("exit full screen")
    assert len(trial.planner.queries) == 1 and not manager.asked


@pytest.mark.asyncio
async def test_the_model_leaves_full_screen_when_the_window_cannot_be_read(manager: Manager) -> None:
    manager.states[EDITOR] = {FULL}
    trial = Told()
    trial.session.use_window_size(window_size.for_platform("linux"))
    trial.session._instant_target = Mock(side_effect=OSError("the display is gone"))
    await trial.says("exit full screen")
    assert len(trial.planner.queries) == 1 and not manager.asked


@pytest.mark.asyncio
async def test_the_next_window_and_back(manager: Manager) -> None:
    trial = await asks("next window", "下一个窗口")
    assert manager.asked == [(NOTES, "_NET_ACTIVE_WINDOW"), (EDITOR, "_NET_ACTIVE_WINDOW")]
    assert trial.said == ["Switched to the next window.", "已切换到下一个窗口。"]


@pytest.mark.asyncio
@pytest.mark.parametrize("words,reason", [
    ("maximize", "dialog"), ("maximize", "child"), ("maximize", "not allowed"), ("maximize", "no action list"), ("maximize", "none in front"),
    ("full screen", "full"), ("exit full screen", "nothing"), ("left half", "nothing"), ("put it back", "nothing"), ("maximize", "no display"),
    ("next window", "only one"), ("next window", "above"), ("next window", "child behind"), ("next window", "order"), ("next window", "no process"),
    ("next window", "no list"), ("maximize", "error"), ("maximize", "other computer"),
    ("restore this window", "nothing"), ("restore this window", "full"), ("restore this window", "full and maximized"),
    ("maximize", "full"), ("maximize", "full and maximized"),
])
async def test_the_model_gets_what_is_not_certain(manager: Manager, monkeypatch: pytest.MonkeyPatch, words: str, reason: str) -> None:
    match reason:
        case "dialog":
            manager.of[EDITOR]["_NET_WM_WINDOW_TYPE"] = manager.atoms("_NET_WM_WINDOW_TYPE_DIALOG")
        case "child":
            manager.of[EDITOR]["WM_TRANSIENT_FOR"] = [NOTES]
        case "child behind":
            manager.of[NOTES]["WM_TRANSIENT_FOR"] = [EDITOR]
        case "not allowed":
            manager.of[EDITOR]["_NET_WM_ALLOWED_ACTIONS"] = manager.atoms(*EVERY_ACTION[1:])
        case "no action list":
            del manager.of[EDITOR]["_NET_WM_ALLOWED_ACTIONS"]
        case "none in front":
            manager.of[ROOT]["_NET_ACTIVE_WINDOW"] = [0]
        case "full":
            manager.states[EDITOR] = {FULL}
        case "full and maximized":
            manager.states[EDITOR] = {FULL, VERT, HORZ}
        case "only one":
            manager.of[ROOT]["_NET_CLIENT_LIST_STACKING"] = [EDITOR]
        case "no list":
            del manager.of[ROOT]["_NET_CLIENT_LIST_STACKING"]
        case "above":
            manager.states[NOTES] = {"_NET_WM_STATE_ABOVE"}
        case "order":
            manager.of[ROOT]["_NET_ACTIVE_WINDOW"] = [NOTES]
        case "no process":
            del manager.of[NOTES]["_NET_WM_PID"]
        case "other computer":
            manager.of[EDITOR]["WM_CLIENT_MACHINE"] = ["elsewhere"]
        case "no display":
            monkeypatch.setattr(x11, "open_display", lambda: None)
        case "error":
            def lost(window: int, name: str) -> list[int]:
                raise x11.X11Error("gone") if name == "_NET_WM_ALLOWED_ACTIONS" else LookupError

            real = manager.cardinals
            monkeypatch.setattr(manager, "cardinals", lambda window, name: lost(window, name) if "ALLOWED" in name else real(window, name))
    trial = await asks(words)
    assert not manager.asked and len(trial.planner.queries) == 1 and manager.opened == 0


@pytest.mark.parametrize("reason", ["hidden", "skipped", "elsewhere", "ours", "every desktop", "no desktop"])
def test_what_the_next_window_passes_over(manager: Manager, reason: str) -> None:
    manager.of[BAR], manager.states[BAR] = manager.window(503), set()
    manager.of[ROOT]["_NET_CLIENT_LIST_STACKING"] = [NOTES, BAR, EDITOR]
    match reason:
        case "hidden":
            manager.states[BAR] = {HIDDEN}
        case "skipped":
            manager.states[BAR] = {"_NET_WM_STATE_SKIP_TASKBAR", "_NET_WM_STATE_ABOVE"}
        case "elsewhere":
            manager.of[BAR]["_NET_WM_DESKTOP"] = [1]
        case "ours":
            manager.of[BAR]["WM_CLASS"] = ["openskydive", "OpenSkydive"]
        case "every desktop":
            manager.of[BAR]["_NET_WM_DESKTOP"] = [0xFFFFFFFF]
        case "no desktop":
            del manager.of[BAR]["_NET_WM_DESKTOP"]
    show = linux_window.resolve("next")
    assert show
    assert show(lambda: True) == (reason not in ("every desktop", "no desktop"))
    assert manager.asked == [(BAR if reason in ("every desktop", "no desktop") else NOTES, "_NET_ACTIVE_WINDOW")]


@pytest.mark.parametrize("returns", [True, False])
def test_the_bar_gives_the_focus_back_first(manager: Manager, monkeypatch: pytest.MonkeyPatch, returns: bool) -> None:
    manager.of[BAR], manager.states[BAR] = manager.window(503), set()
    manager.of[ROOT]["_NET_ACTIVE_WINDOW"] = [BAR]

    def switched(window: int, seconds: float) -> bool:
        assert window == BAR
        manager.of[ROOT]["_NET_ACTIVE_WINDOW"] = [EDITOR]
        return returns

    monkeypatch.setattr(manager, "wait_for_switch", switched)
    assert bool(linux_window.resolve("maximize")) == returns


@pytest.mark.asyncio
async def test_restore_after_minimize_leaves_the_window_behind_alone(manager: Manager) -> None:
    manager.states[NOTES] = {VERT, HORZ}
    real = manager.ask

    def ask(window: int, message: str, values: tuple[int, ...]) -> None:
        real(window, message, values)
        manager.of[ROOT]["_NET_ACTIVE_WINDOW"] = [NOTES]

    manager.ask = ask
    trial = await asks("minimize", "restore the window")
    assert manager.states == {EDITOR: {HIDDEN}, NOTES: {VERT, HORZ}}
    assert len(trial.planner.queries) == 1 and trial.planner.queries[0].endswith("restore the window")


@pytest.mark.parametrize("key", ["maximize", "restore", "already maximize"])
def test_a_window_that_became_full_screen_is_left_alone(manager: Manager, key: str) -> None:
    manager.states[EDITOR] = set() if key == "maximize" else {VERT, HORZ}
    apply = linux_window.resolve(key)
    manager.states[EDITOR].add(FULL)
    assert apply and not apply(lambda: True) and not manager.asked


def test_a_window_without_a_type_is_an_ordinary_one(manager: Manager) -> None:
    del manager.of[EDITOR]["_NET_WM_WINDOW_TYPE"]
    assert linux_window.resolve("maximize")


@pytest.mark.parametrize("key", ["maximize", "already maximize", "next", "minimize"])
@pytest.mark.parametrize("change", ["front", "process", "permission", "late permission", "state"])
def test_checked_again_before_the_request(manager: Manager, key: str, change: str) -> None:
    if key == "already maximize":
        manager.states[EDITOR] = {VERT, HORZ}
    apply = linux_window.resolve(key)
    assert apply
    allowed = iter({"permission": [False], "late permission": [True, False]}.get(change, [True, True]))
    match change:
        case "front":
            manager.of[ROOT]["_NET_ACTIVE_WINDOW"] = [NOTES]
        case "process":
            manager.of[EDITOR]["_NET_WM_PID"] = [502]
        case "state":
            manager.states[EDITOR], manager.states[NOTES] = {VERT}, {HIDDEN}
            manager.obeys = False
    assert not apply(lambda: next(allowed))
    assert len(manager.asked) == int(change == "state" and key in ("maximize", "minimize"))
    assert manager.opened == 0


@pytest.mark.parametrize("key", ["maximize", "next", "minimize"])
def test_a_request_that_nothing_follows_is_not_done(manager: Manager, key: str) -> None:
    manager.obeys = False
    apply = linux_window.resolve(key)
    assert apply and not apply(lambda: True) and len(manager.asked) == 1


def test_wayland_has_none_of_this(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(x11, "session_problem", lambda: "wayland")
    assert window_size.for_platform("linux") is None
