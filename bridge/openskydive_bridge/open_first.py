"""Open the app a spoken request asks for before the brain's first call (on unless OPENSKYDIVE_OPEN_FIRST=0).

For "打开计算器，算 12*7" with Calculator closed the brain spent its first call (about 1.6 s on the Mac) only on
reading Calculator, which opens it. With the switch on:

* The ear (the live voice model) names the app in the start_task call it already makes (``open_app``), and says
  whether opening it is the whole request (``only_open``). The model judges what the words mean, in any language:
  "别打开计算器", "计算器怎么用", "打开计算器……算了" and an app named inside words to be typed name no app to open.
  ``LiveVoice`` keeps the two fields for the words it sends (``Hints``); nothing else of them leaves this computer.
* When that task starts, the bridge lists the closed apps with the running ones, in the same driver call
  (``with_closed``; on Linux and Windows only the closed app of the ear's exact name, with the installed
  ones whose longer name holds it); only the running ones go to the model, as before. The ear's name must be one
  closed app's name or another name of it, and the request's words must have that name, in any case ("打开
  calculator": the ear writes the words too), and no app's longer name (``choose_open``): a name the ear made up or
  translated opens nothing. On macOS, for a name that fits no app at all ("Calculator / 计算器"), the user's own is tried,
  when their words are only the command to open it (``asked_app``), and a name of theirs that two apps have opens neither,
  whichever the ear wrote.
* The bridge then opens and reads it with the code the model would write (reading a closed app opens it), through
  the model's own path (``RealAgent._take_first_look``): code_check, the run's Authorizer (Private mode, app sharing,
  the gate), pause and stop. The model gets it as its first call with a note saying openSkydive made it.
* When the ear said that opening is the whole request and the open succeeded, the task ends there with no model call.
  On macOS the ear's word for it is not enough: all of the user's own words must be the command to open that app, so that
  "然后算 12×7" or "在后台" always reaches the brain (``asked_app``). macOS opens the app behind the others: in Act mode it is
  then brought forward, and the task ends there only when its window was seen on top (``shown_in_front``) and the process is the
  app that was listed as closed, from the one place it is installed at (``process_of``); else the brain goes on and is told.
  In Background mode it stays behind.

A folder or a Settings page of Windows has no such name: "此电脑" and "下载" are no apps. Where the driver can open them
(``driver_patches.offers_places``) the ear picks one of a fixed list (``PLACES``, the field ``open_place``), in any
language, and the same read opens it, by ``computer.app("place:downloads")``. The driver knows where each one is; no
path or address is ever given. An open one is asked for again: the driver then turns Settings to the page, or takes the
folder window that is there.

A running app is read as before (first_look.py), never opened again; the one the ear names is read when the words have
its name in another case too (``running_named``). On macOS in Act mode, when all of the words are the command to open it,
it is not read but brought forward, and the task ends there by the same check. Only an app with a window on the screen:
bringing back a minimized or hidden one takes a request that also starts an app that has just quit, so it is the brain's.

No model hears a typed task, or one that another program hands over (MCP), and the ear may name no app for a spoken
one. Such a task opens an app first only when all of it is the one command to open that app (``typed``: "打开计算器", "open
Calculator"; on macOS also "把计算器打开" and the like, ``_OPEN_MAC``), with the same checks of the name. Any more words may take the command back or ask something else
("打开计算器，算了"), and are the brain's. The same goes for a folder or a Settings page, by its name in ``PLACES`` with the
word for what it is ("打开下载文件夹", "打开 Wi-Fi 设置"): "打开蓝牙" may ask to turn it on, and "打开音乐" to play some. A
name that something else may have too (not ``Place.only_windows``) opens only for the first task of a conversation: after a
task in a browser "打开账户设置" may mean the browser's, "打开回收站" that of a cloud drive, and "打开图片文件夹" a folder in the
one that is open.
"""

from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import NamedTuple

from . import app_switch, foreground, mac_top_window
from .computer_media import settled
from .first_look import OWN_APP, _names, running_apps
from .instant import _POLITE_PREFIX, _POLITE_SUFFIX, _normalize, whole_command

