"""Folders and System Settings pages that macOS opens by name, with no model. The names and the rules about them are those
of ``open_first.PLACES``, and what macOS itself calls the same places. A place is said to be open only once one read of
the driver has its window in front with its title, and that window did not have the title before. A window that already
had it may be of another place with the same name: then the place is only said to be opening. Otherwise the task's model
looks."""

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


def _named(wanted: frozenset[str]) -> str:
    """Runs in the driver: whether the window ``w`` has one of these titles. A window without a title has none of them."""
    return f"''.join(c for c in str(w.title or '').casefold() if c.isalnum() or c == '&') in {sorted(wanted)!r}"


def titled_code(app: str, wanted: frozenset[str]) -> str:
    """Runs in the driver: the numbers of the app's windows that have one of these titles. It prints no title."""
    return f"""windows = computer.list_windows(app_name={app!r}).windows
print({_MARK!r}, [w.window_ref for w in windows if {_named(wanted)}])"""


def front_code(app: str, wanted: frozenset[str], before: list[int]) -> str:
    """Runs in the driver: whether the app is in front, and whether its window used last has one of these titles
    ('new'), had it already before the place was opened ('old'), or has none ('other'). It prints no title."""
    return f"""windows = computer.list_windows(app_name={app!r}).windows
w = windows[0] if windows else None
what = 'other' if w is None or not {_named(wanted)} else 'old' if w.window_ref in {before!r} else 'new'
print({_MARK!r}, (w is not None and w.app_is_foreground is True, what))"""


def _printed(result: Mapping | None) -> object:
    """What the code above printed, or None: the driver did not answer, or not with that."""
    if result is None or result.get("isError"):
        return None
    text = "\n".join(str(block.get("text") or "") for block in result.get("content") or () if isinstance(block, Mapping))
    lines = [line[len(_MARK):].strip() for line in text.splitlines() if line.startswith(_MARK)]
    try:
        return ast.literal_eval(lines[-1]) if lines else None
    except (ValueError, SyntaxError):
        return None


def brain_note(key: str, opened: bool) -> str:
    """For the model, after the request, when the place was asked for and not seen. ``opened``: macOS took the request;
    otherwise the command failed or did not return, and what it asked for may still come."""
    name = PAGES[key].english if key in PAGES else open_first.PLACES[key].english if key in open_first.PLACES else "Applications"
    asked_for = (f"openSkydive has just asked macOS to open {name} for this request, but could not confirm that it shows."
                 if opened else f"openSkydive may already have asked macOS to open {name} for this request: the command "
                 "failed or did not return.")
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
        self._result = Message("done.placeOpened", folder=label)
        self._opening = Message("done.folderOpened", folder=label)
        self._chinese = chinese
        if chinese:
            words = PAGES[key].chinese if key in PAGES else _CHINESE_FOLDERS.get(key) or open_first.PLACES[key].chinese
            self._title = self._title.worded(f"打开{words}")
            self._result = self._result.worded(f"已打开{words}。")
            self._opening = self._opening.worded(f"正在打开{words}。")

    def aloud(self, answer: str, failure: str) -> str:
        return answer if self._handed_over else failure or ("" if answer in (self._result, self._opening) else answer)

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
        app = "System Settings" if self._key in PAGES else "Finder"
        wanted = await asyncio.to_thread(titles, self._key)
        before = _printed(await self._call(READ_TITLE, titled_code(app, wanted), READ_TIMEOUT_S, self._active))
        if not self._active():
            return Message("done.interrupted")
        on_event("acted", {})
        opened = await self._open()
        # Without the windows of before, one of the same name could not be told apart.
        if opened and isinstance(before, list):
            seen = await self._seen(app, front_code(app, wanted, before))
            if seen is not None and self._active():
                return self._result if seen == "new" else self._opening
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

    async def _seen(self, app: str, code: str) -> str | None:
        """'new' or 'old' once one read has the app in front with the place's title, within ``SHOWS_WITHIN_S``; else
        None. The app is brought forward once at most, and not after it was seen in front: then the person left it."""
        clock = asyncio.get_running_loop().time
        until = clock() + SHOWS_WITHIN_S
        was_front = raised = False
        while self._active() and (left := until - clock()) > 0:
            read = _printed(await self._call(READ_TITLE, code, min(READ_TIMEOUT_S, left), self._active))
            if read is None or clock() > until:
                return None
            front, what = read
            if front:
                if what != "other":
                    return what
                was_front = True
            elif was_front:
                return None
            elif what != "other" and not raised:
                raised = True
                await while_wanted(partial(self._places.in_front, app), self._active)
            await asyncio.sleep(0.1)
        return None
