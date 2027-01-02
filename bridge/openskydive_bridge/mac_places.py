"""Folders and System Settings pages that macOS opens by name, with no model. The names and the rules about them are those
of ``open_first.PLACES``, and what macOS itself calls the same places. Once macOS takes the request, the place is said to
be opening, as for any folder command. For a page the driver is asked too whether System Settings then has a window with
the page's title, since an update of macOS may change a page's address: if that is not seen, the task's model looks."""

import asyncio
import plistlib
import subprocess
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from threading import Event
from typing import NamedTuple, Protocol

from . import open_first
from .agent_port import Authorize, OnEvent
from .computer_browser import launch
from .computer_folders import MAC_FOLDERS, folder_opener
from .local_agent import CommandPreview, LocalAccess, PermissionAgent, _in_time
from .messages import Message


class Page(NamedTuple):
    pane: str  # what System Settings is asked for
    titles: tuple[str, ...]  # what its window is called, in English and in Chinese
    english: str
    chinese: str
    also: tuple[str, ...] = ()  # what a Mac calls it, besides the names in PLACES


_PRIVACY = "com.apple.settings.PrivacySecurity.extension?Privacy_"
PAGES = {
    "settings-wifi": Page("com.apple.wifi-settings-extension", ("Wi-Fi", "WLAN", "无线局域网"), "Wi-Fi settings", "Wi-Fi 设置",
                          ("无线局域网设置",)),
    "settings-network": Page("com.apple.Network-Settings.extension", ("Network", "网络"), "network settings", "网络设置"),
    "settings-vpn": Page("com.apple.NetworkExtensionSettingsUI.NESettingsUIExtension", ("VPN",), "VPN settings", "VPN 设置"),
    "settings-bluetooth": Page("com.apple.BluetoothSettings", ("Bluetooth", "蓝牙"), "Bluetooth settings", "蓝牙设置"),
    "settings-printers": Page("com.apple.Print-Scan-Settings.extension", ("Printers & Scanners", "打印机与扫描仪"),
                              "printer settings", "打印机与扫描仪设置", ("打印机与扫描仪设置",)),
    "settings-mouse": Page("com.apple.Mouse-Settings.extension", ("Mouse", "鼠标"), "mouse settings", "鼠标设置"),
    "settings-display": Page("com.apple.Displays-Settings.extension", ("Displays", "显示器"), "display settings", "显示器设置",
                             ("displays settings", "显示器设置")),
    "settings-sound": Page("com.apple.Sound-Settings.extension", ("Sound", "声音"), "sound settings", "声音设置"),
    "settings-notifications": Page("com.apple.Notifications-Settings.extension", ("Notifications", "通知"),
                                   "notification settings", "通知设置"),
    "settings-power": Page("com.apple.Battery-Settings.extension", ("Battery", "电池"), "battery settings", "电池设置",
                           ("battery settings", "电池设置")),
    "settings-storage": Page("com.apple.settings.Storage", ("Storage", "储存空间"), "storage settings", "储存空间设置",
                             ("储存空间设置",)),
    "settings-background": Page("com.apple.Wallpaper-Settings.extension", ("Wallpaper", "墙纸"), "wallpaper settings", "墙纸设置",
                                ("wallpaper settings", "墙纸设置", "壁纸设置")),
    "settings-startup-apps": Page("com.apple.LoginItems-Settings.extension",
                                  ("Login Items & Extensions", "Login Items", "登录项与扩展", "登录项"), "login items settings",
                                  "登录项设置", ("login items settings", "登录项设置", "登录项与扩展设置")),
    "settings-date-time": Page("com.apple.Date-Time-Settings.extension", ("Date & Time", "日期与时间"), "date and time settings",
                               "日期与时间设置", ("日期与时间设置",)),
    "settings-language": Page("com.apple.Localization-Settings.extension", ("Language & Region", "语言与地区"),
                              "language and region settings", "语言与地区设置",
                              ("language and region settings", "语言与地区设置")),
    "settings-microphone": Page(_PRIVACY + "Microphone", ("Microphone", "麦克风"), "microphone privacy settings", "麦克风隐私设置"),
    "settings-camera": Page(_PRIVACY + "Camera", ("Camera", "摄像头", "相机"), "camera privacy settings", "摄像头隐私设置",
                            ("摄像头隐私设置",)),
    "settings-update": Page("com.apple.Software-Update-Settings.extension", ("Software Update", "软件更新"),
                            "software update settings", "软件更新设置", ("software update settings", "软件更新设置")),
    "settings-about": Page("com.apple.SystemProfiler.AboutExtension", ("About", "关于本机"), "About settings", "“关于本机”设置",
                           ("about settings", "关于本机设置")),
}
FOLDERS = {*MAC_FOLDERS, "home-folder", "applications"}
_CHINESE_FOLDERS = {"applications": "“应用程序”文件夹"}
_FOLDER_NAMES = {"documents": ("文稿文件夹",), "videos": ("影片文件夹", "movies folder"),
                 "applications": ("应用程序文件夹", "applications folder")}


