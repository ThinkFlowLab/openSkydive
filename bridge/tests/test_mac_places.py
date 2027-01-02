import asyncio
import contextlib
import io
import plistlib
import subprocess
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from types import SimpleNamespace

import pytest

from openskydive_bridge import local_agent, mac_places
from openskydive_bridge.arbiter import voice_soft_hold
from openskydive_bridge.driver_connection import RESET_TOOL, DriverConnection
from openskydive_bridge.open_first import PLACES
from openskydive_bridge.protocol import Command
from openskydive_bridge.real_desktop import ComputerUseDesktop
from openskydive_bridge.scope import OneApp
from tests.test_instant import FakeDesktop
from tests.test_local_answers import Told, _wait_for


@pytest.mark.parametrize("words,key", [
    ("打开下载文件夹", "downloads"), ("open Downloads", "downloads"), ("打开文稿文件夹", "documents"), ("打开文档文件夹", "documents"),
    ("打开桌面文件夹", "desktop-folder"), ("打开图片文件夹", "pictures"), ("打开音乐文件夹", "music"), ("打开影片文件夹", "videos"),
    ("open the Movies folder", "videos"), ("打开个人文件夹", "home-folder"), ("打开应用程序文件夹", "applications"),
    ("Please open the Applications folder.", "applications"), ("打开 Wi-Fi 设置", "settings-wifi"), ("打开WLAN设置", "settings-wifi"),
    ("打开无线局域网设置", "settings-wifi"), ("open Wi-Fi settings", "settings-wifi"), ("打开网络设置", "settings-network"),
    ("打开VPN设置", "settings-vpn"), ("打开蓝牙设置", "settings-bluetooth"), ("打开打印机设置", "settings-printers"),
    ("打开打印机与扫描仪设置", "settings-printers"), ("打开鼠标设置", "settings-mouse"), ("打开显示器设置", "settings-display"),
    ("打开显示设置", "settings-display"), ("open display settings", "settings-display"), ("打开声音设置", "settings-sound"),
    ("打开通知设置", "settings-notifications"), ("打开电池设置", "settings-power"), ("打开储存空间设置", "settings-storage"),
    ("打开墙纸设置", "settings-background"), ("打开壁纸设置", "settings-background"), ("打开登录项设置", "settings-startup-apps"),
    ("打开日期与时间设置", "settings-date-time"), ("打开语言与地区设置", "settings-language"), ("打开麦克风隐私设置", "settings-microphone"),
    ("打开摄像头隐私设置", "settings-camera"), ("打开软件更新设置", "settings-update"), ("打开关于本机设置", "settings-about"),
])
def test_what_a_mac_opens_by_name(words: str, key: str) -> None:
    assert mac_places.asked(words, first=True) == key


@pytest.mark.parametrize("words", [
    "打开蓝牙", "打开 Wi-Fi", "打开声音", "打开下载", "打开音乐", "打开应用程序", "打开系统设置", "打开设置", "open Settings",
    "打开废纸篓文件夹", "open the recycle bin folder", "open the this PC folder", "打开代理设置", "打开应用设置", "打开账户设置",
    "打开任务栏设置", "打开颜色设置", "打开Windows更新", "open Windows Update", "打开系统信息页面", "打开下载设置", "打开蓝牙文件夹",
    "打开 Wi-Fi 设置然后关掉 Wi-Fi", "open Wi-Fi settings and turn it off", "不要打开显示设置", "how do I open display settings",
])
def test_what_is_still_for_the_planner(words: str) -> None:
    assert mac_places.asked(words, first=True) is None


def test_after_another_request_a_name_an_app_may_share_is_for_the_planner() -> None:
    for words in ("打开显示设置", "打开声音设置", "打开网络设置", "打开软件更新设置", "打开麦克风隐私设置"):
        assert mac_places.asked(words, first=False) is None
    assert mac_places.asked("打开 Wi-Fi 设置", first=False) == "settings-wifi"
    assert mac_places.asked("打开蓝牙设置", first=False) == "settings-bluetooth"


def test_after_another_request_only_the_folder_names_a_mac_already_opened_still_do() -> None:
    for words in ("打开下载文件夹", "打开文档文件夹", "打开桌面文件夹", "打开图片文件夹", "打开音乐文件夹", "打开视频文件夹",
                  "打开个人文件夹", "open the Documents folder"):
        assert mac_places.asked(words, first=False)
    for words in ("打开文稿文件夹", "打开影片文件夹", "open the Movies folder", "打开应用程序文件夹", "open the Applications folder"):
        assert mac_places.asked(words, first=False) is None