SWITCH = "OPENSKYDIVE_OPEN_FIRST"

OPEN_APP = {"type": "string", "description": (
    "The app the user clearly asks you to open or to use now for this task, as they named it; otherwise an empty "
    "string. A request about an app is not a request to open it: an app the user only mentions, asks about, reports a "
    "problem with, says not to open, calls off, or wants closed, moved or removed stays empty, and so does an app "
    "named only inside words to be typed or sent.")}
ONLY_OPEN = {"type": "boolean",
             "description": "True only when opening that app is the whole request, with nothing to do in it."
             # Only there does the app come to the front with no model call.
             + (" False when it is to open in the background or without coming to the front." if sys.platform == "darwin" else "")}


class Place(NamedTuple):
    english: str
    chinese: str
    # Whether its name can only mean Windows, whatever was done before. An app often has settings of the others' names
    # too ("account settings" after a task in a browser). When in doubt it stays False.
    only_windows: bool = False


# The folders and Settings pages the driver opens by a fixed name (its NativePlaces.cs has the same names), and what the
# task's answer calls them: in English, and in Chinese as Windows does. A typed command is compared with the same names.
PLACES = {
    "this-pc": Place("This PC", "此电脑", only_windows=True),
    "recycle-bin": Place("Recycle Bin", "回收站"),
    "home-folder": Place("your home folder", "个人文件夹"),
    "desktop-folder": Place("the Desktop folder", "桌面文件夹", only_windows=True),
    "downloads": Place("Downloads", "“下载”文件夹", only_windows=True),
    "documents": Place("Documents", "“文档”文件夹"),
    "pictures": Place("Pictures", "“图片”文件夹"),
    "music": Place("Music", "“音乐”文件夹"),
    "videos": Place("Videos", "“视频”文件夹"),
    "settings": Place("Windows Settings", "Windows 设置", only_windows=True),
    "settings-wifi": Place("Wi-Fi settings", "WLAN 设置", only_windows=True),
    "settings-network": Place("network settings", "网络设置"),
    "settings-vpn": Place("VPN settings", "VPN 设置"),
    "settings-proxy": Place("proxy settings", "代理设置"),
    "settings-bluetooth": Place("Bluetooth settings", "蓝牙设置", only_windows=True),
    "settings-printers": Place("printer settings", "打印机设置"),
    "settings-mouse": Place("mouse settings", "鼠标设置"),
    "settings-display": Place("display settings", "显示设置"),
    "settings-sound": Place("sound settings", "声音设置"),
    "settings-notifications": Place("notification settings", "通知设置"),
    "settings-power": Place("power settings", "电源设置", only_windows=True),
    "settings-storage": Place("storage settings", "存储设置"),
    "settings-background": Place("desktop background settings", "桌面背景设置", only_windows=True),
    "settings-colors": Place("color settings", "颜色设置"),
    "settings-taskbar": Place("taskbar settings", "任务栏设置", only_windows=True),
    "settings-apps": Place("installed apps settings", "应用设置"),
    "settings-default-apps": Place("default apps settings", "默认应用设置", only_windows=True),
    "settings-startup-apps": Place("startup apps settings", "启动应用设置", only_windows=True),
    "settings-date-time": Place("date and time settings", "日期和时间设置"),
    "settings-language": Place("language settings", "语言设置"),
    "settings-accounts": Place("account settings", "账户设置"),
    "settings-sign-in": Place("sign-in settings", "登录选项设置"),
    "settings-microphone": Place("microphone privacy settings", "麦克风隐私设置"),
    "settings-camera": Place("camera privacy settings", "相机隐私设置"),
    "settings-update": Place("Windows Update", "Windows 更新", only_windows=True),
    "settings-about": Place("the About page of Settings", "系统信息页面"),
}
_PLACE = "place:"  # what a name in PLACES starts with as the driver's app selector
OPEN_PLACE = {"type": "string", "enum": list(PLACES), "description": (
    "The Windows folder or Settings page the user clearly asks you to open or to use now for this task, in any "
    "language, when it is one of these; leave it out otherwise, and for any place the user only mentions, asks about "
    "or says not to open. this-pc is also File Explorer itself; settings is the Settings app with no page named. With "
    "it, leave open_app empty.")}
