"""Full screen is the video player's where the page in front has one, and otherwise the window's, on every system."""

from collections.abc import Callable
from dataclasses import dataclass, field, replace

import pytest
from tests.test_instant import RecordingPlanner, _auto_ack_keys, _wait_for
from tests.test_linux_window import EDITOR, FULL, Manager, manager  # noqa: F401
from tests.test_press_by_name import FRONT, Shop, _on_a_mac  # noqa: F401

from openskydive_bridge import window_size
from openskydive_bridge.app_switch import Resolver
from openskydive_bridge.driver import Driving
from openskydive_bridge.instant import match
from openskydive_bridge.protocol import Command, Event
from openskydive_bridge.scope import EveryApp
from openskydive_bridge.session import Session

BROWSER = replace(FRONT, app="Google Chrome")
PLAYER = ("4 button Full screen (f)", "5 button Pause (k)")
IN_FULL = ("4 button Exit full screen (f)", "5 button Pause (k)")
EITHER = {
    "fullScreen": ("full screen", "full screen mode", "go full screen", "make this full screen", "show this in full screen", "全屏", "打开全屏", "进入全屏模式", "全屏显示"),
    "leaveFullScreen": ("exit full screen", "close full screen", "leave full screen mode", "退出全屏", "关闭全屏", "取消全屏模式"),
}


@dataclass
class Window:
    """The window commands of a system. ``can``: the ones that it can do now."""

    can: tuple[str, ...] = ("fullScreen", "leaveFullScreen")
    works: bool = True
    looked: list[str] = field(default_factory=list)
    done: list[str] = field(default_factory=list)

    def resolve(self, key: str) -> Callable[[Callable[[], bool]], bool] | None:
        self.looked.append(key)
        return (lambda allowed: allowed() and (self.done.append(key) or self.works)) if key in self.can else None


async def said(words: str | tuple[str, ...], desktop: Shop, resolve: Resolver | None, *, front=BROWSER, mode: str = "act",
               before: Callable[[Session], None] = lambda session: None) -> tuple[str, list[str]]:
    """What the bar says at the end, and what reached the model."""
    events: list[Event] = []
    planner = RecordingPlanner()
    session = Session(planner, lambda _: None, confirm=True, driving=Driving(desktop, lambda _: None), scope=EveryApp(), instant=True, instant_target=lambda: front)
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    session.use_window_size(resolve)
    before(session)
    for turn in (words,) if isinstance(words, str) else words:
        events.clear()
        await session.handle(Command("start", {"task": "t", "text": turn, "mode": mode}))
        end = await _wait_for(events, "done", "failed")
    await session.close()
    return end.fields.get("summary") or end.fields["reason"], planner.queries


@pytest.mark.parametrize("kind, words", [(kind, words) for kind, all_words in EITHER.items() for words in all_words])
def test_the_player_and_the_window_know_the_same_words(kind: str, words: str) -> None:
    intent = match(words)
    assert intent is not None and intent.action == {"fullScreen": "full_screen", "leaveFullScreen": "exit_full_screen"}[kind]
    assert window_size.asked(words, None) == kind


@pytest.mark.parametrize("words", ("make the video full screen", "watch it in full screen", "视频全屏", "全屏播放", "退出全屏播放"))
def test_words_that_name_the_video_are_not_about_the_window(words: str) -> None:
    assert match(words) is not None and window_size.asked(words, None) is None


@pytest.mark.parametrize("words", ("make this window full screen", "当前窗口全屏", "全屏显示当前窗口"))
def test_words_that_name_the_window_are_not_about_the_video(words: str) -> None:
    assert match(words) is None and window_size.asked(words, None) == "fullScreen"


@pytest.mark.asyncio
@pytest.mark.parametrize("words, rows, answer", (
    ("full screen", PLAYER, "Pressed “Full screen (f)”."), ("打开全屏", PLAYER, "已按下“Full screen (f)”。"),
    ("exit full screen", IN_FULL, "Pressed “Exit full screen (f)”."), ("退出全屏", IN_FULL, "已按下“Exit full screen (f)”。"),
))
async def test_a_page_with_a_player_gets_it(words: str, rows: tuple[str, ...], answer: str) -> None:
    desktop, window = Shop(*rows), Window()
    assert await said(words, desktop, window.resolve) == (answer, [])
    assert desktop.pressed == [4] and window.looked == []


@pytest.mark.asyncio
@pytest.mark.parametrize("words, rows, kind, answer", (
    ("full screen", ("4 button Buy",), "fullScreen", "The window is full screen."), ("全屏", ("4 button Full screen", "5 button Zoom in"), "fullScreen", "窗口已全屏显示。"),
    ("full screen", (*PLAYER, "6 button Full screen"), "fullScreen", "The window is full screen."),
))
async def test_a_page_without_such_a_player_leaves_it_to_the_window(words: str, rows: tuple[str, ...], kind: str, answer: str) -> None:
    desktop, window = Shop(*rows), Window()
    assert await said(words, desktop, window.resolve) == (answer, [])
    assert desktop.pressed == [] and window.done == [kind]


@pytest.mark.asyncio
async def test_a_page_that_cannot_be_read_leaves_it_to_the_window() -> None:
    window = Window()
    assert await said("full screen", Shop(found=False), window.resolve) == ("The window is full screen.", []) and window.done == ["fullScreen"]