def test_every_page_is_one_of_the_places() -> None:
    assert set(mac_places.PAGES) <= set(PLACES)


def window(title: str | None, ref: int = 1, front: bool = True) -> SimpleNamespace:
    return SimpleNamespace(window_ref=ref, title=title, app_is_foreground=front)


class Driver(FakeDesktop):
    """The driver's list of System Settings' windows: none before the page is opened, then each of ``after`` in turn and
    the last one again. Each is a title (one window, in front) or a list of windows."""

    def __init__(self, *after: object, broken: bool = False, delay: float = 0.0) -> None:
        super().__init__()
        self.after, self.broken, self.delay = list(after), broken, delay
        self.places: Places | None = None

    async def call(self, title: str, code: str, **_: object) -> Mapping[str, object]:
        self.calls.append((title, code))
        if self.broken:
            return {"content": [{"type": "text", "text": "no driver"}], "isError": True}
        windows: list = []
        if self.places.opened:
            await asyncio.sleep(self.delay)
            shown = self.after.pop(0) if len(self.after) > 1 else self.after[0]
            windows = shown if isinstance(shown, list) else [window(shown)]
        computer = SimpleNamespace(list_windows=lambda app_name: SimpleNamespace(windows=tuple(windows)))
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            exec(code, {"computer": computer})  # noqa: S102 - the bridge's own code
        return {"content": [{"type": "text", "text": printed.getvalue()}], "isError": False}


class Places:
    def __init__(self, *, opens: bool = True, there: bool = True, fails: Exception | None = None,
                 during: Callable[[], None] | None = None) -> None:
        self.opens, self.there, self.fails, self.during = opens, there, fails, during
        self.opened: list[str] = []
        self.asked_for: list[str] = []
        self.permissions: list[Callable[[], bool]] = []

    def open(self, key: str, allowed: Callable[[], bool]) -> bool:
        assert threading.current_thread() is not threading.main_thread()
        self.permissions.append(allowed)
        if not allowed():
            return False
        self.opened.append(key)
        if self.during:
            self.during()
        if self.fails:
            raise self.fails
        return self.opens

    def has_page(self, key: str) -> bool:
        assert threading.current_thread() is not threading.main_thread()
        self.asked_for.append(key)
        return self.there


def told(places: Places, driver: Driver, **settings: object) -> Told:
    app = Told(**settings)  # type: ignore[arg-type]
    app.desktop = driver
    driver.places = places
    app.session._driving = replace(app.session._driving, desktop=driver)
    app.session.use_mac_places(places)
    app.session.use_folders(lambda key, allowed: pytest.fail("opened a folder the old way"))
    return app


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mac_places, "SHOWS_WITHIN_S", 0.3)


@pytest.mark.asyncio
@pytest.mark.parametrize("words,key,said", [
    ("打开下载文件夹", "downloads", "正在打开“下载”文件夹。"),
    ("open the Applications folder", "applications", "Opening “Applications”."),
    ("打开影片文件夹", "videos", "正在打开“视频”文件夹。"),
])
async def test_a_folder_is_said_to_be_opening_and_no_window_is_read(words: str, key: str, said: str) -> None:
    places, driver = Places(), Driver("下载")
    app = await told(places, driver).says(words)
    assert (app.planner.queries, places.opened, driver.calls, app.said) == ([], [key], [], [said])
    assert "failed" not in app.kinds and not places.permissions[0]()


@pytest.mark.asyncio
@pytest.mark.parametrize("words,key,title,said", [
    ("打开 Wi-Fi 设置", "settings-wifi", "Wi\u2011Fi", "正在打开Wi-Fi 设置。"),
    ("open display settings", "settings-display", "Displays", "Opening “display settings”."),
    ("打开打印机设置", "settings-printers", "打印机与扫描仪", "正在打开打印机与扫描仪设置。"),
])
async def test_a_page_is_said_to_be_opening_once_its_title_shows(words: str, key: str, title: str, said: str) -> None:
    places, driver = Places(), Driver(title)
    app = await told(places, driver).says(words)
    assert (app.planner.queries, places.opened, app.said) == ([], [key], [said])
    assert len(driver.calls) == 1 and "app_name='System Settings'" in driver.calls[0][1]
    assert "failed" not in app.kinds and not places.permissions[0]()