# The places' names are English, and beside them the ear wrote "Calculator" for a spoken Chinese name, which an app list
# in Chinese does not have.
OPEN_APP_BESIDE_PLACE = {**OPEN_APP, "description": OPEN_APP["description"] + (
    " Keep the name in the language the user said it in; never translate it.")}
ONLY_OPEN_PLACE = {**ONLY_OPEN, "description":
                   "True only when opening that app or place is the whole request, with nothing to do in it."}


def is_place(app: str) -> bool:
    return app.startswith(_PLACE)


def called(app: str, chinese: bool = False) -> str:
    """What an app or a place is called in text for the model or the person."""
    if not is_place(app):
        return app
    place = PLACES[app[len(_PLACE):]]
    return place.chinese if chinese else place.english


# A line of its own, unquoted: every app line starts with a name in repr's quotes, so no app name or window title
# can make this line (split_listing compares whole lines).
CLOSED_MARK = "--- closed apps"
# Run in place of restart.OPENING_LIST: the same lines for the model, then the closed apps in the same line format
# with 0 windows, from the same list_apps call. Only an entry with a platform identity that no running app has. When a
# running app with a window has no identity, what is closed cannot be told: Linux lists a gnome-calculator (or a
# Firefox) the user started apart from its installed entry, and reading that entry starts a second (GPU run 12-22;
# review of 73797e7a). Then no app is listed, and the brain opens what it needs, as with the switch off. A windowless
# process without identity does not count: this Mac has 4 of 96 running, none with a window (12-22).
_LISTED = "apps = [a for a in computer.list_apps() if a.is_running]\n"
CLOSED_LIST = ("\nprint(" + repr(CLOSED_MARK) + ")\n"
               "ids = {a.identifier for a in apps if a.identifier}\n"
               "if all(a.identifier or not a.visible_window_count for a in apps):\n"
               "    for a in every:\n"
               "        if not a.is_running and a.identifier and a.identifier not in ids:\n"
               "            also = [n for n in dict.fromkeys(a.aliases or ()) if n != a.display_name]\n"
               "            print(repr(a.display_name), 0,\n"
               "                  'window(s)' + (', also ' + ', '.join(map(repr, also)) if also else ''))")
# After it when an app is to be opened on macOS: what tells the app from another of its name (``process_of``). It is no app
# line (first_look.running_apps), so no model is given it.
_ITS_ID = "\n            print('closed app', repr((a.display_name, a.identifier)))"
_CLOSED_ID = re.compile(r"closed app (\(.+\))")


# On Linux and Windows the driver itself (patch 0011) says which app of one name is installed and not running, by what
# each system can tell: Linux has no identity for a running app, so there it is the processes' and windows' own
# evidence, and Windows lists running apps only, so there it is a lookup of the name and no process that may be the
# app's. The rows need no check here. After that app come the installed ones whose longer name holds its name; they
# may be running, and are never opened: they only tell open_or_why that the words name another app.
NAMED_CLOSED_LIST = ("\nprint(" + repr(CLOSED_MARK) + ")\n"
                     "for a in every:\n"
                     "    if not a.is_running:\n"
                     "        also = [n for n in dict.fromkeys(a.aliases or ()) if n != a.display_name]\n"
                     "        print(repr(a.display_name), 0,\n"
                     "              'window(s)' + (', also ' + ', '.join(map(repr, also)) if also else ''))")


def with_closed(opening: str, app: str = "", platform: str | None = None) -> str:
    """The opening listing's code, listing the closed apps too: on macOS all of them (see CLOSED_LIST), on Linux and
    Windows the one ``app`` names and those whose longer name holds its, if any. Without ``app`` (the names that go
    with a name no app answers to) every system lists what a plain list_apps gives: patch 0011 refuses an empty name."""
    if not opening.startswith(_LISTED):
        raise ValueError("the opening listing changed: list the closed apps another way")
    every, closed = ("computer.list_apps()", CLOSED_LIST)
    if app and (platform or sys.platform) != "darwin":
        every, closed = (f"computer.list_apps(closed={app!r})", NAMED_CLOSED_LIST)
    elif app:
        closed += _ITS_ID
    return f"every = {every}\napps = [a for a in every if a.is_running]\n" + opening[len(_LISTED):] + closed


