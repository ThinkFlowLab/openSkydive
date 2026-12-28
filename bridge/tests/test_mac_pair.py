import asyncio
from collections.abc import Callable
from unittest.mock import AsyncMock, Mock

import pytest

from openskydive_bridge import app_switch, foreground, instant, mac_frames, mac_pair, mac_window
from openskydive_bridge.driver import Driving
from openskydive_bridge.local_agent import CommandPreview, LocalAccess
from openskydive_bridge.mac_frames import Box
from openskydive_bridge.protocol import Command
from openskydive_bridge.scope import OneApp
from tests.test_instant import FakeDesktop
from tests.test_local_answers import Told
from tests.test_mac_window import LEFT, RIGHT, SCREEN, SECOND, START, Mac

SAFARI, NOTES = "Safari", "Notes"


class Two(FakeDesktop):
    """A Mac with a window of Safari in front of one of Notes."""

    def __init__(self) -> None:
        super().__init__()
        self.apps = {SAFARI: Mac(app=SAFARI, window=41), NOTES: Mac(app=NOTES, window=42, box=(200, 200, 900, 700))}
        self.front, self.shown = SAFARI, []
        self.windows = {SAFARI: 1, NOTES: 1}
        self.others = {"Mail": 990}  # an app that is not part of the pair, with its process
        self.stays_behind = ""
        self.displays: tuple[Box, ...] = (SCREEN,)
        self.after_show: Callable[[str], None] = lambda name: None

    @property
    def pressed(self) -> list[str]:
        return [f"{name} {item}" for name, app in self.apps.items() for item in app.pressed]

    def at(self, window: int) -> Mac:
        return next(app for app in self.apps.values() if app.window == window)

    def target(self, name: str) -> app_switch.MacTarget | None:
        pid = self.apps[name].window * 10 if name in self.apps else self.others.get(name)
        return app_switch.MacTarget(name, pid, f"/{name}.app", name) if pid else None

    def comes_back(self, app: int) -> bool:
        self.front = next(name for name, pid in {**self.others, **{name: app.window * 10 for name, app in self.apps.items()}}.items() if pid == app)
        self.shown.append(f"back to {self.front}")
        return True

    def switch(self, name: str) -> app_switch.Switch | None:
        def show(allowed: Callable[[], bool]) -> bool:
            if not allowed() or name == self.stays_behind:
                return False
            self.front = name
            self.shown.append(name)
            self.after_show(name)
            return True

        return show if name in self.apps else None

    async def call(self, title: str, code: str, **more: object) -> dict:
        self.calls.append((title, code))
        name, app = next((name, app) for name, app in self.apps.items() if f"computer.app({name!r})" in code)
        # As on a real Mac: an app in the background offers no halves.
        app.disabled = app.refused | (set() if name == self.front else {"Left", "Right", "Fill"})
        return await app.call(title, code, **more)


@pytest.fixture
def two(monkeypatch: pytest.MonkeyPatch) -> Two:
    two = Two()
    read = lambda: instant.Target(two.front, two.apps[two.front].window if two.front in two.apps else 99) if two.front else None  # noqa: E731
    monkeypatch.setattr(mac_window.instant, "desktop_target_reader", lambda platform: read)
    monkeypatch.setattr(mac_window.instant, "_mac_front_window", lambda pid: next(
        ((name, app.window, None, two.windows[name], ()) for name, app in two.apps.items() if app.window * 10 == pid and two.windows[name]), None))
    monkeypatch.setattr(app_switch, "lookup", two.target)
    monkeypatch.setattr(app_switch, "resolve", two.switch)
    monkeypatch.setattr(foreground.MacForeground, "bring_back", lambda self, app: two.comes_back(app))
    monkeypatch.setattr(mac_frames, "frame", lambda window: two.at(window).box)
    monkeypatch.setattr(mac_frames, "on_screen", lambda window: True)
    monkeypatch.setattr(mac_frames, "covered", lambda window: two.at(window).covered)
    monkeypatch.setattr(mac_frames, "displays", lambda: two.displays)
    monkeypatch.setattr(mac_window, "_LOOK_S", 0.0)
    monkeypatch.setattr(mac_pair, "settled", lambda look: look())
    return two