@pytest.mark.asyncio
async def test_a_title_that_comes_late_is_waited_for() -> None:
    places, driver = Places(), Driver("Displays", "Displays", "Sound")
    app = await told(places, driver).says("打开声音设置")
    assert (app.planner.queries, app.said, len(driver.calls)) == ([], ["正在打开声音设置。"], 3)


# What the second review found: nothing is called open, no window is brought forward, and no read goes late.


@pytest.mark.asyncio
async def test_a_folder_window_that_was_out_of_sight_before_is_not_called_opened() -> None:
    app = await told(Places(), Driver([window("下载", 8)])).says("打开下载文件夹")
    assert (app.planner.queries, app.said) == ([], ["正在打开“下载”文件夹。"])


@pytest.mark.asyncio
async def test_a_window_that_another_may_cover_is_not_called_opened() -> None:
    app = await told(Places(), Driver("显示器")).says("打开显示设置")
    assert (app.planner.queries, app.said) == ([], ["正在打开显示器设置。"])


@pytest.mark.asyncio
async def test_a_page_counts_when_its_window_is_behind_another_app() -> None:
    windows = [window(None, 1, front=False), window("Wi-Fi", 2, front=False)]
    app = await told(Places(), Driver(windows)).says("打开 Wi-Fi 设置")
    assert (app.planner.queries, app.said) == ([], ["正在打开Wi-Fi 设置。"])


def _held_planner(app: Told) -> tuple[asyncio.Event, asyncio.Event]:
    """The planner says when it has the request, and answers once it is let go."""
    handed, finish, planned = asyncio.Event(), asyncio.Event(), app.planner.run

    async def planner(*args: object) -> str:
        handed.set()
        await finish.wait()
        return await planned(*args)

    app.planner.run = planner
    return handed, finish


@pytest.mark.asyncio
async def test_a_read_still_waiting_for_the_driver_at_the_limit_is_not_sent() -> None:
    places, driver = Places(), Driver("Wi-Fi")
    app = told(places, driver)
    handed, finish = _held_planner(app)
    async with app.session._own_calls:  # another call of the driver holds its turn
        await app.session.handle(Command("start", {"task": "t", "text": "打开 Wi-Fi 设置", "mode": "act"}))
        await asyncio.wait_for(handed.wait(), 5)
    await asyncio.wait_for(app.session._own_call, 2)
    sent = list(driver.calls)
    finish.set()
    await _wait_for(app._events, "done", "failed", "incomplete")
    await app.session.close()
    assert places.opened == ["settings-wifi"] and sent == []


@pytest.mark.asyncio
@pytest.mark.parametrize("halt", [
    lambda session: session.arrived(Command("pause", {"task": "t"})),
    lambda session: session.arrived(Command("stop", {"task": "t", "mode": "act"})),
    lambda session: session._arbiter.signal(voice_soft_hold()),  # the person starts to say something else
], ids=["pause", "stop", "speaking"])
async def test_a_read_waiting_for_the_driver_is_not_sent_once_the_task_is_halted(halt: Callable,
                                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mac_places, "SHOWS_WITHIN_S", 5.0)
    places, driver = Places(), Driver("Wi-Fi")
    app = told(places, driver)
    async with app.session._own_calls:
        await app.session.handle(Command("start", {"task": "t", "text": "打开 Wi-Fi 设置", "mode": "act"}))
        async with asyncio.timeout(2):
            while app.session._own_call is None:
                await asyncio.sleep(0.01)
        halt(app.session)
    await asyncio.wait_for(app.session._own_call, 2)
    await app.session.close()
    assert places.opened == ["settings-wifi"] and not driver.calls and not app.planner.queries


# What the third review found: a read that the desktop already has, while the driver is still starting, went late.


@dataclass(frozen=True)
class _Config:
    env: dict


