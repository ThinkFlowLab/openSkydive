"""Folders and System Settings pages that macOS opens by name, with no model. The names and the rules about them are those
of ``open_first.PLACES``, and what macOS itself calls the same places. A place is said to be open only once its window is
in front with its title; otherwise the task's model looks."""

import ast
import asyncio
import plistlib
import subprocess
from collections.abc import Awaitable, Callable, Mapping
from functools import partial
from pathlib import Path
from threading import Event
from typing import NamedTuple, Protocol

from . import open_first
from .agent_port import Authorize, OnEvent
from .computer_browser import launch
from .computer_folders import MAC_FOLDERS, folder_opener
from .foreground import while_wanted
from .local_agent import CommandPreview, LocalAccess, PermissionAgent, _in_time
from .messages import Message
from .openjiuwen_shapes import AgentFailed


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
# A folder's name in the Finder's title, in every language of macOS, is under its English name here.
_FOLDERS = {**MAC_FOLDERS, "applications": "Applications"}
FOLDERS = {*_FOLDERS, "home-folder"}
_CHINESE_FOLDERS = {"applications": "“应用程序”文件夹"}
_FOLDER_NAMES = {"documents": ("文稿文件夹",), "videos": ("影片文件夹", "movies folder"),
                 "applications": ("应用程序文件夹", "applications folder")}
LOCALIZATIONS = Path("/System/Library/CoreServices/SystemFolderLocalizations")


def _names() -> dict[tuple[str, str], str]:
    folders = {open_first.name_and_kind(name): key for key, names in _FOLDER_NAMES.items() for name in names}
    pages = {open_first.name_and_kind(name): key for key, page in PAGES.items()
             for name in (open_first.PLACES[key].english, open_first.PLACES[key].chinese, *page.also)}
    # A Settings page always takes the word "settings": "打开蓝牙" may ask to turn Bluetooth on.
    return folders | {(name, kind): key for (name, kind), key in pages.items() if kind == "settings"}


_NAMES = _names()


def asked(words: str, first: bool) -> str | None:
    """The folder or page that the whole of these words asks a Mac to open, or None. ``first``: this request starts its
    conversation. Later, only a name that can mean nothing of an app's own still opens a page (as on Windows)."""
    if key := open_first.known_folder(words):
        return key if key in FOLDERS else None
    if (name := open_first.opened_name(words)) is None:
        return None
    key = _NAMES.get(open_first.name_and_kind(name))
    # "Software update settings" is a page of many apps too: only Windows' name for it is Windows' alone.
    if key in PAGES and not (first or open_first.PLACES[key].only_windows and key != "settings-update"):
        return None
    return key


def _plain(title: str) -> str:
    return "".join(c for c in title.casefold() if c.isalnum() or c == "&")


def titles(key: str) -> frozenset[str]:
    """What the window of this place is called, as ``_plain`` writes it. Reads files of macOS: call it in a thread."""
    if key in PAGES:
        return frozenset(map(_plain, PAGES[key].titles))
    if key == "home-folder":
        return frozenset({_plain(Path.home().name)})
    english = _FOLDERS[key]
    names = {english}
    for path in LOCALIZATIONS.glob("*.lproj/SystemFolderLocalizations.strings"):
        try:
            names.add(str(plistlib.loads(path.read_bytes()).get(english, english)))
        except (OSError, ValueError, plistlib.InvalidFileException):
            continue
    return frozenset(map(_plain, names))


def _has_mouse(devices: list) -> bool:
    """Whether one of the HID devices is a mouse. A trackpad says it is one as well, and also that it is a touch pad."""
    usages = ({(pair.get("DeviceUsagePage"), pair.get("DeviceUsage")) for pair in device.get("DeviceUsagePairs") or ()}
              for device in devices)
    return any((1, 2) in one and (13, 5) not in one for one in usages)


class Places(Protocol):
    def has_page(self, key: str) -> bool: ...

    def open(self, key: str, allowed: Callable[[], bool]) -> bool: ...

    def in_front(self, app: str, wanted: Callable[[], bool]) -> bool: ...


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

    def in_front(self, app: str, wanted: Callable[[], bool]) -> bool:
        target = open_first.process_of(app)
        return target is not None and open_first.shown_in_front(app, wanted, target)