def _names() -> dict[tuple[str, str], str]:
    folders = {open_first.name_and_kind(name): key for key, names in _FOLDER_NAMES.items() for name in names}
    pages = {open_first.name_and_kind(name): key for key, page in PAGES.items()
             for name in (open_first.PLACES[key].english, open_first.PLACES[key].chinese, *page.also)}
    # A Settings page always takes the word "settings": "打开蓝牙" may ask to turn Bluetooth on.
    return folders | {(name, kind): key for (name, kind), key in pages.items() if kind == "settings"}


_NAMES = _names()


def asked(words: str, first: bool) -> str | None:
    """The folder or page that the whole of these words asks a Mac to open, or None. ``first``: this request starts its
    conversation. Later, the folder names that a Mac already opened this way still do. Of the other names, only one that
    can mean nothing of an app's own (as on Windows)."""
    if key := open_first.known_folder(words):
        return key if key in FOLDERS else None
    if (name := open_first.opened_name(words)) is None:
        return None
    key = _NAMES.get(open_first.name_and_kind(name))
    # "Software update settings" is a page of many apps too: only Windows' name for it is Windows' alone.
    if first or key in PAGES and open_first.PLACES[key].only_windows and key != "settings-update":
        return key
    return None


def _has_mouse(devices: list) -> bool:
    """Whether one of the HID devices is a mouse. A trackpad says it is one as well, and also that it is a touch pad."""
    usages = ({(pair.get("DeviceUsagePage"), pair.get("DeviceUsage")) for pair in device.get("DeviceUsagePairs") or ()}
              for device in devices)
    return any((1, 2) in one and (13, 5) not in one for one in usages)


class Places(Protocol):
    def has_page(self, key: str) -> bool: ...

    def open(self, key: str, allowed: Callable[[], bool]) -> bool: ...


class MacPlaces:
    def __init__(self) -> None:
        self._folder = folder_opener("darwin")

    def has_page(self, key: str) -> bool:
        """False only for a page that macOS is known to hide now: the Mouse page, while no mouse is connected."""
        if key != "settings-mouse":
            return True
        try:
            listed = subprocess.run(["/usr/sbin/ioreg", "-r", "-c", "IOHIDDevice", "-d", "1", "-a"], capture_output=True,
                                    check=True, timeout=1).stdout
            return _has_mouse(plistlib.loads(listed))
        except (OSError, subprocess.SubprocessError, ValueError):  # ValueError: nothing or no plist came back
            return True

    def open(self, key: str, allowed: Callable[[], bool]) -> bool:
        if key in PAGES:
            return allowed() and launch(["/usr/bin/open", "x-apple.systempreferences:" + PAGES[key].pane])
        if key == "applications":
            return allowed() and launch(["/usr/bin/open", "-a", "Finder", "/Applications/"])
        return self._folder(key, allowed)


def for_platform(platform: str) -> Places | None:
    return MacPlaces() if platform == "darwin" else None


READ_TITLE = "Check which page System Settings shows"
SHOWS_WITHIN_S = 3.0  # the title of a Settings window can be that of the page before for more than a second
_MARK = "page shown:"


def _plain(title: str) -> str:
    return "".join(c for c in title.casefold() if c.isalnum())


def shown_code(key: str) -> str:
    """Runs in the driver: whether a window of System Settings has the title of this page. It prints no title."""
    wanted = sorted({_plain(title) for title in PAGES[key].titles})
    return f"""windows = computer.list_windows(app_name='System Settings').windows
print({_MARK!r}, any(''.join(c for c in str(w.title or '').casefold() if c.isalnum()) in {wanted!r} for w in windows))"""


