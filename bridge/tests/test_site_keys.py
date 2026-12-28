"""A video on YouTube on macOS: which keys move it, when none is pressed, and what is said of where it is then."""

import re
from collections.abc import Mapping
from dataclasses import replace

import pytest
from tests.test_press_by_name import FRONT, Shop, _on_a_mac, said  # noqa: F401
from tests.test_said_commands_not_judged import SILENT, Judge, command

import openskydive_bridge.aimed_agent as aimed_agent
import openskydive_bridge.session as session_mod
from openskydive_bridge.commands.site_keys import can_have_played, keys_for, progress, video_slider
from openskydive_bridge.instant import MARKER_PRESSED, MARKER_SENT, match, video_request
from openskydive_bridge.runs_commands import Apps
from openskydive_bridge.scope import EveryApp
from openskydive_bridge.instant import plan

BROWSER = replace(FRONT, app="Google Chrome", title="Night trains - YouTube")
WATCH = "https://www.youtube.com/watch?v=abc"
# The rows of a page of the test's own, as a hosted Mac showed them.
SLIDER = ("209 slider (focusable, collapsed) Seek slider, Minimum: 0, Maximum: 300, "
          'Range description: 0 minutes {now} seconds of 5 minutes 0 seconds, Value: {now}, Actions: "AXShowMenu"')
VOLUME = "210 slider (focusable) Volume, Minimum: 0, Maximum: 100, Range description: 80% volume, Value: 80"
FIELD = "213 text entry area (text-input, collapsed) Value: abc"


def window(now: int, *, url: str = WATCH, focus: int = 206, rows: tuple[str, ...] = (VOLUME, FIELD), slider: str = SLIDER) -> str:
    lines = ("206 HTML content (collapsed) Night trains, Value: \"\"", slider.format(now=now), *rows)
    return (f"Window 0, App: \"Google Chrome\" (window scope); computer.app('instance:A:0').read(window=0).\nTree: full\n"
            f"Reported AX focus in window 0 at capture: element {focus}.\n187 standard window Night trains - YouTube, Document: {url}, Actions: \"AXRaise\"\n"
            + "".join(f"\t{line}\n" for line in lines))


class Watching(Shop):
    """YouTube with a video at ``now``. ``step``: how far one key moves it; ``fails``: which press the driver refuses."""

    def __init__(self, now: int, *, step: int = 10, fails: int = 0, effect: str = "Effect: none", **page: object) -> None:
        super().__init__()
        self.now, self.step, self.fails, self.effect, self.page = now, step, fails, effect, page
        self.keys: list[str] = []
        self.windows: set[str] = set()

    async def call(self, title: str, code: str, **allowed: object) -> Mapping[str, object]:
        self.codes.append(code)
        if "press_key" not in code:
            return {"content": [{"type": "text", "text": self._shown(code)}], "isError": False}
        shown = []
        for line in code.splitlines():
            if press := re.search(r'press_key\("(.)", window=(\d+)', line):
                if len(self.keys) + 1 == self.fails:
                    return {"content": [{"type": "text", "text": "\n".join([*shown, "ComputerUseError", self.effect])}], "isError": True}
                self.keys.append(press[1])
                self.windows.add(press[2])
                self.now = {"l": self.now + self.step, "j": max(0, self.now - self.step), "0": 0 if self.step else self.now}[press[1]]
            else:
                shown.append(MARKER_PRESSED if MARKER_PRESSED in line else MARKER_SENT)
        return {"content": [{"type": "text", "text": "\n".join(shown)}], "isError": False}

    def _shown(self, code: str) -> str:
        if "list_apps" in code:
            return "app=3 'Google Chrome' (running)"
        if ".element(209)" in code:
            return f"Element 209:\nTree: full\n{SLIDER.format(now=self.now)}"
        return "INSTANT_BINDING app_id=3 window_ref=0\n" + window(self.now, **self.page)