def ready(two: Two, **limits: object) -> Told:
    trial = Told(**limits)
    trial.session._driving = Driving(two, lambda _: None)
    trial.session.use_mac_windows(mac_window.for_platform("darwin"))
    return trial


@pytest.mark.asyncio
@pytest.mark.parametrize("words,said", [
    ("Safari left, Notes right", "“Safari” is on the left and “Notes” on the right."),
    ("Notes on the right and Safari on the left", "“Safari” is on the left and “Notes” on the right."),
    ("Notes 放右边，Safari 放左边", "“Safari”在左边，“Notes”在右边。"),
])
async def test_two_apps_side_by_side(two: Two, words: str, said: str) -> None:
    trial = await ready(two).says(words)
    assert (two.apps[SAFARI].box, two.apps[NOTES].box) == (LEFT, RIGHT)
    assert two.shown == [SAFARI, NOTES, SAFARI] and trial.said == [said] and not trial.planner.queries


@pytest.mark.asyncio
async def test_put_it_back_is_for_the_left_window(two: Two) -> None:
    trial = await ready(two).says("Safari left, Notes right", "put it back")
    assert (two.apps[SAFARI].box, two.apps[NOTES].box) == (START, RIGHT)
    assert trial.said[-1] == "Returned “Safari” to its previous position."


@pytest.mark.asyncio
async def test_put_it_back_after_the_pair_is_not_about_typed_text(two: Two) -> None:
    trial = ready(two)
    trial.session._undo = Mock(typed=[], fields=[])
    two.after_show = lambda name: setattr(trial.session._undo, "typed", ["a text typed by the task before"])
    await trial.says("Safari left, Notes right", "put it back")
    assert two.apps[SAFARI].box == START


@pytest.mark.asyncio
@pytest.mark.parametrize("words,reason", [
    ("Safari left, Mail right", ""), ("Mail left, Notes right", ""), ("Safari left, Safari right", ""), ("Safari left, Notes right", "two windows"),
    ("Safari left, Notes right", "no window"), ("Safari left, Notes right", "dialog"), ("Safari left, Notes right", "other display"),
    ("Safari left, Notes right", "one more minimized"), ("Safari left, Notes right", "none listed"), ("Safari left, Notes right", "no display"), ("Safari left, Notes right", "no item"), ("Safari left, Notes right", "full screen"),
    ("don't put Safari on the left and Notes on the right", ""), ("把 Safari 放左边，不要把 Notes 放右边", ""), ("Safari left, Notes right and save", ""),
])
async def test_the_model_gets_a_pair_that_is_not_certain(two: Two, words: str, reason: str) -> None:
    notes = two.apps[NOTES]
    match reason:
        case "two windows":
            two.windows[NOTES] = 2
        case "no window":
            two.windows[NOTES] = 0
        case "dialog":
            notes.covered = True
        case "one more minimized":
            notes.listed = ("Groceries", "Travel")
        case "none listed":
            notes.listed = ()
        case "other display":
            two.displays, notes.box = (SCREEN, SECOND), (1100, 50, 1900, 700)
        case "no display":
            notes.box = (5000, 0, 5500, 400)
        case "no item":
            notes.refused = {"Right"}
        case "no item on the left":
            two.apps[SAFARI].refused = {"Left"}
        case "full screen":
            notes.box = SCREEN
    trial = await ready(two).says(words)
    looked = {"no item": [SAFARI, NOTES, "back to Safari"], "no item on the left": [SAFARI]}.get(reason, [])
    assert not two.pressed and two.shown == looked and len(trial.planner.queries) == 1 and trial.planner.queries[0].endswith(words)


@pytest.mark.asyncio
@pytest.mark.parametrize("start,shown", [("Mail", [SAFARI, NOTES, "back to Mail"]), (NOTES, [SAFARI, NOTES]), ("", [SAFARI, NOTES])])
async def test_the_app_from_the_start_is_in_front_again_for_the_model(two: Two, start: str, shown: list[str]) -> None:
    two.front, two.apps[NOTES].refused = start, {"Right"}
    trial = ready(two)
    seen: list[str] = []
    real = trial.planner.run

    async def run(*given: object, **named: object) -> str:
        seen.append(two.front)
        return await real(*given, **named)

    trial.planner.run = run
    await trial.says("Safari left, Notes right")
    assert two.shown == shown and seen == [start or NOTES] and not two.pressed