OPENED_NOTE = ("\n(openSkydive made this call before your first turn, not you: the request asks for {app}{closed}"
               ", so openSkydive opened it and read its window. Nothing else was done.)")
# On Windows, for an open whose read shows no window of the app: it was tried, and that is all there is to
# say. macOS and Linux have apps that open without a window, so there a read that worked says "opened", as before.
NO_WINDOW_NOTE = ("\n(openSkydive made this call before your first turn, not you: the request asks for {app}{closed}"
                  ", so openSkydive tried to open it. No window of {app} is there yet, so do not say "
                  "that it is open: read it again first.)")
# On Windows, for an open whose window Windows kept behind another one: the person does not see it yet.
BEHIND_NOTE = ("\n(openSkydive made this call before your first turn, not you: the request asks for {app}{closed}"
               ", so openSkydive opened it and read its window. Windows did not let the window come to the front, so do "
               "not say that the person can see it: bring it forward first.)")
# On macOS, for a request that is only to open an app: it was read, and its window was not seen in front.
NOT_IN_FRONT_NOTE = ("\n(openSkydive could not confirm that the window of {app} is in front now, so do not say that the person "
                     "can see it: read it again first.)")
# For an open that failed or was cut (at code_loop.PREPARE_LIMIT, by a pause): it may have been sent, and cannot be
# taken back. The bridge does not open the app a second time.
UNFINISHED_NOTE = ("\n(openSkydive made this call before your first turn, not you: the request asks for {app}{closed}"
                   ". The call did not finish, so {app} may still be opening or may be open already. "
                   "See what is running with computer.list_apps() before you open it or act in it.)")


def noted(note: str, app: str) -> str:
    """One of the notes above, for this app or place."""
    return note.format(app=called(app), closed="" if is_place(app) else ", which was not running")


def enabled(env) -> bool:
    """On unless OPENSKYDIVE_OPEN_FIRST is 0."""
    return (env.get(SWITCH) or "").strip() != "0"


def offered(env, platform: str | None = None) -> bool:
    """Whether the ear is given start_task's two extra fields: with the switch on, where the driver can tell a closed
    app from a running one (macOS lists both with their identity; Linux and Windows with patch 0011), with the default
    agent and not the Qwen brain (neither opens). Elsewhere the ear's tools stay as they were."""
    from . import agent_choice, driver_patches, live_brain

    if not enabled(env) or not ((platform or sys.platform) == "darwin" or driver_patches.offers_closed_apps()):
        return False
    try:
        return agent_choice.chosen(env) and not live_brain.chosen(env)
    except ValueError:  # a misspelt choice: the agent refuses to start, and nothing opens
        return False


CARRY_S = 300.0  # a follow-up after this long is a new start: the open is not carried to it
CARRIED_NOTE = ("(openSkydive opened {app} at the user's request. That task ended. "
                "Read the current {app} window before acting on it.)")


def foreground_code(app: str) -> str:
    """Verify one running app and its unique foreground window without activating anything."""
    return f"""name = {app!r}
matches = [a.id for a in computer.list_apps() if a.is_running and a.display_name == name]
catalogue = computer.list_windows(app_name=name)
windows = catalogue.windows
print(not catalogue.stop_reasons and len(windows) == 1 and matches == [windows[0].app_id] and windows[0].app_is_foreground is True)"""


def carried(app: str) -> tuple[dict, dict]:
    """The open-only task's open, for the conversation's next run: the call, and what was done instead of the
    window it read."""
    from .first_look import exchange, look_code

    return exchange(look_code(app), f"Open {called(app)}", CARRIED_NOTE.format(app=called(app)))


_CJK = re.compile(r"[\u4e00-\u9fff]")  # as live_brain.py tells a Chinese request for its step titles


def only_answer(app: str, request: str | None = None) -> str:
    """The task's answer when opening the app was all of it, in the request's language as the brain's would be."""
    chinese = _CJK.search(request or "") is not None
    return f"已打开{called(app, True)}。" if chinese else f"Opened {called(app)}."