class Starting:
    """The library's connection, its server still starting: ``ready`` ends that, ``answer`` lets a sent call return and
    ``sent`` is what reached the server. ``ComputerUseDesktop`` and ``DriverConnection``, the real ones, stand before it."""

    def __init__(self) -> None:
        self.config = _Config({})
        self._task = None
        self.starting, self.ready, self.answer = asyncio.Event(), asyncio.Event(), asyncio.Event()
        self.resetting, self.reset_done = asyncio.Event(), asyncio.Event()
        self.sent: list[str] = []
        self.answered = 0

    async def start(self) -> None:
        self.starting.set()
        await self.ready.wait()

    async def call(self, name: str, arguments: dict, **_: object) -> object:
        from mcp.types import CallToolResult, TextContent

        if name == RESET_TOOL:
            self.resetting.set()
            await self.reset_done.wait()
            self._needs_reset = False
            return CallToolResult(content=[])
        self.sent.append(arguments["code"])
        await self.answer.wait()
        self.answered += 1
        return CallToolResult(content=[TextContent(type="text", text="page shown: True")])


def _starting(app: Told) -> Starting:
    pytest.importorskip("mcp")
    inner, desktop = Starting(), ComputerUseDesktop()
    desktop._connection = DriverConnection(inner)
    app.session._driving = replace(app.session._driving, desktop=desktop)
    return inner


async def _over(app: Told) -> None:
    await asyncio.wait_for(app.session._own_call, 2)
    if worker := app.session._worker:
        await asyncio.wait_for(asyncio.gather(worker, return_exceptions=True), 2)


def _command(session: object, action: str) -> Command:
    command = Command(action, {"task": "t", "mode": "act"})
    session.arrived(command)
    return command


HALTS = ["pause", "stop", "speaking"]


async def _halt(app: Told, how: str) -> None:
    if how == "speaking":
        assert app.session._voice_hands().soft_hold()
    else:
        await app.session.handle(_command(app.session, how))


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["time limit", *HALTS])
async def test_a_read_is_not_sent_when_the_driver_is_ready_only_after_it_may_go(how: str,
                                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mac_places, "SHOWS_WITHIN_S", 0.1 if how == "time limit" else 5.0)
    app = told(Places(), Driver("Wi-Fi"))
    inner = _starting(app)
    inner.answer.set()
    await app.session.handle(Command("start", {"task": "t", "text": "打开 Wi-Fi 设置", "mode": "act"}))
    await asyncio.wait_for(inner.starting.wait(), 2)
    if how == "time limit":
        await _wait_for(app._events, "done", "failed", "incomplete")
    else:
        await _halt(app, how)
    inner.ready.set()
    await _over(app)
    await app.session.close()
    assert inner.sent == [] and len(app.planner.queries) == (1 if how == "time limit" else 0)


@pytest.mark.asyncio
async def test_a_read_is_sent_once_the_driver_is_ready_in_time(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mac_places, "SHOWS_WITHIN_S", 5.0)
    app = told(Places(), Driver("Wi-Fi"))
    inner = _starting(app)
    inner.answer.set()
    await app.session.handle(Command("start", {"task": "t", "text": "打开 Wi-Fi 设置", "mode": "act"}))
    await asyncio.wait_for(inner.starting.wait(), 2)
    inner.ready.set()
    ended = await _wait_for(app._events, "done", "failed", "incomplete")
    await app.session.close()
    assert len(inner.sent) == 1 and ended.fields["summary"] == "正在打开Wi-Fi 设置。" and not app.planner.queries


@pytest.mark.asyncio
@pytest.mark.parametrize("how", HALTS)
async def test_a_read_already_sent_ends_as_any_other(how: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mac_places, "SHOWS_WITHIN_S", 5.0)
    app = told(Places(), Driver("Wi-Fi"))
    inner = _starting(app)
    inner.ready.set()
    await app.session.handle(Command("start", {"task": "t", "text": "打开 Wi-Fi 设置", "mode": "act"}))
    async with asyncio.timeout(2):
        while not inner.sent:
            await asyncio.sleep(0.01)
    await _halt(app, how)
    inner.answer.set()
    await _over(app)
    await app.session.close()
    assert (len(inner.sent), inner.answered, app.session._own_call.exception()) == (1, 1, None)
    assert not app.planner.queries


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["in time", "stop"])
async def test_a_reset_the_library_owes_is_done_before_the_read_is_asked_about(how: str,
                                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mac_places, "SHOWS_WITHIN_S", 5.0)
    app = told(Places(), Driver("Wi-Fi"))
    inner = _starting(app)
    inner._needs_reset = True
    inner.ready.set()
    inner.answer.set()
    await app.session.handle(Command("start", {"task": "t", "text": "打开 Wi-Fi 设置", "mode": "act"}))
    await asyncio.wait_for(inner.resetting.wait(), 2)
    if how == "stop":
        await _halt(app, how)
    inner.reset_done.set()
    await _over(app)
    await app.session.close()
    assert not inner._needs_reset and len(inner.sent) == (how == "in time") and not app.planner.queries


