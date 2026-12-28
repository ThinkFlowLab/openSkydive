"""The instant commands on Linux: which window is in front there, and how the keys reach that window or none."""

import contextlib
import io
import json
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from openskydive_bridge import driver_patches, instant, session as session_mod, x11
from openskydive_bridge.driver import Driving
from openskydive_bridge.instant import ABORT_PREFIX, MARKER_PRESSED, MARKER_SENT, MARKER_VERIFIED, NOTHING_SENT, Target, plan
from openskydive_bridge.kept_names import KeptNames
from openskydive_bridge.protocol import Command, Event
from openskydive_bridge.runs_commands import Apps, CommandInput, names
from openskydive_bridge.scope import EveryApp, OneApp
from openskydive_bridge.session import Session
from tests.test_instant import FakeDesktop, RecordingPlanner, _auto_ack_keys, _wait_for

HI, OTHER = 'Say "hi" - Google Chrome', "Other - Google Chrome"
CHROME = Target("chrome", window=9, x11_pid=42, title=HI, program="Google-chrome")


@pytest.fixture(autouse=True)
def no_waits(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda seconds: None)


def tree_of(titles: list[str]) -> str:
    """What the driver writes above the elements of an app with these windows. test_instant_linux_driver.py compares it."""
    if len(titles) == 1:
        return f"Window 0: {json.dumps(titles[0], ensure_ascii=False)}, App: \"Google-chrome\"; computer.app('Google-chrome').read(window=0)."
    lines = [f"Window {ref}: {json.dumps(title, ensure_ascii=False)} (not expanded); window={ref}" for ref, title in enumerate(titles)]
    return "\n".join(['App: "Google-chrome".', *lines])


class MissingApp(Exception):
    code, effect, target = "element_not_found", "none", "application"


class LinuxApp:
    """An app as the Linux driver gives it: a read names its windows, and a key may change a title."""

    def __init__(self, titles: list[str] | None, after: list[str] | None, refusals: int):
        self._titles, self._after, self._refusals, self.sent = titles, after, refusals, []

    def read(self, *, view: str, full: bool) -> SimpleNamespace:
        assert view == "tree" and full
        if self._titles is None:
            raise MissingApp("Application selector has no unique match")
        return SimpleNamespace(text=tree_of(self._titles) + "\nTree: not expanded.")

    def press_key(self, keys: str, *, window: int) -> None:
        if self._refusals:
            self._refusals -= 1
            raise RuntimeError(f"not ready\n{NOTHING_SENT}")
        self.sent.append((keys, window))
        self._titles = self._after


def run(words: str, app: LinuxApp) -> list[str]:
    """The lines that the step for ``words`` prints when it runs on ``app``."""
    step = plan(words, target=CHROME, scope=EveryApp(), platform="linux")
    said = io.StringIO()
    with contextlib.redirect_stdout(said):
        exec(step.code, {"ComputerUseError": MissingApp, "computer": SimpleNamespace(app={"Google-chrome": app, "Google Chrome": app}.__getitem__)})  # noqa: S102 - our own generated code
    return said.getvalue().splitlines()


@pytest.mark.parametrize("words, titles, after, sent, said", (
    ("next tab", [OTHER, HI], [OTHER, "New - Google Chrome"], [("ctrl+tab", 1)], MARKER_VERIFIED),
    ("next tab", [OTHER, HI], [OTHER, HI], [("ctrl+tab", 1)], MARKER_SENT),
    ("close this tab", [HI, OTHER], [OTHER], [("ctrl+w", 0)], MARKER_VERIFIED),
    ("next tab", [HI], None, [("ctrl+tab", 0)], MARKER_SENT),
    ("zoom in", [HI], ["New"], [("ctrl+=", 0)], MARKER_SENT),
    ("next tab", [OTHER], [], [], ABORT_PREFIX + "missing"),
    ("close this tab", [HI, HI], [], [], ABORT_PREFIX + "ambiguous"),
    ("next tab", ["More: " + HI], [], [], ABORT_PREFIX + "missing"),
    ("next tab", [OTHER, f'More, App: {HI}'], [], [], ABORT_PREFIX + "missing"),
    ("next tab", [HI], [OTHER], [("ctrl+tab", 0)], MARKER_VERIFIED),
    ("next tab", None, [], [], ABORT_PREFIX + "missing"),
))
def test_the_keys_go_to_the_window_with_that_title_or_nowhere(words, titles, after, sent, said):
    app = LinuxApp(titles, after, 0)
    printed = run(words, app)
    assert app.sent == sent and said in printed
    assert (MARKER_PRESSED in printed) is bool(sent)


@pytest.mark.parametrize("words, keys", (("tab 3", "alt+3"), ("the last tab", "alt+9"), ("redo", "ctrl+shift+z")))
def test_the_keys_are_those_that_firefox_takes_there_too(words, keys):
    app = LinuxApp([HI], [HI], 0)
    run(words, app)
    assert app.sent == [(keys, 0)]