FIELDS = ("open_app", "only_open", "open_place")
# The ear's one tool (live_port.INTENT_TOOL, #284) takes them with any kind; only a request's are kept (live_voice).
_FOR_A_REQUEST = "Only for kind request; leave it out for any other kind. "


def with_open_fields(tools) -> tuple[dict, ...]:
    """The ear's tools with the extra fields: on ``intent`` for a request (optional), on ``start_task`` (the tools
    before it) required; the others as they are. ``open_place`` only where the driver opens places, and never required."""
    from . import driver_patches

    fields = {"open_app": OPEN_APP, "only_open": ONLY_OPEN}
    if driver_patches.offers_places():
        fields = {"open_app": OPEN_APP_BESIDE_PLACE, "open_place": OPEN_PLACE, "only_open": ONLY_OPEN_PLACE}
    out = []
    for tool in tools:
        if tool["name"] == "intent":
            params = tool["parameters"]
            tool = {**tool, "parameters": {**params, "properties": {
                **params["properties"],
                **{name: {**field, "description": _FOR_A_REQUEST + field["description"]}
                   for name, field in fields.items()}}}}
        elif tool["name"] == "start_task":
            params = tool["parameters"]
            tool = {**tool, "parameters": {**params, "required": [*params.get("required", []), "open_app", "only_open"],
                                           "properties": {**params["properties"], **fields}}}
        out.append(tool)
    return tuple(out)


@dataclass(frozen=True)
class Hint:
    app: str  # an app's name as the ear wrote it, or a place as the driver takes it ("place:downloads")
    only: bool
    at: float


class Hints:
    """The ear's open_app or open_place and its only_open for the words of the request it just sent, until that task takes them."""

    TTL_S = 5.0  # the app starts a spoken request at once; a typed task with the same words later is not it

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._by_words: dict[str, Hint] = {}

    def remember(self, words: str, app, only, place=None) -> None:
        app = str(app or "").strip()
        if is_place(app):
            app = ""  # only open_place names a place
        if isinstance(place, str) and place in PLACES:
            from . import driver_patches

            if driver_patches.offers_places():
                app = _PLACE + place
        if not app:
            return
        self._by_words = {w: h for w, h in self._by_words.items() if self._clock() - h.at <= self.TTL_S}
        self._by_words[words.strip()] = Hint(app, only is True, self._clock())

    def take(self, words: str | None) -> Hint | None:
        """The hint for the task that starts now, if it is the spoken one. Only the very next task may be: every
        hint goes, whichever task starts."""
        hint = self._by_words.get((words or "").strip())
        self._by_words = {}
        return hint if hint is not None and self._clock() - hint.at <= self.TTL_S else None


# Not "start": "start music" asks to play, also where an app is called Music.
_OPEN = re.compile(r"(?:open|launch)\s+(?:the\s+)?(.+)|(?:打开|启动)\s*(.+)", re.IGNORECASE)


# The ways people say the same one command on macOS, where an app that is open already is shown by it too: "把计算器打开",
# "再打开计算器", "打开一下计算器", "open up Calculator". NAME must be an app's whole name (``asked_app``). No word that is not
# here is taken off its end, as that can make another app of it: "WhatsApp", "Cash App", "Try Again". Such words are the brain's.
_WAYS_MAC = (
    r"(?:open(?:\s+up)?|launch)\s+(?:the\s+)?NAME[!！]*"
    r"|(?:(?:你|帮我|给我|我想|我要|再次?)\s*)*(?:打开|启动)\s*(?:一下\s*)?NAME[!！]*"
    r"|(?:(?:你|帮我|给我|我想|我要)\s*)*(?:把|将)\s*NAME\s*(?:再次?)?(?:打开|启动)(?:一下)?吧?[!！]*")
_OPEN_MAC = re.compile(_WAYS_MAC.replace("NAME", "(.+?)"), re.IGNORECASE)
_CAN_YOU = re.compile(r"\s*(?:please\s+)?(?:can|could)\s+you\s.*\?\s*", re.IGNORECASE)