@pytest.mark.asyncio
async def test_nothing_comes_back_after_a_stop(two: Two) -> None:
    two.front, two.apps[NOTES].refused = "Mail", {"Right"}
    trial = ready(two)
    two.after_show = lambda name: setattr(trial.session, "_privacy_changes", 1) if name == NOTES else None
    trial = await trial.says("Safari left, Notes right")
    assert two.shown == [SAFARI, NOTES] and not trial.planner.queries


@pytest.mark.asyncio
@pytest.mark.parametrize("tiled,undone", [(NOTES, False), (SAFARI, True)])
async def test_put_it_back_when_only_the_first_window_moved(two: Two, tiled: str, undone: bool) -> None:
    """macOS returns a window that it had placed before to a place that is not known here."""
    start = two.apps[NOTES].box
    two.apps[tiled].previous = (300, 300, 800, 700)
    two.after_show = lambda name: setattr(two, "stays_behind", SAFARI if name == NOTES else "")
    trial = await ready(two).says("Safari left, Notes right", "put it back")
    assert two.apps[NOTES].box == (start if undone else RIGHT) and len(trial.planner.queries) == int(not undone)


@pytest.mark.asyncio
@pytest.mark.parametrize("tiled,undone", [(NOTES, True), (SAFARI, False)])
async def test_put_it_back_when_macos_had_placed_a_window_before(two: Two, tiled: str, undone: bool) -> None:
    two.apps[tiled].previous = (300, 300, 800, 700)
    trial = await ready(two).says("Safari left, Notes right", "put it back")
    assert two.apps[SAFARI].box == (START if undone else LEFT) and len(trial.planner.queries) == int(not undone)


def menu(*rows: str, role: str) -> str:
    return "Scope: application menu.\n0 menu\n" + "\n".join(rows).replace("menu item", role) + "\n"


# The ends of the Window menus that a hosted Mac with macOS 26 showed.
TEXTEDIT = ("\t34 menu item Full Screen Tile", "\t\t35 menu", "\t\t\t36 menu item Left of Screen", "\t38 menu item (disabled)",
            "\t41 menu item Bring All to Front", "\t42 menu item Arrange in Front", "\t43 menu item (disabled)",
            "\t44 menu item (disabled) Show Previous Tab", "\t48 menu item (disabled)", "\t49 menu item (disabled)", "\t50 menu item note.txt")
CALCULATOR = ("\t288 menu item (disabled)", "\t289 menu item Always on Top", "\t290 menu item (disabled)", "\t291 menu item Bring All to Front",
              "\t292 menu item Arrange in Front")


@pytest.mark.parametrize("rows,count", [
    (TEXTEDIT, "1"), ((*TEXTEDIT, "\t51 menu item (disabled) b.txt, copy"), "2"), (TEXTEDIT[:-1], "0"), (CALCULATOR, "2"),
    (("\t1 menu item Fill",), None), ((*TEXTEDIT[:2], "\t\t\t36 menu item (disabled)", "\t\t\t37 menu item a"), None), (None, None),
])
@pytest.mark.parametrize("role,window", [("menu item", "Window"), ("菜单项", "窗口")])
def test_count_the_windows_that_the_app_lists(rows: tuple[str, ...] | None, count: str | None, role: str, window: str) -> None:
    said: list[str] = []

    def read(view: str, menu_path: list[str], full: bool) -> Mock:
        if rows is None or menu_path != [window]:
            raise LookupError
        return Mock(text=menu(*rows, role=role))

    computer = Mock(app=lambda name: Mock(read=read))
    exec(mac_pair.count_code("Notes"), {"computer": computer, "print": lambda *words: said.append(" ".join(map(str, words)))})  # noqa: S102
    assert mac_window.came_of({"content": [{"text": "\n".join(said)}]}) == count