def test_guide_names_the_keys_of_linux():
    assert plan("tab 3", target=CHROME, scope=EveryApp(), platform="linux").guide_summary == "Press Alt+3 to switch to tab 3."


def test_a_title_in_any_letters_is_found():
    title = "新标签页 😀 - Google Chrome"
    app, said = LinuxApp([OTHER, title], [title], 0), io.StringIO()
    step = plan("zoom in", target=Target("chrome", 9, title, program="Google-chrome"), scope=EveryApp(), platform="linux")
    with contextlib.redirect_stdout(said):
        exec(step.code, {"ComputerUseError": MissingApp, "computer": SimpleNamespace(app=lambda name: app)})  # noqa: S102 - our own generated code
    assert app.sent == [("ctrl+=", 1)]


def test_a_first_press_that_sent_nothing_is_tried_once_more():
    app = LinuxApp([HI], [HI], refusals=1)
    assert MARKER_SENT in run("zoom in", app) and app.sent == [("ctrl+=", 0)]


@pytest.mark.parametrize("target, scope", (
    (Target("chrome", 9, HI), EveryApp()),
    (Target("chrome", 9, None, program="Google-chrome"), EveryApp()),
    (Target("chrome", 9, HI, program="  "), EveryApp()),
    (Target("Notes", 9, HI, program="Notes"), EveryApp()),
    (Target("chrome", "", HI, program="Google-chrome"), EveryApp()),
    (CHROME, OneApp("chrome")),
))
def test_without_an_identified_browser_or_in_private_mode_it_is_for_the_model(target, scope):
    assert plan("next tab", target=target, scope=scope, platform="linux") is None


@pytest.mark.parametrize("code, scope, allowed", (
    ('computer.app("Notes").press_key("a")', OneApp("Notes"), True),
    ("computer.click(1, 2)", EveryApp(), False),
    ('computer.app("Mail").press_key("a")', OneApp("Notes"), False),
    ("import os\nos.remove('x')", EveryApp(), False),
))
def test_a_step_reaches_its_app_and_nothing_else(code, scope, allowed):
    assert instant._only_to_the_app(code, scope) is allowed


class Display:
    """An X display with one window, 9, of the process 42."""

    root = 1

    def __init__(self, **changed: object) -> None:
        self._of = {"_NET_SUPPORTED": [5], "_NET_ACTIVE_WINDOW": [9], "_NET_WM_PID": [42], "WM_CLASS": ["google-chrome", "Google-chrome"],
                    "_NET_WM_NAME": [HI], **changed}

    def wait_for_switch(self, window: int, seconds: float) -> bool:
        return False

    def atom(self, name: str) -> int:
        return 5

    def cardinals(self, window: int, name: str) -> list[int] | None:
        return self._of.get(name)

    def texts(self, window: int, name: str) -> list[str]:
        return self._of.get(name, [])

    def text(self, window: int, name: str) -> str | None:
        return next(iter(self.texts(window, name)), None)


def in_front(monkeypatch, program: str | None, **changed: object) -> Target | None:
    monkeypatch.setattr(x11, "open_display", lambda: Display(**changed))
    monkeypatch.setattr(instant, "_linux_program", {42: program}.get)
    return instant.desktop_target_reader("linux", None)()


def test_the_window_in_front_comes_with_its_class_and_title(monkeypatch):
    assert in_front(monkeypatch, "chrome") == CHROME


@pytest.mark.parametrize("changed, class_and_title", (
    ({"WM_CLASS": []}, (None, HI)), ({"WM_CLASS": ["Alone"]}, ("Alone", HI)), ({"_NET_WM_NAME": []}, ("Google-chrome", None)), ({"_NET_WM_NAME": ["  "]}, ("Google-chrome", None))))
def test_what_the_window_does_not_say_is_unknown(monkeypatch, changed, class_and_title):
    target = in_front(monkeypatch, "chrome", **changed)
    assert (target.program, target.title) == class_and_title


@pytest.mark.parametrize("pid, told", ((0, False), (1, True), (2 ** 31 - 1, True), (2 ** 31, False)))
def test_a_number_that_can_be_no_process_is_no_program(monkeypatch, pid, told):
    monkeypatch.setattr(x11, "open_display", lambda: Display(_NET_WM_PID=[pid]))
    monkeypatch.setattr(instant, "_linux_program", lambda pid: "chrome")
    assert (instant.desktop_target_reader("linux", None)() is not None) is told