def _said(words: str | None) -> str | None:
    """What must be the app's name in words that are only a command to open something, or None."""
    command = whole_command(words) or ""
    if sys.platform != "darwin":
        said = _OPEN.fullmatch(command)
        return said[1] or said[2] if said else None
    if _CAN_YOU.fullmatch(words or ""):  # "Can you open Calculator?"
        command = command.rstrip("? ")
    said = _OPEN_MAC.fullmatch(command)
    return next(name for name in said.groups() if name) if said else None


def _asks_for(words: str, name: str) -> bool:
    """macOS: whether the words, the polite ones included, are the command to open what has exactly this name."""
    way = rf"(?:{_WAYS_MAC.replace('NAME', re.escape(name))})\s*{_POLITE_SUFFIX.pattern}"
    return name.casefold() in words.casefold() and re.fullmatch(way, words, re.IGNORECASE) is not None


_SETTINGS, _FOLDER = "settings", "folder"
_KIND = re.compile(r"(.+?)(?:(settings|设置)(?:page|页面?)?|(folder|文件夹))")


def name_and_kind(name: str) -> tuple[str, str]:
    """A place's name without the word for what it is, and that word's kind. Case, spaces, hyphens and quotation marks
    do not count, and the two parts may be in two languages: "Wi-Fi 设置", "wifi settings". "设置页" and "settings page" are
    "设置" and "settings"."""
    plain = re.sub(r"[\s\-\"“”「」]", "", re.sub(r"^(?:the|your)\s+", "", name.strip(), flags=re.IGNORECASE)).casefold()
    said = _KIND.fullmatch(plain)
    return (said[1], _SETTINGS if said[2] else _FOLDER) if said else (plain, "")


def _typed_places() -> dict[tuple[str, str], str]:
    """What a typed command must name to open each place. A Settings page always takes the word "settings", also where
    Windows leaves it out ("打开 Windows 更新" may ask to turn updates on); a folder does where one of its names has it."""
    out = {}
    for key, place in PLACES.items():
        names = [name_and_kind(name) for name in (place.english, place.chinese)]
        kind = _SETTINGS if key.startswith("settings") else max(kind for _, kind in names)
        out.update({(name, kind): key for name, _ in names})
    return out


_TYPED_PLACES = _typed_places()


def new_folder(words: str) -> str | None:
    english = re.fullmatch(r'(?:please )?(?:make|create) a folder (?:named|called) (?:"([\w -]+)"|([\w-]+)) in downloads[.]?', words, re.I)
    if english:
        return english[1] or english[2]
    chinese = re.fullmatch(r"请?在下载(?:文件夹)?里?(?:新建|创建)(?:一个)?名为([\w-]+)的文件夹。?", words)
    if chinese and not re.search("文件夹|然后|再把|并且", chinese[1]):
        return chinese[1]
    return None


def selected_name(words: str) -> str | None:
    match = re.fullmatch(r'(?:please )?rename the selected file to (?:"([\w -]+)"|([\w-]+))[.]?', words, re.I)
    if match:
        return match[1] or match[2]
    chinese = re.fullmatch(r"请?把选中的文件重命名为“([\w -]+)”。?", words)
    return chinese[1] if chinese else None


def zip_selected(words: str) -> bool:
    request = (whole_command(words) or "").casefold()
    return request in {"zip the selected file", "compress this file into a zip", "压缩选中的文件", "把选中的文件压缩成zip"}


def recent_item(words: str) -> str | None:
    request = (whole_command(words) or "").casefold()
    if re.fullmatch(r"show (?:my |the )?(?:latest|most recent) download|显示我?(?:最近|最新)下载的文件", request):
        return "downloads"
    if re.fullmatch(r"show (?:my |the )?(?:latest|most recent) screenshot|显示我?(?:最近|最新)的?(?:截图|截屏)", request):
        return "screenshots"
    return None


def opened_name(words: str) -> str | None:
    """The name in words that are only a command to open something, as the places are asked for."""
    said = _OPEN.fullmatch(whole_command(words) or "")
    return (said[1] or said[2]) if said else None