@pytest.mark.parametrize("words, keys", (
    ("skip 10 seconds", ("l",)), ("快进30秒", ("l",) * 3), ("skip 1 minute", ("l",) * 6), ("go back 20 seconds", ("j", "j")), ("start over", ("0",)),
    ("skip 15 seconds", None), ("skip 70 seconds", None), ("go back 5 seconds", None), ("go to 2:30", None), ("go to 0:01", None), ("full screen", None),
))
def test_only_what_the_keys_do_exactly_is_done_with_them(words: str, keys: tuple[str, ...] | None) -> None:
    assert keys_for(video_request(words, None)) == keys
    intent = match(words)
    assert (intent is not None and intent.action == "site_keys") is (keys is not None)


@pytest.mark.parametrize("platform, starts", (("darwin", True), ("win32", False), ("linux", False)))
def test_it_is_for_macos_and_begins_with_a_look(platform: str, starts: bool) -> None:
    step = plan("skip 30 seconds", target=replace(BROWSER, program="chrome"), scope=EveryApp(), platform=platform)
    assert (step is not None) is starts
    assert step is None or ("press_key" not in step.code and step.title == "Skip the video forward by 0:30")


@pytest.mark.parametrize("row, found", (
    (SLIDER.format(now=10), (10, 300)), ('9 slider Seek, Minimum: 0, Maximum: 7384, Range description: "1 h, 2 min, 3 s / 2 h, 3 min, 4 s", Value: 3723', (3723, 7384)),
    ("9 slider 进度, Minimum: 0, Maximum: 300, Range description: 1分5秒（共5分0秒）, Value: 65", (65, 300)),
    (VOLUME, None), (SLIDER.format(now=10).replace("Value: 10", "Value: 11"), None), (SLIDER.format(now=10).replace("Maximum: 300", "Maximum: 301"), None),
    ("9 slider Seek, Minimum: 0, Maximum: 300, Range description: 10 seconds of 5 minutes 0 seconds, Value: 10", (10, 300)), ("9 slider Seek, Minimum: 0, Maximum: 3600, Range description: 5 minutes of 1 hour 0 minutes, Value: 300", None), ("9 button Seek", None),
))
def test_the_place_that_a_slider_shows(row: str, found: tuple[int, int] | None) -> None:
    shown = progress(row.partition(" ")[2])
    assert ((shown.now, shown.end) if shown else None) == found


@pytest.mark.parametrize("page, found", (
    ({}, True), ({"focus": 209}, True), ({"focus": 213}, False), ({"focus": 999}, False), ({"focus": 210}, False),
    ({"focus": 214, "rows": ("214 button Like",)}, True), ({"focus": 214, "rows": ("214 container (text-input) Add a comment",)}, False),
    ({"url": "https://www.youtube.com/"}, False), ({"url": "https://example.org/?u=https://www.youtube.com/watch?v=a"}, False), ({"url": "https://www.youtube.com.example.org/watch?v=a"}, False),
    ({"rows": (SLIDER.format(now=3).replace("209", "215"),)}, False), ({"slider": "209 button Play"}, False),
))
def test_the_keys_are_only_for_one_player_with_no_field_in_use(page: dict[str, object], found: bool) -> None:
    slider = video_slider(window(20, **page))
    assert (slider.number if slider else None) == (209 if found else None)


def test_a_page_that_was_not_read_whole_or_has_no_known_focus_has_no_player() -> None:
    assert video_slider(window(20).replace("Tree: full\n", "")) is None
    assert video_slider(re.sub("Reported AX focus.*\n", "", window(20))) is None


@pytest.mark.parametrize("seconds, most", ((0.0, 1.0), (1.5, 4.0)))
def test_a_video_can_have_played_on_at_double_speed(seconds: float, most: float) -> None:
    assert can_have_played(seconds) == most


@pytest.mark.asyncio
async def test_a_key_that_did_nothing_near_the_start_is_not_called_a_move() -> None:
    assert (await said("start over", Watching(3, step=0), front=lambda: BROWSER))[0] == "Shortcut sent."