@pytest.mark.parametrize("pid", [42, 7, 0, None])
@pytest.mark.parametrize("first", [21, 0])
def test_the_bar_returns_the_keyboard_once(monkeypatch, pid: int | None, first: int) -> None:
    display = Display(_NET_WM_PID=[7], _NET_ACTIVE_WINDOW=[first])
    waits = []

    def switch(window: int, seconds: float) -> bool:
        assert window == first and 0 < seconds < session_mod.TARGET_READ_TIMEOUT_S
        waits.append(window)
        display._of.update(_NET_WM_PID=[pid], _NET_ACTIVE_WINDOW=[9])
        return pid is not None

    monkeypatch.setattr(display, "wait_for_switch", switch)
    monkeypatch.setattr(x11, "open_display", lambda: display)
    monkeypatch.setattr(instant, "_linux_program", {7: "openskydive", 42: "chrome"}.get)
    assert instant.desktop_target_reader("linux", None).for_request([9, 42]) == (CHROME if pid == 42 else None)
    assert waits == [first]


@pytest.mark.parametrize("program, changed", (
    ("openskydive", {}), (None, {}), ("chrome", {"_NET_ACTIVE_WINDOW": [0]}), ("chrome", {"_NET_WM_PID": None}),
    ("chrome", {"WM_CLIENT_MACHINE": ["another-machine"]})))
def test_openskydives_own_bar_or_a_window_that_cannot_be_told_is_no_target(monkeypatch, program, changed):
    assert in_front(monkeypatch, program, **changed) is None


def test_the_program_is_read_from_the_systems_list_of_processes(monkeypatch, tmp_path):
    for pid, name in ((42, "chrome\n"), (43, "\n")):
        tmp_path.joinpath(str(pid)).mkdir()
        tmp_path.joinpath(str(pid), "comm").write_text(name)
    monkeypatch.setattr(instant, "_PROCESSES", tmp_path)
    assert [instant._linux_program(pid) for pid in (42, 43, 44)] == ["chrome", None, None]


async def told(monkeypatch, *, background: bool, until: str) -> tuple[list[Event], FakeDesktop, RecordingPlanner]:
    monkeypatch.setattr(session_mod, "PLATFORM", "linux")
    monkeypatch.setattr(session_mod, "APP_INPUT_TAKES_OVER", True)
    events: list[Event] = []
    planner, desktop = RecordingPlanner(), FakeDesktop()
    session = Session(planner, lambda _: None, confirm=True, driving=Driving(desktop, lambda _: None), scope=EveryApp(), instant=True,
                      instant_target=lambda: CHROME)
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    await session.handle(Command("start", {"task": "t", "text": "next tab", "mode": "act", "background": background}))
    await _wait_for(events, until)
    await session.close()
    return events, desktop, planner


@pytest.mark.asyncio
async def test_a_command_runs_without_the_model(monkeypatch):
    events, desktop, planner = await told(monkeypatch, background=False, until="done")
    assert len(desktop.calls) == 1 and planner.queries == [] and not [event for event in events if event.type == "confirm"]


@pytest.mark.asyncio
async def test_in_background_mode_it_asks_before_the_keys(monkeypatch):
    _, desktop, _ = await told(monkeypatch, background=True, until="confirm")
    assert desktop.calls == []


@pytest.mark.parametrize("words", ["scroll left", "向右滚动", "scroll down", "scroll up", "scroll down a little", "up a bit", "scroll to the top", "scroll to the bottom"])
def test_linux_scroll_never_sends_form_control_keys(words: str) -> None:
    assert instant.match(words) is not None
    assert plan(words, target=CHROME, scope=EveryApp(), platform="linux") is None


@pytest.mark.parametrize("gap", ["Directory partial: unresolved", "Window 0: unrelated; window=0",
                                 "Reported input window: 2", "Reported input window: outside this observation (observed focus)"])
def test_linux_refuses_incomplete_or_contradictory_window_lists(gap: str) -> None:
    class Incomplete(LinuxApp):
        def read(self, *, view: str, full: bool) -> SimpleNamespace:
            assert view == "tree" and full
            return SimpleNamespace(text=tree_of([HI, OTHER]) + "\n" + gap)
    app = Incomplete([HI, OTHER], [OTHER], 0)
    assert ABORT_PREFIX + "incomplete" in run("close this tab", app)
    assert not app.sent

@pytest.mark.parametrize("program", [None, "Other", "Google-chrome"])
def test_linux_checks_the_class_again_after_approval(program: str | None) -> None:
    step = plan("close this tab", target=CHROME, scope=EveryApp(), platform="linux")
    refusal = instant.target_matches(step.target, replace(CHROME, program=program), EveryApp())
    assert (refusal is None) == (program == CHROME.program)