def _shown(result: Mapping | None) -> bool | None:
    """What the code above printed, or None: the driver did not answer, or not with that."""
    if result is None or result.get("isError"):
        return None
    text = "\n".join(str(block.get("text") or "") for block in result.get("content") or () if isinstance(block, Mapping))
    said = [line[len(_MARK):].strip() for line in text.splitlines() if line.startswith(_MARK)]
    return {"True": True, "False": False}.get(said[-1]) if said else None


def brain_note(key: str, opened: bool) -> str:
    """For the model, after the request. ``opened``: macOS took the request for a page, and the page was not seen;
    otherwise the command failed or did not return, and what it asked for may still come."""
    name = PAGES[key].english if key in PAGES else open_first.PLACES[key].english if key in open_first.PLACES else "Applications"
    asked_for = (f"openSkydive has just asked macOS to open {name} for this request, but did not see that page's title on a "
                 "System Settings window." if opened else f"openSkydive may already have asked macOS to open {name} for this "
                 "request: the command failed or did not return.")
    return f"\n({asked_for} Look at the screen before you go on, and do not say it is open unless you see it.)"


DriverCall = Callable[[str, str, float, Callable[[], bool]], Awaitable[dict | None]]
Hand = Callable[[str, OnEvent, Authorize], Awaitable[str]]


class PlaceAgent(PermissionAgent):
    def __init__(self, key: str, chinese: bool, access: LocalAccess, preview: CommandPreview, places: Places,
                 call: DriverCall, noted: Callable[[str], Hand]) -> None:
        """``noted``: the hand-over to the model with a note after the request."""
        super().__init__(access, preview)
        self._key, self._places, self._call, self._noted = key, places, call, noted
        label = Message(f"{'place' if key in PAGES else 'folder'}.{key}")
        self._title = Message("step.openFolder", folder=label)
        self._opening = Message("done.folderOpened", folder=label)
        self._chinese = chinese
        if chinese:
            words = PAGES[key].chinese if key in PAGES else _CHINESE_FOLDERS.get(key) or open_first.PLACES[key].chinese
            self._title = self._title.worded(f"打开{words}")
            self._opening = self._opening.worded(f"正在打开{words}。")

    def aloud(self, answer: str, failure: str) -> str:
        return answer if self._handed_over else failure or ("" if answer == self._opening else answer)

    def _active(self) -> bool:
        return self._initial is not None and self._epoch() == self._initial

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        if (preview := await self._preview.before(self._title, self._chinese)) is not None:
            return preview
        try:
            if not await asyncio.to_thread(self._places.has_page, self._key):
                return await self._to_model(self._hand_over, conversation_id, on_event, authorize)
            if (note := await authorize(str(self._title), "")) is not None:
                return note
            return await self._show(conversation_id, on_event, authorize)
        finally:
            self._initial = None

    async def _to_model(self, hand: Hand, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        if not self._active():
            return Message("done.interrupted")
        self._handed_over = True
        return await hand(conversation_id, on_event, authorize)

    async def _show(self, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        if not self._active():
            return Message("done.interrupted")
        on_event("acted", {})
        opened = await self._open()
        if opened and (self._key not in PAGES or await self._page_shows()):
            return self._opening
        return await self._to_model(self._noted(brain_note(self._key, opened)), conversation_id, on_event, authorize)

    async def _open(self) -> bool:
        """Whether macOS took the request."""
        expired = Event()
        try:
            return await _in_time(self._places.open, self._key, lambda: self._active() and not expired.is_set())
        except (OSError, subprocess.SubprocessError):  # a TimeoutError is an OSError
            return False
        finally:
            expired.set()

    async def _page_shows(self) -> bool:
        """Whether a window of System Settings has the page's title within ``SHOWS_WITHIN_S``. No read is sent after that
        time or once the task goes no further, also one that still waits for its turn with the driver."""
        clock = asyncio.get_running_loop().time
        until = clock() + SHOWS_WITHIN_S

        def may() -> bool:
            return self._active() and clock() < until

        code = shown_code(self._key)
        while may():
            shown = _shown(await self._call(READ_TITLE, code, until - clock(), may))
            if shown is not False:
                return shown is True
            await asyncio.sleep(0.1)
        return False