@pytest.mark.asyncio
@pytest.mark.parametrize("words, keys, answer", (
    ("skip 30 seconds", "lll", "The video is at 0:50."), ("后退10秒", "j", "视频现在在 0:10。"), ("go back 30 seconds", "jjj", "The video is at 0:00."), ("从头播放", "0", "视频现在在 0:00。"),
))
async def test_the_keys_move_it_and_the_slider_says_where_it_is(words: str, keys: str, answer: str) -> None:
    desktop = Watching(20)
    assert await said(words, desktop, front=lambda: BROWSER) == (answer, [], [])
    assert "".join(desktop.keys) == keys and desktop.windows == {"0"}


@pytest.mark.asyncio
@pytest.mark.parametrize("words, answer", (("skip 30 seconds", "Shortcut sent."), ("快进30秒", "已发送快捷键。")))
async def test_a_video_that_was_not_seen_to_move_is_not_called_moved(words: str, answer: str) -> None:
    desktop = Watching(20, step=0)
    assert await said(words, desktop, front=lambda: BROWSER) == (answer, [], [])
    assert desktop.keys == ["l"] * 3


@pytest.mark.asyncio
@pytest.mark.parametrize("step, answer", ((14, "The video is at 0:34."), (17, "Shortcut sent."), (8, "The video is at 0:28."), (5, "Shortcut sent.")))
async def test_a_place_that_is_not_near_is_not_told(step: int, answer: str) -> None:
    assert (await said("skip 10 seconds", Watching(20, step=step), front=lambda: BROWSER))[0] == answer


@pytest.mark.asyncio
@pytest.mark.parametrize("desktop", (Watching(20, focus=213), Watching(20, url="https://example.org/"), Watching(20, slider=SLIDER.replace("Seek slider, Minimum: 0, Maximum: 300", "Seek slider, Minimum: 0, Maximum: 40").replace("5 minutes 0", "0 minutes 40"))))
async def test_a_field_in_use_another_site_or_a_time_past_the_end_sends_no_key(desktop: Watching) -> None:
    _, asked, model = await said("skip 30 seconds", desktop, front=lambda: BROWSER)
    assert (desktop.keys, asked, len(model)) == ([], [], 1) and "skip 30 seconds" in model[0]


@pytest.mark.asyncio
async def test_a_first_key_that_was_not_sent_leaves_it_to_the_model_and_a_later_one_does_not() -> None:
    first, later = Watching(20, fails=1), Watching(20, fails=2)
    assert len((await said("skip 30 seconds", first, front=lambda: BROWSER))[2]) == 1 and first.keys == []
    summary, _, model = await said("skip 30 seconds", later, front=lambda: BROWSER)
    assert model == [] and later.keys == ["l"] and "Seek slider" in summary


@pytest.mark.asyncio
async def test_a_field_that_gets_the_keyboard_after_the_look_gets_no_key() -> None:
    desktop = Watching(20)
    look = desktop._shown

    def later(code: str) -> str:
        if ".read(" in code and len(desktop.codes) > 1:
            desktop.page = {"focus": 213}
        return look(code)

    desktop._shown = later
    _, _, model = await said("skip 30 seconds", desktop, front=lambda: BROWSER)
    assert desktop.keys == [] and model == []


@pytest.mark.asyncio
@pytest.mark.parametrize("quiet", (True, False))
async def test_no_model_is_asked_beside_it(monkeypatch: pytest.MonkeyPatch, quiet: bool) -> None:
    monkeypatch.setattr(session_mod, "PLATFORM", "darwin")
    monkeypatch.setattr(aimed_agent, "supports_press_key_observe_none", lambda: quiet)
    desktop = Watching(20)
    assert await command("skip 30 seconds", Judge(SILENT, SILENT), desktop, front=BROWSER, apps=lambda: Apps(open=False)) == ([], [])
    assert desktop.keys == ["l"] * 3
    assert any('observe="none"' in code for code in desktop.codes) is quiet