@pytest.mark.parametrize("heading, outcome", [
    ("(main, current, reports input)", "incomplete"),
    ('"Other" (reports input)', "ambiguous"),
    ('"Other" (current)', "ambiguous"),
    ('"reports input" (not expanded)', "sent"),
])
def test_another_window_cannot_receive_a_close(heading: str, outcome: str) -> None:
    class Headings(LinuxApp):
        def read(self, *, view: str, full: bool) -> SimpleNamespace:
            assert view == "tree" and full
            title = json.dumps(HI)
            return SimpleNamespace(text=f"Window 0: {heading}; window=0\nWindow 1: {title} (not expanded); window=1")
    app = Headings([HI, HI], [], 0)
    printed = run("close this tab", app)
    assert app.sent == ([("ctrl+w", 1)] if outcome == "sent" else [])
    assert (MARKER_SENT if outcome == "sent" else ABORT_PREFIX + outcome) in printed


def test_linux_observes_each_press_even_when_a_cached_window_is_supplied() -> None:
    step = instant.build_step(instant.match("next tab"), target=CHROME, scope=EveryApp(), platform="linux",
                              cached_binding=(33, 99), skip_postwrite_observe=True)
    app = LinuxApp([HI, OTHER], [OTHER], 0)
    exec(step.code, {"ComputerUseError": MissingApp, "computer": SimpleNamespace(app={"Google-chrome": app, "Google Chrome": app}.__getitem__)})
    assert app.sent == [("ctrl+tab", 0)]
    assert step.bound_app is None
    assert not step.skip_postwrite_observe


@pytest.mark.parametrize("heading", [
    'Window 3, App: "Google Chrome"; computer.app("application:6").read(window=3).',
    "Window 3: (current, reports input); window=3",
])
@pytest.mark.parametrize("root, sent", [
    (f"0 window (2) {HI}, Value: ￼, Secondary Actions: doDefault, showContextMenu", False),
    (f"0 window (new) {HI}", False),
    (f'0 window "{HI}', False),
    (f'0 window {HI}"', False),
    (f'0 window {json.dumps(HI)}', True),
    (f"0 window (reports focus) {HI}, Actions: x", True),
    (f"0 window {HI}, Value: ￼, Secondary Actions: doDefault, showContextMenu", True),
    (f"0 window {HI}, Value: unrelated", False),
    (f"2 frame {HI}", True),
    (f"Index is 0-based.\n0 window {HI}", True),
    (f"Index is 0-based. Row/Column are 1-based.\n0 window {HI}", True),
    (f"Index is 0-based.\n0 window {OTHER}\n1 window {HI}", False),
    (f"0 window {HI}\nWindow 3 tree partial: Related objects remain unread within this node/depth/time budget.", True),
    (f"131 standard window {HI}, Document: http://localhost/, Actions: x", True),
    (f"0 window not {HI}", False),
    (f"0 button {HI}", False),
    (f"0 window {HI} and more", False),
    (f"0 window {OTHER}\n1 window {HI}", False),
])
def test_linux_matches_only_the_accessible_window_root(heading: str, root: str, sent: bool) -> None:
    class Accessible(LinuxApp):
        def read(self, *, view: str, full: bool) -> SimpleNamespace:
            other = 'Window 2: "Other" (not expanded); window=2'
            header = f"{heading}\n{other}\nTree: full" if ", App:" in heading else f"{other}\nTree: full\n{heading}"
            return SimpleNamespace(text=f"{header}\nAX: collected; Image: not requested.\n{root}")
    app = Accessible([HI], [HI], 0)
    run("zoom in", app)
    assert app.sent == ([("ctrl+=", 3)] if sent else [])


def test_linux_uses_the_accessible_browser_name_only_when_the_class_is_missing() -> None:
    app = LinuxApp([HI], [HI], 0)
    apps = {"Google-chrome": LinuxApp(None, None, 0), "Google Chrome": app}
    step = plan("zoom in", target=CHROME, scope=EveryApp(), platform="linux")
    exec(step.code, {"ComputerUseError": MissingApp, "computer": SimpleNamespace(app=apps.__getitem__)})
    assert app.sent == [("ctrl+=", 0)]


@pytest.fixture
def class_aware_driver(monkeypatch, tmp_path: Path) -> None:
    query = tmp_path / "native" / "query"
    query.mkdir(parents=True)
    (query / "directory.py").write_text("REVISION = 1\n")
    monkeypatch.setattr(driver_patches, "_find", lambda package: SimpleNamespace(submodule_search_locations=[str(tmp_path)]))
    monkeypatch.setattr(driver_patches, "driver_python", lambda: None)


@pytest.mark.parametrize("words", ["close this tab", "paste", "next tab"])
def test_linux_declines_a_suffixed_shortcut_on_a_driver_without_class_checks(words: str, monkeypatch) -> None:
    monkeypatch.setattr(driver_patches, "_find", lambda package: None)
    monkeypatch.setattr(driver_patches, "driver_python", lambda: None)
    target = replace(CHROME, app="brave", program="Brave-browser")
    assert plan(words, target=target, scope=EveryApp(), platform="linux") is None
    assert plan(words, target=CHROME, scope=EveryApp(), platform="linux") is not None