def for_platform(platform: str) -> Places | None:
    return MacPlaces() if platform == "darwin" else None


READ_TITLE = "Check that the window is open"
READ_TIMEOUT_S = 3.0
SHOWS_WITHIN_S = 3.0  # the title of a Settings window can be that of the page before for more than a second
_MARK = "place shown:"


def title_code(app: str, wanted: frozenset[str]) -> str:
    """Runs in the driver: whether the app's window used last has one of these titles. It prints no title."""
    return f"""windows = computer.list_windows(app_name={app!r}).windows
shown = ''.join(c for c in str(windows[0].title if windows else '').casefold() if c.isalnum() or c == '&')
print({_MARK!r}, shown in {sorted(wanted)!r})"""


def _shown(result: Mapping) -> bool:
    text = "\n".join(str(block.get("text") or "") for block in result.get("content") or () if isinstance(block, Mapping))
    lines = [line[len(_MARK):].strip() for line in text.splitlines() if line.startswith(_MARK)]
    try:
        return bool(lines) and ast.literal_eval(lines[-1]) is True
    except (ValueError, SyntaxError):
        return False


def brain_note(key: str) -> str:
    """For the model, after the request, when the place was asked for and not seen."""
    name = PAGES[key].english if key in PAGES else open_first.PLACES[key].english if key in open_first.PLACES else "Applications"
    return (f"\n(openSkydive has just asked macOS to open {name} for this request, but could not confirm that it shows. "
            "Look at the screen before you go on, and do not say it is open unless you see it.)")


DriverCall = Callable[[str, str, float, Callable[[], bool]], Awaitable[dict | None]]


class PlaceAgent(PermissionAgent):
    def __init__(self, key: str, chinese: bool, access: LocalAccess, preview: CommandPreview, places: Places,
                 call: DriverCall) -> None:
        super().__init__(access, preview)
        self._key, self._chinese, self._places, self._call = key, chinese, places, call
        label = Message(f"{'place' if key in PAGES else 'folder'}.{key}")
        self._title = Message("step.openFolder", folder=label)
        self._result = Message("done.placeOpened", folder=label)
        if chinese:
            words = PAGES[key].chinese if key in PAGES else _CHINESE_FOLDERS.get(key) or open_first.PLACES[key].chinese
            self._title = self._title.worded(f"打开{words}")
            self._result = self._result.worded(f"已打开{words}。")

    def aloud(self, answer: str, failure: str) -> str:
        return answer if self._handed_over else failure or ("" if answer == self._result else answer)

    def _active(self) -> bool:
        return self._initial is not None and self._epoch() == self._initial

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        if (preview := await self._preview.before(self._title, self._chinese)) is not None:
            return preview
        if (note := await authorize(str(self._title), "")) is not None:
            return note
        try:
            return await self._show(conversation_id, on_event, authorize)
        finally:
            self._initial = None

    async def _show(self, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        if not self._active():
            return Message("done.interrupted")
        on_event("acted", {})
        await self._open()
        if await self._seen():
            return self._result
        if not self._active():
            return Message("done.interrupted")
        self._handed_over = True
        return await self._hand_over(conversation_id, on_event, authorize)

    async def _open(self) -> None:
        expired = Event()
        try:
            opened = await _in_time(self._places.open, self._key, lambda: self._active() and not expired.is_set())
        except TimeoutError as error:
            raise AgentFailed(Message("failed.instantUnsure", title=self._title)) from error
        except OSError as error:
            raise AgentFailed(Message("failed.instantFailed", title=self._title)) from error
        finally:
            expired.set()
        if not opened:
            raise AgentFailed(Message("failed.instantFailed", title=self._title))

    async def _seen(self) -> bool:
        """Whether the place's window is in front within ``SHOWS_WITHIN_S``."""
        app = "System Settings" if self._key in PAGES else "Finder"
        code = title_code(app, await asyncio.to_thread(titles, self._key))
        clock = asyncio.get_running_loop().time
        until = clock() + SHOWS_WITHIN_S
        while self._active():
            if await while_wanted(partial(self._places.in_front, app), self._active):
                result = await self._call(READ_TITLE, code, READ_TIMEOUT_S, self._active)
                if result is None or result.get("isError"):
                    return False
                if _shown(result):
                    return self._active()
            if clock() >= until:
                return False
            await asyncio.sleep(0.1)
        return False