@pytest.mark.asyncio
async def test_a_read_is_not_sent_while_an_activity_turn_is_still_ending() -> None:
    app = told(Places(), Driver("Wi-Fi"))
    inner = _starting(app)
    inner.ready.set()
    inner.answer.set()
    inner._lock = asyncio.Lock()  # the library's own, which the end of a turn holds
    async with inner._lock:
        await app.session.handle(Command("start", {"task": "t", "text": "打开 Wi-Fi 设置", "mode": "act"}))
        await _wait_for(app._events, "done", "failed", "incomplete")
    await app.session.close()
    assert inner.sent == [] and len(app.planner.queries) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("driver", [
    Driver("打印机与扫描仪"),  # the Mouse page does not open without a mouse, and Settings stays on its page
    Driver("鼠标", broken=True),
    Driver([]),
    Driver([window(None)]),
])
async def test_a_page_that_is_not_seen_goes_to_the_planner(driver: Driver) -> None:
    places = Places()
    app = await told(places, driver).says("打开鼠标设置")
    assert places.opened == ["settings-mouse"] and len(app.planner.queries) == 1
    query = app.planner.queries[0]
    assert "打开鼠标设置" in query and "mouse settings" in query and "did not see that page's title" in query
    assert app.said == ["Planner handled it."]


@pytest.mark.asyncio
async def test_a_driver_that_answers_after_the_limit_confirms_nothing() -> None:
    app = await told(Places(), Driver("声音", delay=0.6)).says("打开声音设置")
    assert app.said == ["Planner handled it."]


@pytest.mark.asyncio
@pytest.mark.parametrize("words,named", [("打开 Wi-Fi 设置", "Wi-Fi settings"), ("打开下载文件夹", "Downloads")])
@pytest.mark.parametrize("places", [{"opens": False}, {"fails": OSError()}, {"during": lambda: time.sleep(0.3)}],
                         ids=["refused", "error", "no answer"])