def known_folder(words: str) -> str | None:
    if (name := opened_name(words)) is None:
        return None
    if name.casefold() == "downloads":
        return "downloads"
    label, kind = name_and_kind(name)
    return _TYPED_PLACES.get((label, kind)) if kind == _FOLDER else None


def _typed_place(command: str, name: str, first: bool) -> str | None:
    from . import driver_patches

    key = _TYPED_PLACES.get(name_and_kind(name))
    # "启动应用设置" is a command to open one page, and the name of another one.
    if key is None or name_and_kind(command) in _TYPED_PLACES or not driver_patches.offers_places():
        return None
    return _PLACE + key if first or PLACES[key].only_windows else None


def typed(words: str | None, first: bool = False) -> Hint | None:
    """The hint of a request for which no ear named an app: the whole of it is a command to open a place of ``PLACES``
    or what may be an app's name. Whether it is one is told by the apps of this computer (``open_or_why``), so other
    words open nothing. ``first``: no task came before it in its conversation."""
    name = _said(words)
    if name and (place := _typed_place(whole_command(words) or "", name, first)):
        return Hint(place, True, time.monotonic())
    # The driver's own names are no words to type: "open place:downloads" is no app's name.
    return Hint(name, True, time.monotonic()) if name and not is_place(name) else None


HINTS = Hints()  # one bridge process: LiveVoice remembers, the agent takes (an in-memory app list may replace it)


def split_listing(text: str | None) -> tuple[str | None, list[tuple[str, int, tuple[str, ...]]]]:
    """(what the model is given: the running apps, the closed apps as running_apps reads them)."""
    lines = (text or "").split("\n")
    if CLOSED_MARK not in lines:  # the mark's own line, never a name that contains it
        return text, []
    at = lines.index(CLOSED_MARK)
    return "\n".join(lines[:at]).rstrip("\n") or None, running_apps("\n".join(lines[at + 1:]))


def closed_ids(text: str | None) -> dict[str, str]:
    """macOS: the bundle identifier of each closed app in the listing (CLOSED_LIST), by the name it is listed under."""
    lines = (text or "").split("\n")
    found = [_CLOSED_ID.fullmatch(line) for line in lines[lines.index(CLOSED_MARK):]] if CLOSED_MARK in lines else []
    return dict(ast.literal_eval(line[1]) for line in found if line)


def process_of(app: str, closed: dict[str, str] | None = None) -> app_switch.MacTarget | None:
    """macOS: the one process of this app, or None. For an app that was ``closed`` (``closed_ids``) it must have the
    identifier listed then: the name may be another app's by now. Two copies of one app have the same name and the same
    identifier, and the driver does not tell which one it lists or opens, so the process must also run from the one place
    where macOS has the app installed. None also when macOS cannot be asked. Call it in a thread."""
    target = app_switch.lookup(app)
    if target is None or closed is not None and target.bundle != closed.get(app):
        return None
    try:
        installed = {os.path.realpath(path) for path in mac_top_window.installed_at(target.bundle)}
        return target if installed == {os.path.realpath(target.path)} else None
    except OSError:
        return None


def _resolve(said: str, apps) -> str | None:
    """The one app the ear's name is: equal to one of its names, case aside. Not the start of a name: "Microsoft"
    for "Microsoft Teams" is not Microsoft Edge (review of 73797e7a)."""
    said = said.strip().lower()
    if not said:
        return None
    exact = {name for name, _, others in apps if said in (n.lower() for n in (name, *others))}
    return exact.pop() if len(exact) == 1 else None


def _names_a_longer(request: str, app: str, names, apps) -> bool:
    """Whether the words have, in any case, another app's name that holds one of this app's names and more."""
    others = [n for name, _, rest in apps if name != app for n in (name, *rest)]
    return any(_names(request, n, any_case=True) for n in others
               if any(m.lower() in n.lower() and m.lower() != n.lower() for m in names))


def running_named(said: str, request: str, running, closed) -> str | None:
    """The running app with a window that the ear names, when it is the only app of that name and the words have the
    name in any case; or None. Read, never opened."""
    apps = [(name, windows, tuple(rest[0]) if rest else ()) for name, windows, *rest in [*running, *closed]]
    app = _resolve(said or "", apps)
    names = next(((name, *others) for name, windows, others in apps if name == app and windows > 0), ())
    if any(n.strip().lower().startswith(OWN_APP) for n in names) or _names_a_longer(request, app, names, apps):
        return None
    return app if any(_names(request, n, any_case=True) for n in names) else None


