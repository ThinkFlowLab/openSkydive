import contextlib
import io
import plistlib
import subprocess
import threading
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path

import pytest

from openskydive_bridge import mac_places
from openskydive_bridge.open_first import PLACES
from openskydive_bridge.scope import OneApp
from tests.test_instant import FakeDesktop
from tests.test_local_answers import Told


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
    assert mac_places.asked("打开文稿文件夹", first=False) == "documents"


def test_every_page_is_one_of_the_places() -> None:
    assert set(mac_places.PAGES) <= set(PLACES)


class Driver(FakeDesktop):
    """The driver's answer to "is the front window's title one of these": runs the code on a window with this title."""

    def __init__(self, *titles: str, broken: bool = False) -> None:
        super().__init__()
        self.titles, self.broken = list(titles), broken

    async def call(self, title: str, code: str, **_: object) -> Mapping[str, object]:
        self.calls.append((title, code))
        if self.broken:
            return {"content": [{"type": "text", "text": "no driver"}], "isError": True}
        shown = self.titles.pop(0) if len(self.titles) > 1 else self.titles[0]
        window = type("Window", (), {"title": shown})
        computer = type("Computer", (), {"list_windows": staticmethod(lambda app_name: type("Catalog", (), {"windows": [window]}))})
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            exec(code, {"computer": computer})  # noqa: S102 - the bridge's own code
        return {"content": [{"type": "text", "text": printed.getvalue()}], "isError": False}


class Places:
    def __init__(self, *, opens: bool = True, front: bool = True, there: bool = True) -> None:
        self.opens, self.front, self.there = opens, front, there
        self.opened: list[str] = []
        self.looked: list[str] = []
        self.permissions: list[Callable[[], bool]] = []

    def open(self, key: str, allowed: Callable[[], bool]) -> bool:
        assert threading.current_thread() is not threading.main_thread()
        self.permissions.append(allowed)
        if not allowed():
            return False
        self.opened.append(key)
        return self.opens

    def has_page(self, key: str) -> bool:
        assert threading.current_thread() is not threading.main_thread()
        return self.there

    def in_front(self, app: str, wanted: Callable[[], bool]) -> bool:
        self.looked.append(app)
        return self.front and wanted()


def told(places: Places, driver: Driver, **settings: object) -> Told:
    app = Told(**settings)  # type: ignore[arg-type]
    app.desktop = driver
    app.session._driving = replace(app.session._driving, desktop=driver)
    app.session.use_mac_places(places)
    app.session.use_folders(lambda key, allowed: pytest.fail("opened a folder the old way"))
    return app


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mac_places, "SHOWS_WITHIN_S", 0.2)


@pytest.mark.asyncio
@pytest.mark.parametrize("words,key,title,application,said", [
    ("打开下载文件夹", "downloads", "下载", "Finder", "已打开“下载”文件夹。"),
    ("open the Applications folder", "applications", "Applications", "Finder", "Opened “Applications”."),
    ("打开 Wi-Fi 设置", "settings-wifi", "Wi\u2011Fi", "System Settings", "已打开Wi-Fi 设置。"),
    ("open display settings", "settings-display", "Displays", "System Settings", "Opened “display settings”."),
])
async def test_a_place_is_said_to_be_open_once_its_window_shows(words: str, key: str, title: str, application: str, said: str) -> None:
    places = Places()
    app = await told(places, Driver(title)).says(words)
    assert (app.planner.queries, places.opened, app.said) == ([], [key], [said])
    assert set(places.looked) == {application} and "failed" not in app.kinds
    assert not places.permissions[0]()


@pytest.mark.asyncio
async def test_a_title_that_comes_late_is_waited_for() -> None:
    places, driver = Places(), Driver("Displays", "Displays", "Sound")
    app = await told(places, driver).says("打开声音设置")
    assert (app.planner.queries, app.said, len(driver.calls)) == ([], ["已打开声音设置。"], 3)


@pytest.mark.asyncio
@pytest.mark.parametrize("places,driver", [
    (Places(), Driver("打印机与扫描仪")),  # the Mouse page does not open without a mouse, and Settings stays in front
    (Places(front=False), Driver("鼠标")),
    (Places(), Driver("鼠标", broken=True)),
])
async def test_what_cannot_be_confirmed_goes_to_the_planner(places: Places, driver: Driver) -> None:
    app = await told(places, driver).says("打开鼠标设置")
    assert places.opened == ["settings-mouse"] and len(app.planner.queries) == 1
    query = app.planner.queries[0]
    assert "打开鼠标设置" in query and "could not confirm" in query and "mouse settings" in query
    assert app.said == ["Planner handled it."]


@pytest.mark.asyncio
async def test_without_the_window_in_front_no_title_is_read() -> None:
    driver = Driver("鼠标")
    await told(Places(front=False), driver).says("打开鼠标设置")
    assert not driver.calls


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["dry", "guide"])
async def test_a_preview_opens_and_reads_nothing(mode: str) -> None:
    places, driver = Places(), Driver("下载")
    app = await told(places, driver, mode=mode).says("打开下载文件夹")
    assert not places.opened and not places.looked and not driver.calls and not app.planner.queries
    assert "“下载”文件夹" in app.said[0]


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
async def test_a_page_of_another_name_than_an_apps_opens_in_a_follow_up() -> None:
    places = Places()
    app = await told(places, Driver("下载", "Wi-Fi")).says("打开下载文件夹", "打开 Wi-Fi 设置", "打开显示设置")
    assert places.opened == ["downloads", "settings-wifi"] and len(app.planner.queries) == 1


@pytest.mark.asyncio
async def test_an_unsuccessful_open_stops_the_command() -> None:
    places, driver = Places(opens=False), Driver("下载")
    app = await told(places, driver).says("打开下载文件夹")
    assert not app.planner.queries and "failed" in app.kinds and not driver.calls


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


def test_a_folder_goes_by_its_name_in_each_language_of_the_system(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for language, name in (("zh_CN", "影片"), ("fr", "Séquences")):
        (tmp_path / f"{language}.lproj").mkdir()
        (tmp_path / f"{language}.lproj" / "SystemFolderLocalizations.strings").write_bytes(plistlib.dumps({"Movies": name}))
    (tmp_path / "broken.lproj").mkdir()
    (tmp_path / "broken.lproj" / "SystemFolderLocalizations.strings").write_bytes(b"not a plist")
    monkeypatch.setattr(mac_places, "LOCALIZATIONS", tmp_path)
    assert mac_places.titles("videos") == {"movies", "影片", "séquences"}
    monkeypatch.setattr(mac_places, "LOCALIZATIONS", tmp_path / "none")
    assert mac_places.titles("videos") == {"movies"}
    assert mac_places.titles("settings-printers") == {"printers&scanners", "打印机与扫描仪"}


@pytest.mark.asyncio
async def test_a_page_this_mac_does_not_have_goes_to_the_planner_at_once() -> None:
    places, driver = Places(there=False), Driver("鼠标")
    app = await told(places, driver).says("打开鼠标设置")
    assert not places.opened and not places.looked and not driver.calls
    assert len(app.planner.queries) == 1 and "打开鼠标设置" in app.planner.queries[0]
    assert "could not confirm" not in app.planner.queries[0]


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