async def test_an_open_that_fails_goes_to_the_planner_as_maybe_asked_for(
        places: dict, words: str, named: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(local_agent, "ANSWERS_WITHIN_S", 0.1)
    driver = Driver("Wi-Fi")
    app = await told(Places(**places), driver).says(words)
    assert "failed" not in app.kinds and len(app.planner.queries) == 1 and not driver.calls
    query = app.planner.queries[0]
    assert words in query and f"may already have asked macOS to open {named} " in query


@pytest.mark.asyncio
async def test_a_stop_while_opening_hands_nothing_to_the_planner() -> None:
    loop, done = asyncio.get_running_loop(), asyncio.Event()

    async def stop() -> None:
        command = Command("stop", {"task": "t", "mode": "act"})
        app.session.arrived(command)
        await app.session.handle(command)
        done.set()

    places = Places(opens=False, during=lambda: asyncio.run_coroutine_threadsafe(stop(), loop).result(2))
    app = told(places, Driver("下载"))
    await app.session.handle(Command("start", {"task": "t", "text": "打开下载文件夹", "mode": "act"}))
    await asyncio.wait_for(done.wait(), 2)
    if worker := app.session._worker:
        await asyncio.wait_for(asyncio.gather(worker, return_exceptions=True), 2)
    await app.session.close()
    assert places.opened == ["downloads"] and not app.planner.queries


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["dry", "guide"])
@pytest.mark.parametrize("words,named", [("打开下载文件夹", "“下载”文件夹"), ("打开鼠标设置", "鼠标设置")])
async def test_a_preview_opens_reads_and_hands_over_nothing(mode: str, words: str, named: str) -> None:
    places, driver = Places(there=False), Driver("下载")
    app = await told(places, driver, mode=mode).says(words)
    assert not places.opened and not places.asked_for and not driver.calls and not app.planner.queries
    assert named in app.said[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("settings", [{"scope": OneApp("Notes")}, {"confirm_all": True}, {"instant": False}])
async def test_restricted_place_never_opens(settings: dict[str, object]) -> None:
    places = Places()
    app = told(places, Driver("Wi-Fi"), **settings)
    await app.says("打开 Wi-Fi 设置")
    assert not places.opened and app.planner.queries


@pytest.mark.asyncio
async def test_a_page_after_a_model_turn_is_the_planners() -> None:
    places = Places()
    app = await told(places, Driver("Displays")).says("what is on my screen?", "open display settings")
    assert not places.opened and len(app.planner.queries) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("places", [Places(there=False), Places(opens=False)], ids=["no such page", "not opened"])
async def test_after_a_place_went_to_the_planner_the_next_request_is_the_planners(places: Places) -> None:
    app = await told(places, Driver("下载")).says("打开鼠标设置", "打开下载文件夹")
    assert "downloads" not in places.opened and len(app.planner.queries) == 2


@pytest.mark.asyncio
async def test_a_page_of_another_name_than_an_apps_opens_in_a_follow_up() -> None:
    places = Places()
    app = await told(places, Driver("Wi-Fi")).says("打开下载文件夹", "打开 Wi-Fi 设置", "打开显示设置")
    assert places.opened == ["downloads", "settings-wifi"] and len(app.planner.queries) == 1


def test_a_mac_opens_pages_by_their_address_and_folders_as_before(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    folders: list[str] = []
    monkeypatch.setattr(mac_places, "launch", lambda command: calls.append(command) is None)
    monkeypatch.setattr(mac_places, "folder_opener", lambda platform: lambda key, allowed: folders.append(key) is None)
    places = mac_places.for_platform("darwin")
    assert places
    assert not places.open("settings-wifi", lambda: False) and not places.open("applications", lambda: False) and not calls
    assert places.open("settings-wifi", lambda: True) and places.open("applications", lambda: True) and places.open("videos", lambda: True)
    assert calls == [["/usr/bin/open", "x-apple.systempreferences:com.apple.wifi-settings-extension"],
                     ["/usr/bin/open", "-a", "Finder", "/Applications/"]]
    assert folders == ["videos"]
    for platform in ("linux", "win32"):
        assert mac_places.for_platform(platform) is None


@pytest.mark.asyncio
async def test_a_page_this_mac_does_not_have_goes_to_the_planner_at_once() -> None:
    places, driver = Places(there=False), Driver("鼠标")
    app = await told(places, driver).says("打开鼠标设置")
    assert places.asked_for == ["settings-mouse"] and not places.opened and not driver.calls
    assert len(app.planner.queries) == 1 and "打开鼠标设置" in app.planner.queries[0]
    assert "asked macOS" not in app.planner.queries[0]


def _device(*usages: tuple[int, int]) -> dict[str, object]:
    return {"DeviceUsagePairs": [{"DeviceUsagePage": page, "DeviceUsage": usage} for page, usage in usages]}


_KEYBOARD, _TRACKPAD = _device((1, 6)), _device((1, 2), (1, 1), (13, 5), (65280, 12))  # a trackpad also says it is a mouse


@pytest.mark.parametrize("devices,there", [
    ([_KEYBOARD, _TRACKPAD], False),
    ([_KEYBOARD, _TRACKPAD, _TRACKPAD], False),  # a Magic Trackpad beside the built-in one
    ([_TRACKPAD, _device((1, 2), (1, 1))], True),
    ([{"Product": "no usages"}, _device((1, 2))], True),
])
def test_the_mouse_page_is_there_only_with_a_mouse(devices: list[dict[str, object]], there: bool,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    listed = plistlib.dumps(devices)
    monkeypatch.setattr(mac_places.subprocess, "run", lambda *_, **__: subprocess.CompletedProcess([], 0, listed))
    assert mac_places.MacPlaces().has_page("settings-mouse") is there


@pytest.mark.parametrize("failure", [OSError(), subprocess.TimeoutExpired("ioreg", 1), b"", b"not a plist"])
def test_a_mac_that_cannot_list_its_devices_keeps_the_mouse_page(failure: object, monkeypatch: pytest.MonkeyPatch) -> None:
    def run(*_: object, **__: object) -> subprocess.CompletedProcess:
        if isinstance(failure, Exception):
            raise failure
        return subprocess.CompletedProcess([], 0, failure)

    monkeypatch.setattr(mac_places.subprocess, "run", run)
    assert mac_places.MacPlaces().has_page("settings-mouse")


def test_only_the_mouse_page_depends_on_the_devices(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mac_places.subprocess, "run", lambda *_, **__: pytest.fail("listed the devices"))
    places = mac_places.MacPlaces()
    assert all(places.has_page(key) for key in {*mac_places.PAGES, *mac_places.FOLDERS} - {"settings-mouse"})