@pytest.mark.usefixtures("class_aware_driver")
@pytest.mark.parametrize("process,program", [
    ("brave", "Brave-browser"), ("vivaldi", "vivaldi-stable"),
    ("firefox", "Firefox-developer-edition"), ("brave", "Brave-browser-beta"),
])
def test_linux_never_closes_a_same_titled_window_in_another_browser_channel(process: str, program: str, capsys: pytest.CaptureFixture[str]) -> None:
    other = LinuxApp(["Budget"], ["Budget"], 0)
    apps = {program: LinuxApp(None, None, 0), process: other, program.replace("-", " ").title(): other}
    target = replace(CHROME, title="Budget", app=process, program=program)
    step = plan("close this tab", target=target, scope=EveryApp(), platform="linux")
    assert step is not None
    exec(step.code, {"ComputerUseError": MissingApp, "computer": SimpleNamespace(app=apps.__getitem__)})
    assert other.sent == []
    assert ABORT_PREFIX + "missing" in capsys.readouterr().out


@pytest.mark.parametrize("process,program,accessible", [("code", "Code-OSS", "Code Oss"), ("brave", "Brave-browser", "Brave Browser")])
def test_named_read_keeps_the_accessible_name_of_a_suffixed_class(process: str, program: str, accessible: str) -> None:
    seen: list[int] = []

    class Reader(LinuxApp):
        def read(self, *, view: str, full: bool, **kwargs: int) -> SimpleNamespace:
            if "window" in kwargs:
                seen.append(kwargs["window"])
            return super().read(view=view, full=full)

    missing = LinuxApp(None, None, 0)
    apps = {program: missing, process: missing, accessible: Reader(["Budget"], ["Budget"], 0)}
    step = plan("click Save", target=replace(CHROME, title="Budget", app=process, program=program), scope=EveryApp(), platform="linux")
    assert step is not None
    exec(step.code, {"ComputerUseError": MissingApp, "computer": SimpleNamespace(app=apps.__getitem__)})
    assert seen == [0]


def test_a_window_relation_note_does_not_add_a_second_window() -> None:
    class Related(LinuxApp):
        def read(self, *, view: str, full: bool) -> SimpleNamespace:
            return SimpleNamespace(text=tree_of([HI]) + "\nWindow relation: parent unknown")
    app = Related([HI], [HI], 0)
    run("zoom in", app)
    assert app.sent == [("ctrl+=", 0)]


def test_a_hidden_title_cannot_redirect_a_close_to_the_only_visible_match() -> None:
    class Inactive(LinuxApp):
        def read(self, *, view: str, full: bool) -> SimpleNamespace:
            return SimpleNamespace(text=f'Window 3: (main); window=3\nWindow 2: {json.dumps(HI)}; window=2\nTree: full\n0 window {OTHER}')
    app = Inactive([HI], [HI], 0)
    run("close this tab", app)
    assert app.sent == []


@pytest.mark.parametrize("first", ["0 window Other", 'Window 5: "Other"; window=5', "Application content"])
def test_linux_does_not_borrow_a_title_from_another_tree(first: str) -> None:
    class Mismatch(LinuxApp):
        def read(self, *, view: str, full: bool) -> SimpleNamespace:
            return SimpleNamespace(text=f'Tree: full\nWindow 3: (current); window=3\n{first}\n0 window {HI}')
    app = Mismatch([HI], [HI], 0)
    run("close this tab", app)
    assert app.sent == []


@pytest.mark.parametrize("repeat, allowed", [
    ("same", True), ("conflict", False), ("twice", False), ("no tree", False),
])
@pytest.mark.parametrize("slot", [1, 4])
def test_linux_checks_the_repeated_heading_of_a_missing_tree(repeat: str, allowed: bool, slot: int) -> None:
    heading = f"Window {slot}: {json.dumps(HI)} (current, not expanded); window={slot}"
    other = f'Window 0: "{OTHER}" (not expanded); window=0'
    after = heading.replace(json.dumps(HI), '"Different"') if repeat == "conflict" else heading
    tree = [other, heading, "Tree: unavailable", after, "AX: unavailable; Image: not requested."]
    if repeat == "twice":
        tree.insert(1, heading)
    if repeat == "no tree":
        tree.remove("Tree: unavailable")

    class Repeated(LinuxApp):
        def read(self, *, view: str, full: bool) -> SimpleNamespace:
            return SimpleNamespace(text="\n".join(tree))

    app = Repeated([HI], [HI], 0)
    run("next tab", app)
    assert app.sent == ([("ctrl+tab", slot)] if allowed else [])