@pytest.mark.asyncio
@pytest.mark.parametrize("limits", [{"confirm_all": True}, {"scope": OneApp(SAFARI)}, {"instant": False}])
async def test_limits_go_to_the_model(two: Two, limits: dict) -> None:
    trial = await ready(two, **limits).says("Safari left, Notes right")
    assert not two.calls and not two.shown and len(trial.planner.queries) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["dry", "guide"])
async def test_a_preview_touches_nothing(two: Two, mode: str) -> None:
    trial = ready(two)
    trial.mode = mode
    await trial.says("Safari left, Notes right")
    assert not two.calls and not two.shown and "Safari" in trial.said[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("change,pressed", [
    ("notes behind", []), ("notes moved", []), ("notes ignores", ["Notes Right"]), ("safari behind", []), ("safari behind later", ["Notes Right"]),
    ("safari moved", []), ("safari moved later", ["Notes Right"]), ("safari ignores", ["Safari Left", "Notes Right"]), ("safari gone", ["Notes Right"]),
])
async def test_it_stops_at_the_first_step_that_fails(two: Two, change: str, pressed: list[str]) -> None:
    name = {"notes": NOTES, "safari": SAFARI}[change.split()[0]]

    later = change.endswith("later")

    def after(shown: str) -> None:
        if later and shown == NOTES:
            two.stays_behind = name if "behind" in change else ""
        if "moved" in change and shown == name and (not later or two.shown.count(name) == 2):
            two.apps[name].box = (1, 2, 700, 600)
        if change == "safari gone" and shown == NOTES:
            two.apps[NOTES].before_press = lambda: two.apps.pop(SAFARI) and None

    two.after_show = after
    if change.endswith("behind"):
        two.stays_behind = name
    two.apps[name].obeys = not change.endswith("ignores")
    trial = await ready(two).says("Safari left, Notes right")
    assert two.pressed == pressed and trial.kinds[-1] == "failed" and not trial.planner.queries
    if NOTES in two.apps and pressed and change != "notes ignores":
        assert two.apps[NOTES].box == RIGHT, "the first window stays where it is"


@pytest.mark.asyncio
@pytest.mark.parametrize("when", ["before", "between"])
@pytest.mark.parametrize("change", ["stop", "private"])
async def test_a_stop_ends_it(two: Two, when: str, change: str) -> None:
    trial = ready(two)
    loop = asyncio.get_running_loop()

    async def stops() -> None:
        if change == "private":
            await trial.session.handle(Command("private_mode", {"on": True}))
        else:
            await trial.session.handle(Command("stop", {"task": "t"}))

    real, count = two.call, {"n": 0}

    async def call(title: str, code: str, **more: object) -> dict:
        came = await real(title, code, **more)
        count["n"] += 1
        if (when == "before" and count["n"] == 2) or (when == "between" and title == mac_window.PRESS_TITLE):
            loop.create_task(stops())
            await asyncio.sleep(0.02)
        return came

    two.call = call
    await trial.session.handle(Command("start", {"task": "t", "text": "Safari left, Notes right", "mode": "act"}))
    await asyncio.sleep(0.15)
    await trial.session.close()
    assert two.pressed == ([] if when == "before" else ["Notes Right"]) and two.shown == ([] if when == "before" else [SAFARI, NOTES])
    assert not trial.planner.queries


@pytest.mark.asyncio
async def test_what_the_model_answers_after_a_handoff_is_read_aloud(two: Two) -> None:
    async def model(conversation: str, on_event: object, authorize: object) -> str:
        return "The model moved them."

    async def call(title: str, code: str, timeout: float, may: Callable[[], bool]) -> dict | None:
        return await two.call(title, code) if may() else None

    two.windows[NOTES] = 2
    access = LocalAccess(lambda: 1, model, None, None)
    agent = mac_pair.MacPair((SAFARI, NOTES), False, mac_window.Desk(), access, CommandPreview("act", AsyncMock()), call)
    agent.bind(1)
    said = await agent.run("Safari left, Notes right", "c", Mock(), AsyncMock(return_value=None))
    assert said == "The model moved them." and agent.aloud(said, "") == said