@pytest.mark.asyncio
async def test_an_app_that_is_no_browser_is_not_read() -> None:
    desktop, window = Shop(*PLAYER), Window()
    assert await said("full screen", desktop, window.resolve, front=FRONT) == ("The window is full screen.", [])
    assert desktop.codes == []


@pytest.mark.asyncio
@pytest.mark.parametrize("resolve", (None, Window(can=()).resolve))
@pytest.mark.parametrize("words", ("full screen", "退出全屏"))
async def test_the_model_gets_it_once_where_neither_can(words: str, resolve: Resolver | None) -> None:
    desktop = Shop("4 button Buy")
    _, model = await said(words, desktop, resolve)
    assert len(model) == 1 and words in model[0] and desktop.pressed == []


@pytest.mark.asyncio
async def test_words_that_name_the_video_never_reach_the_window() -> None:
    window = Window()
    _, model = await said("make the video full screen", Shop("4 button Buy"), window.resolve)
    assert len(model) == 1 and window.looked == []


@pytest.mark.asyncio
async def test_a_window_that_does_not_follow_is_not_tried_by_the_model() -> None:
    window = Window(works=False)
    answer, model = await said("full screen", Shop("4 button Buy"), window.resolve)
    assert "could not finish" in answer and model == [] and window.done == ["fullScreen"]


@pytest.mark.asyncio
@pytest.mark.parametrize("hold", (lambda session: setattr(session._arbiter, "epoch", session._arbiter.epoch + 1), lambda session: setattr(session, "_confirm_all", True)))
async def test_a_hold_while_the_page_is_read_leaves_the_window_as_it_is(hold: Callable[[Session], None]) -> None:
    desktop, window, sessions = Shop("4 button Buy"), Window(), []

    def resolve(key: str) -> Callable[[Callable[[], bool]], bool] | None:
        hold(sessions[0])
        return window.resolve(key)

    answer, model = await said("full screen", desktop, resolve, before=sessions.append)
    assert window.done == [] and model == [] and answer.startswith("Not run")


@pytest.mark.asyncio
async def test_a_preview_changes_nothing() -> None:
    window = Window()
    answer, model = await said("full screen", Shop("4 button Buy"), window.resolve, mode="dry")
    assert answer == "Dry run: Show the front window full screen (nothing clicked or pressed)." and window.looked == [] and model == []


@pytest.mark.asyncio
async def test_after_the_models_turn_only_a_player_gets_it() -> None:
    window = Window()

    def model_was_last(session: Session) -> None:
        session._follows_the_model = lambda command: True

    _, model = await said("full screen", Shop("4 button Buy"), window.resolve, before=model_was_last)
    assert len(model) == 1 and window.looked == []


@pytest.mark.asyncio
@pytest.mark.parametrize("desktop", (Shop("4 button Buy"), Shop(*PLAYER), Shop(found=False)))
async def test_a_browser_is_not_said_to_have_left_full_screen_when_its_page_may_be_in_it(desktop: Shop) -> None:
    """On hosted Ubuntu the window became small, and the video still filled it with no tabs and no address bar."""
    window = Window()
    _, model = await said("exit full screen", desktop, window.resolve)
    assert len(model) == 1 and window.done == [] and desktop.pressed == []


@pytest.mark.asyncio
@pytest.mark.parametrize("before", ("full screen", "make this window full screen"))
async def test_a_browser_goes_to_the_model_also_after_openskydive_made_its_window_full_screen(before: str) -> None:
    window = Window()
    _, model = await said((before, "exit full screen"), Shop("4 button Buy"), window.resolve)
    assert window.done == ["fullScreen"] and len(model) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("now", (replace(FRONT, app="Editor", window=8), replace(BROWSER, window=8), None))
@pytest.mark.parametrize("can", (("fullScreen",), ()))
async def test_another_window_that_came_to_the_front_stays_as_it_is(now, can: tuple[str, ...]) -> None:
    window, fronts = Window(can=can), [BROWSER]
    desktop = Shop("4 button Buy")
    read = desktop.call

    async def call(title: str, code: str) -> object:
        fronts[0] = now
        return await read(title, code)

    desktop.call = call
    answer, model = await said("full screen", desktop, window.resolve, before=lambda session: setattr(session, "_instant_target", lambda: fronts[0]))
    assert window.done == [] and model == [] and answer.startswith("Not run")


@pytest.mark.asyncio
async def test_a_browser_whose_window_the_driver_cannot_name_is_a_browser_too() -> None:
    window = Window()
    _, model = await said("exit full screen", Shop(*IN_FULL), window.resolve, front=replace(BROWSER, app="Google Chrome", window=""))
    assert len(model) == 1 and window.done == []


@pytest.mark.asyncio
@pytest.mark.parametrize("front, left", ((FRONT, True), (None, False)))
async def test_only_a_window_that_is_known_to_be_no_browser_is_left(front, left: bool) -> None:
    window = Window()
    answer, model = await said("退出全屏", Shop(), window.resolve, front=front)
    assert (window.done == ["leaveFullScreen"]) is left and (answer == "已退出全屏。") is left and len(model) == (not left)


@pytest.mark.asyncio
async def test_linux_takes_the_window_out_of_full_screen_in_another_app(manager: Manager) -> None:  # noqa: F811
    manager.states[EDITOR] = {FULL}
    assert await said("exit full screen", Shop(), window_size.for_platform("linux"), front=FRONT) == ("Left full screen.", [])
    assert manager.states[EDITOR] == set()