@pytest.mark.parametrize("heading,current,sent", [
    (f"Window 1: {json.dumps(HI)}, App: \"Google-chrome\"", json.dumps(HI), True),
    (f"Window 1: {json.dumps(HI)}, App: \"Google-chrome\"", json.dumps(OTHER), False),
    (f"Window 1: {json.dumps(OTHER)}, App: \"Google-chrome\"", json.dumps(HI), False),
])
def test_one_window_directory_and_observation_must_agree(heading: str, current: str, sent: bool) -> None:
    class Only(LinuxApp):
        def read(self, *, view: str, full: bool) -> SimpleNamespace:
            return SimpleNamespace(text=f"{heading}; computer.app('fixture').read(window=1).\nReported input window: unknown\n"
                                   f"Window 1: {current} (current, not expanded); window=1\nTree: unavailable")
    app = Only([HI], [HI], 0)
    run("zoom in", app)
    assert app.sent == ([("ctrl+=", 1)] if sent else [])

@pytest.mark.parametrize("changed", [
    tree_of([OTHER]), tree_of([OTHER, HI]), tree_of([HI, HI]),
    tree_of([HI, OTHER]) + "\nReported input window: 1", "Directory partial: unread",
])
def test_retry_requires_the_same_unambiguous_window(changed: str) -> None:
    class Moved(LinuxApp):
        def read(self, *, view: str, full: bool) -> SimpleNamespace:
            return SimpleNamespace(text=tree_of([HI]) if self._refusals else changed)

    app = Moved([HI], [OTHER], 1)
    result = run("close this tab", app)
    assert app.sent == []
    assert ABORT_PREFIX + "ambiguous" in result
    assert not {MARKER_PRESSED, MARKER_SENT, MARKER_VERIFIED}.intersection(result)


@pytest.mark.parametrize("heading,focus,other,allowed", [
    ("current", "unknown", OTHER, True), ("current", "unknown", HI, False),
    ("current", "unknown", "", False), ("current, reports input", "unknown", OTHER, False),
    ("current", "unknown", "(reports focus) " + OTHER, False), ("current", "unknown", "…", False),
    ("current", "0", OTHER, False), ("current", "other", OTHER, False),
])
@pytest.mark.parametrize("words", ["open the history", "tab one", "地址栏", "close this tab"])
def test_linux_tree_selection_is_distinct_from_keyboard_focus(heading: str, focus: str, other: str, allowed: bool, words: str) -> None:
    class ExpandedSibling(LinuxApp):
        def read(self, *, view: str, full: bool) -> SimpleNamespace:
            return SimpleNamespace(text=(
                f"Reported input window: {focus}\nWindow 1: {json.dumps(HI)} (not expanded); window=1\n"
                f"Tree: full\nWindow 0: ({heading}); window=0\nAX: collected; Image: not requested.\n"
                f"944 window {other}, Value: ￼, Secondary Actions: doDefault, showContextMenu"
            ))
    app = ExpandedSibling([OTHER, HI], [OTHER], 0)
    run(words, app)
    assert [ref for _, ref in app.sent] == ([1] if allowed and words != "close this tab" else [])


@pytest.mark.parametrize("heading", ["Menu source 3", "Popup source 3", "Interface source 3", "Application content source 3",
                                     "Menu for window=0", "Popup for window=0", "Content for window=0"])
def test_linux_checks_input_in_additional_headings(heading: str) -> None:
    test_linux_refuses_incomplete_or_contradictory_window_lists(f'{heading}: "Other" (reports input)')


@pytest.mark.parametrize("title,caption,send", [
    ("Docs, Document: example", "Docs, Document: example", False),
    ('"News | Wiki"', '"News | Wiki"', False),
    ('Say "okay"', '"Say \\"okay\\""', True),
    ("New\u2028Page", '"New\\u2028Page"', True),
    ("First, Other", '"First, Other"', True),
    ("新标签页 😀 - Google Chrome", "新标签页 😀 - Google Chrome", True),
    ("𠮷, 新", '"𠮷, 新"', True),
    ("Docs 🛠", "Docs 🧭", False),
    ("网页, 一", '"网页, 一"', True),
])
def test_linux_root_name_is_separate_from_driver_fields(title: str, caption: str, send: bool) -> None:
    class Browser(LinuxApp):
        def read(self, *, view: str, full: bool) -> SimpleNamespace:
            return SimpleNamespace(text=f'Window 3, App: "Google-chrome"\nTree: full\n0 window {caption}, Actions: Press')
    app = Browser([title], [title], 0)
    step = plan("close this tab", target=replace(CHROME, title=title), scope=EveryApp(), platform="linux")
    exec(step.code, {"computer": SimpleNamespace(app=lambda name: app)})
    assert app.sent == ([("ctrl+w", 3)] if send else [])


def test_linux_keeps_the_program_name_during_the_accessible_lookup() -> None:
    program = "Google-chrome-𠮷"
    app = LinuxApp([HI], [OTHER], 0)
    names = {program: LinuxApp(None, None, 0), "Google Chrome 𠮷": app}
    step = plan("next tab", target=replace(CHROME, program=program), scope=EveryApp(), platform="linux")
    assert step is not None
    exec(step.code, {"ComputerUseError": MissingApp, "computer": SimpleNamespace(app=names.__getitem__)})
    assert app.sent == [("ctrl+tab", 0)]