def asked_app(request: str | None, running, closed) -> tuple[str | None, str]:
    """macOS: (the one app, running or installed, that the whole of the words asks to open, or None; why, as
    ``open_or_why`` says it). Any more words before or after the command are no app's name, so what they ask for is never
    lost. "一下", "please", "the" and the like can be the command's or a part of a name ("看一下", "The Sims"), so the words may
    fit the names of two apps ("Open the Calculator please": The Calculator, Calculator Please): which one is the brain's to
    tell, and several names of one app are one app."""
    if whole_command(request) is None:
        return None, "unknown"
    words = _POLITE_PREFIX.sub("", _normalize(request))
    if _CAN_YOU.fullmatch(request):  # "Can you open Calculator?"
        words = words.rstrip("? ")
    every = [(name, (name, *(rest[0] if rest else ()))) for name, _, *rest in [*running, *closed]]
    found = [(name, names) for name, names in every if any(_asks_for(words, n) for n in names)]
    if len(found) != 1:
        return None, "several" if found else "unknown"
    name, names = found[0]
    return (None, "own_app") if any(n.strip().lower().startswith(OWN_APP) for n in names) else (name, "chosen")


def shown_in_front(app: str, wanted: Callable[[], bool], target: app_switch.MacTarget) -> bool:
    """macOS: bring this process of the app forward unless the person sees it on top already, and whether they then do. Call
    it in a thread. It is asked for by its process, so nothing here starts an app. Without a window on the screen
    (minimized, hidden, on another Space), or not ``wanted`` any longer, it does nothing and says no.

    What the person sees is read last, after the process is checked. What changes after that, in the milliseconds until
    the task ends, can make "opened" a moment old; no click or key follows it."""
    front = foreground.MacForeground()

    def seen() -> bool:
        return front.front() == target.pid and mac_top_window.on_top(target.pid)

    try:
        if not seen():
            if not mac_top_window.on_screen(target.pid) or not wanted():
                return False
            if not mac_top_window.bring_to_top(target.pid) or not settled(lambda: not wanted() or seen()):
                return False
        return app_switch.lookup(app) == target and seen() and wanted()
    except (OSError, subprocess.SubprocessError):
        return False


def choose_open(said: str, request: str, running, closed) -> str | None:
    """The closed app to open, as the listing names it, or None."""
    return open_or_why(said, request, running, closed)[0]


def open_or_why(said: str, request: str, running, closed) -> tuple[str | None, str]:
    """(The closed app to open or None, why: a fixed word for the run log, which never has a name)."""
    apps = [(name, 0, tuple(rest[0]) if rest else ()) for name, _, *rest in [*running, *closed]]
    app = _resolve(said or "", apps)
    if app is None:
        return None, "unknown"  # no app of that name was listed, or several were
    if app not in {name for name, *_ in closed}:
        return None, "running"  # read as today
    others = next(rest for name, _, rest in apps if name == app)
    names = (app, *others)
    lowered = {n.lower() for n in names}
    if any(n.lower() in lowered for name, _, *rest in running for n in (name, *(rest[0] if rest else ()))):
        return None, "running"  # a running app has one of its names: it may be that app, and is read, not opened again
    if any(n.strip().lower().startswith(OWN_APP) for n in names):
        return None, "own_app"
    said = {n.lower() for n in names if _names(request, n, any_case=True)}
    if not said:
        return None, "not_in_words"  # the words do not name it: a name the ear made up or translated opens nothing
    if sys.platform == "darwin" and said <= {n.lower() for name, _, rest in apps if name != app for n in (name, *rest)}:
        return None, "several"  # the user's name for it is another app's too, so which one the ear wrote is a guess
    if _names_a_longer(request, app, names, apps):
        return None, "longer_name"  # the words name another app whose name holds this one's (科学计算器, not 计算器)
    return app, "chosen"