@pytest.mark.parametrize("title", ["😀 – Mail - Google Chrome", "𠮷 Mail"])
@pytest.mark.parametrize("words", ["paste", "next tab"])
def test_linux_refuses_a_duplicate_unicode_window_title(title: str, words: str) -> None:
    class Duplicates(LinuxApp):
        def read(self, *, view: str, full: bool) -> SimpleNamespace:
            return SimpleNamespace(text=(
                f'Reported input window: unknown\nWindow 1: "{title}" (not expanded); window=1\n'
                f"Tree: full\nWindow 0: (current); window=0\n"
                f"0 window {title}, Value: ￼, Secondary Actions: doDefault, showContextMenu"
            ))
    app = Duplicates([title, title], [title, title], 0)
    step = plan(words, target=replace(CHROME, title=title), scope=EveryApp(), platform="linux")
    assert step is not None
    exec(step.code, {"computer": SimpleNamespace(app=lambda name: app)})
    assert not app.sent


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["start", "follow_up"])
@pytest.mark.parametrize("words", ["next tab", "paste", "undo"])
@pytest.mark.parametrize("expected, direct", [([9, 42], True), ([10, 42], False), ([9, 43], False), (None, False), ([9], False), ([9.0, 42], False), ([9, 42.0], False)])
async def test_typed_shortcuts_only_reach_the_window_that_received_focus(monkeypatch, kind, words, expected, direct):
    monkeypatch.setattr(session_mod, "PLATFORM", "linux")
    monkeypatch.setattr(x11, "open_display", lambda: Display())
    monkeypatch.setattr(instant, "_linux_program", {42: "chrome"}.get)
    planner, desktop = RecordingPlanner(), FakeDesktop()
    session = Session(planner, lambda _: None, confirm=True, driving=Driving(desktop, lambda _: None), scope=EveryApp(),
                      instant=True, instant_target=instant.desktop_target_reader("linux", None))
    session._last_without_model = "t"
    command = Command(kind, {"task": "t", "text": words, "mode": "act", "x11_target": expected})
    try:
        assert (await session._instant_step(command) is not None) == direct
    finally:
        await session.close()


def test_reused_window_number_of_a_different_process(monkeypatch):
    display = Display()
    monkeypatch.setattr(x11, "open_display", lambda: display)
    monkeypatch.setattr(instant, "_linux_program", {42: "chrome", 43: "chrome"}.get)
    read = instant.desktop_target_reader("linux", None)
    bound = read()
    display._of.update(_NET_WM_PID=[43])
    assert instant.target_matches(bound, read(), EveryApp()) is not None


@pytest.mark.parametrize("words", ["next tab", "paste", "close this tab", "zoom in"])
@pytest.mark.usefixtures("class_aware_driver")
@pytest.mark.parametrize("process,program,alternate", [
    ("chrome", "Google-chrome", "Google Chrome"), ("chromium", "Chromium", "Chromium"),
    ("firefox", "firefox", "Firefox"), ("brave", "Brave-browser", "brave"), ("vivaldi", "vivaldi-stable", "vivaldi"),
])
def test_linux_shortcut_names_its_browser_when_a_terminal_is_open(words: str, process: str, program: str, alternate: str) -> None:
    target = replace(CHROME, app=process, program=program)
    step = plan(words, target=target, scope=EveryApp(), platform="linux")
    assert step is not None
    browsers = names([program, alternate])
    apps = Apps(commands=names(["xterm"]), others=browsers, open=True)
    guard = CommandInput(lambda: apps, str, lambda _: [])
    earlier = KeptNames()
    earlier.note(step.code)
    guard.left_before(earlier.may_send)
    reading = guard.reading(step.code, lambda _: None)
    assert guard.found(reading, apps, None) is None
    terminal = replace(apps, commands=apps.commands | browsers, others=frozenset())
    assert guard.found(reading, terminal, None) is not None


def test_unrequested_switch_does_not_bind_an_unrelated_window(monkeypatch):
    display = Display(_NET_WM_PID=[7], _NET_ACTIVE_WINDOW=[21])

    def switch(window: int, seconds: float) -> bool:
        display._of.update(_NET_WM_PID=[42], _NET_ACTIVE_WINDOW=[9])
        return True

    monkeypatch.setattr(display, "wait_for_switch", switch)
    monkeypatch.setattr(x11, "open_display", lambda: display)
    monkeypatch.setattr(instant, "_linux_program", {7: "openskydive", 42: "chrome"}.get)
    assert instant.desktop_target_reader("linux", None)() is None


@pytest.mark.asyncio
@pytest.mark.parametrize("prompt", [0, 21])
@pytest.mark.parametrize("window,pid,title,sends", [(9, 42, HI, 1), (10, 42, HI, 0), (9, 43, HI, 0), (9, 42, OTHER, 0)])
async def test_typed_close_after_approval(monkeypatch, prompt, window, pid, title, sends):
    display = Display()

    def returned(current, seconds):
        assert current == prompt and 0 < seconds < session_mod.TARGET_READ_TIMEOUT_S
        display._of.update(_NET_WM_PID=[pid], _NET_ACTIVE_WINDOW=[window], _NET_WM_NAME=[title])
        return True

    monkeypatch.setattr(session_mod, "PLATFORM", "linux")
    monkeypatch.setattr(session_mod, "APP_INPUT_TAKES_OVER", True)
    monkeypatch.setattr(display, "wait_for_switch", returned)
    monkeypatch.setattr(x11, "open_display", lambda: display)
    monkeypatch.setattr(instant, "_linux_program", {7: "openskydive", 42: "chrome", 43: "chrome"}.get)
    planner, desktop, events = RecordingPlanner(), FakeDesktop(), []
    session = Session(planner, lambda _: None, confirm=True, driving=Driving(desktop, lambda _: None), scope=EveryApp(),
                      instant=True, instant_target=instant.desktop_target_reader("linux", None))
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    try:
        await session.handle(Command("start", {"task": "t", "text": "close this tab", "mode": "act", "x11_target": [9, 42]}))
        question = await _wait_for(events, "confirm")
        assert not desktop.calls
        display._of.update(_NET_WM_PID=[7], _NET_ACTIVE_WINDOW=[prompt])
        await session.handle(Command("answer", {"id": question.fields["id"], "allow": True}))
        await _wait_for(events, "done", "failed")
        assert len(desktop.calls) == sends and not planner.queries
    finally:
        await session.close()


@pytest.mark.parametrize("words", ["zoom in", "next tab", "paste", "close this tab", "click Save"])
@pytest.mark.parametrize("focus,flag", [("unknown", "current"), ("0", "current"), ("unknown", "current, reports input")])
def test_unexpanded_directory_current_is_not_the_input_report(words: str, focus: str, flag: str) -> None:
    class Selected(LinuxApp):
        def read(self, *, view: str, full: bool) -> SimpleNamespace:
            sibling = f'Window 0: "{OTHER}" ({flag}, not expanded); window=0'
            return SimpleNamespace(text=f'Reported input window: {focus}\n{sibling}\nWindow 1: {json.dumps(HI)} (not expanded); window=1\nTree: unavailable\n{sibling}')

    app = Selected([OTHER, HI], [OTHER, HI], 0)
    run(words, app)
    allow = focus == "unknown" and flag == "current" and words in {"zoom in", "next tab"}
    assert [ref for _, ref in app.sent] == ([1] if allow else [])


@pytest.mark.parametrize("program", ["Brave-browser ", " Brave-browser", "\tBrave-BROWSER ", "Brave-\x00browser", "Brave-" + "x" * 3995])
@pytest.mark.parametrize("patched", [True, False])
def test_linux_declines_padded_or_invalid_classes(program: str, patched: bool, monkeypatch) -> None:
    monkeypatch.setattr(driver_patches, "checks_linux_classes", lambda: patched)
    target = replace(CHROME, app="brave", program=program)
    assert plan("next tab", target=target, scope=EveryApp(), platform="linux") is None


def test_linux_allows_an_unpadded_class_at_the_driver_limit(class_aware_driver) -> None:
    target = replace(CHROME, app="brave", program="Brave-" + "x" * 3994)
    assert plan("next tab", target=target, scope=EveryApp(), platform="linux") is not None


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["start", "follow_up"])
@pytest.mark.parametrize("fault", [FileNotFoundError(), subprocess.TimeoutExpired("python", 20)])
async def test_uncached_class_checks_never_block_a_request(monkeypatch, kind: str, fault: Exception) -> None:
    monkeypatch.setattr(session_mod, "PLATFORM", "linux")
    monkeypatch.setenv(driver_patches.DRIVER_PYTHON, "/missing/driver/bin/python")
    probes = []

    def unavailable(*args):
        probes.append(args)
        raise fault

    monkeypatch.setattr(driver_patches, "_run", unavailable)
    target = replace(CHROME, app="brave", program="Brave-browser")
    planner, desktop, events = RecordingPlanner(), FakeDesktop(), []
    session = Session(planner, lambda _: None, confirm=True, driving=Driving(desktop, lambda _: None), scope=EveryApp(),
                      instant=True, instant_target=lambda: target)
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    session._last_without_model = "t"
    try:
        await session.handle(Command(kind, {"task": "t", "text": "next tab", "mode": "act"}))
        await _wait_for(events, "done")
        assert len(planner.queries) == 1 and not desktop.calls and not probes
    finally:
        await session.close()
