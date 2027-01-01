"""Closing one app's window on the user's spoken words, at once and without a model.

"把计算器关掉" is an order for a window, not for the task. It is carried out here only when all three agree: the ear says
that closing an app is all of the sentence (``only_close``; where it left that out, see ``only_that``), the whole
sentence is such an order (``asked``), and this
computer shows what has that name (``find_code``): one app, whose window used last is closed and the others stay, or
exactly one window of a folder. With any of them missing nothing is closed here, and the sentence goes the way it always
went.

The name is the user's own word. Only when no app here has it, the ear's translation of it counts ("the calculator" where
the app is called 计算器): see ``translated``.

``close_window`` is the window's own normal close. What the app asks then ("save?") is the user's to answer.
"""

from __future__ import annotations

import ast
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass

from .messages import Message
from .runs_commands_fixed import WINDOWS_EXPLORER

FIELDS = ("close_app", "only_close")
CLOSE_APP = {"type": "string", "description":
             "Only when the user now orders one window closed, an app's (\"把计算器关掉\", \"close the calculator\", \"quit Notepad\") "
             "or a folder's (\"把图片文件夹关了\", \"关掉图片窗口\"), with any kind: the name as they said it. For an app add "
             "\" / \" and the same app's own name in the other of English and Chinese (\"Calculator / 计算器\", \"微信 / WeChat\"): "
             "only a name you are sure of, never another app's. Closing a window alone is no stop of the task: it is a "
             "change while a task runs, else a request. Leave this out when they say not to "
             "close it, ask or talk about closing it, take it back, quote it, or mean what an app does (\"停止播放\"). "
             "Leave it out too when they mean the task itself, even one named after an app (\"结束Excel那个任务\"): that is "
             "kind stop, as it is without this field."}
ONLY_CLOSE = {"type": "boolean", "description":
              "Give it whenever close_app is given. True when closing that app or folder is all the user asked for. Not true "
              "when they also want anything else, the task stopped included (\"把计算器关了，然后别做了\"), or when you are not sure."}

# How long this computer is asked which windows there are, before the sentence goes the usual way.
FIND_TIMEOUT_S = 3.0
CLOSE_TIMEOUT_S = 15.0
FIND_TITLE, CLOSE_TITLE = "Find the window to close", "Close the window"
MARK = "openskydive-close:"

ONE, SEVERAL, MEANT, NONE = "one", "several", "meant", "none"
# Not looked for or not told (this system, one app shared, the driver busy, late or failed), and called off meanwhile.
UNKNOWN, CALLED_OFF = "unknown", "called_off"
CLOSED, STILL_OPEN, UNSURE, NOT_SENT = "closed", "still_open", "unsure", "not_sent"

_LEAD = r"(?:(?:请|麻烦你?|你?帮我|你?给我|现在|先)\s*)*"
_CLOSE_ZH = r"(?:关掉|关闭|关上|关下|关一下|关了|关|退出|退了)"
_TAIL = r"(?:一下|掉)?\s*(?:吧|啦|了|呀|啊|哈)*"
_ORDERS = tuple(re.compile(p, re.IGNORECASE) for p in (
    _LEAD + r"[把将]\s*(?:这个|那个)?\s*(?P<app>.+?)\s*(?:给我|给|都)?\s*" + _CLOSE_ZH + _TAIL,
    _LEAD + r"(?:关掉|关闭|关上|关了|关下|关一下|关|退出)(?:一下)?\s*(?:这个|那个)?\s*(?P<app>.+?)\s*(?:吧|啦|呀|啊|哈)*",
    # "计算器关了" alone may tell that it is closed: that order needs its 吧 (or 关掉, 关一下).
    _LEAD + r"(?P<app>.+?)\s*(?:给我|帮我)?\s*(?:关掉|关闭|关一下|关下)\s*(?:吧|啦|呀|啊|哈)*",
    _LEAD + r"(?P<app>.+?)\s*(?:给我|帮我)?\s*(?:关了|退了|关|退出)\s*吧",
    r"(?:(?:please|now|just|can you|could you|would you|will you)\s+)*(?:close|quit|exit|shut(?:\s+down)?)\s+"
    r"(?:down\s+)?(?:(?:the|my|this|that)\s+)?(?P<app>.+?)(?:\s+(?:for me|now|please))*",
    r"(?:(?:please|now|just|can you|could you|would you|will you)\s+)*shut\s+(?:(?:the|my|this|that)\s+)?(?P<app>.+?)\s+down"
    r"(?:\s+(?:for me|now|please))*",
))
_POLITE_QUESTION = re.compile(r"(?:please\s+)?(?:can|could|would|will) you\b", re.IGNORECASE)
_KIND_OF = re.compile(r"(?:的?(?:窗口|程序|应用程序|应用|软件)|\s+(?:app|application|window|program))$", re.IGNORECASE)
# "能帮我把计算器关一下吗": a question that asks for it.
_POLITE_ZH = re.compile(r"你?(?:能不能|可不可以|可以|能)\s*(?:帮我|给我)\s*(?P<order>.+?)吗?\??")
# What is in the place of the name and is none: "先别把计算器关掉", "把它关掉", "关机", "关掉任务".
_NO_NAME = re.compile(r"把|将|别|不|甭|勿|怎么|干嘛|为什么|其他|就|\b(?:not|never|don't|and|then|what|you|it)\b", re.IGNORECASE)
_NO_APP = frozenset(("掉", "给", "上", "下", "了", "一下", "机", "吧", "它", "他", "她", "这个", "那个", "这", "那", "窗口", "任务", "这个任务",
                     "当前任务", "全部", "所有", "it", "this", "that", "them", "down", "everything", "all", "task", "job", "work", "window"))
# "下载文件夹", "Downloads folder", "下载窗口" as ``plain`` leaves them: what can name a folder. Without such a word "关闭下载"
# may mean the downloading, "关闭此电脑" the computer.
_FOLDER = re.compile(r"(.+?)(?:的?(?:文件夹|窗口|folder|window))+")
_QUITS = re.compile(r"退出|退了|\b(?:quit|exit)\b", re.IGNORECASE)


def with_close_fields(tools) -> tuple[dict, ...]:
    """The ear's ``intent`` with the two optional fields; other tools as they are."""
    return tuple({**tool, "parameters": {**tool["parameters"], "properties": {
        **tool["parameters"]["properties"], "close_app": CLOSE_APP, "only_close": ONLY_CLOSE}}}
        if tool["name"] == "intent" else tool for tool in tools)


def plain(name: object) -> str:
    """A name to compare: width, case and spaces aside, nothing else."""
    return "".join(unicodedata.normalize("NFKC", str(name)).casefold().split())


# File Explorer has more names than its process tells: Windows 10 lists it as "Windows 资源管理器" and calls its windows
# 文件资源管理器. "explorer", its process name, is an alias of it in every language.
_EXPLORER = frozenset(map(plain, (*WINDOWS_EXPLORER, "资源管理器")))


def one_line(text: str) -> str:
    """The user's words as they are read: the ear's come in pieces ("计算 器")."""
    said = " ".join(unicodedata.normalize("NFKC", text).split())
    return re.sub(r"(?<=[\u3000-\u9fff]) (?=[\u3000-\u9fff])", "", said)


def asked(text: str) -> tuple[str, ...]:
    """What the sentence, whole, orders closed: the names it can be read as naming, none when it is no such order.
    Whether one of them is an app is told by the apps of this computer alone."""
    said = one_line(text)
    if polite := _POLITE_ZH.fullmatch(said):
        said = polite["order"]
    if said.endswith("?"):
        if not _POLITE_QUESTION.match(said):
            return ()
        said = said[:-1]
    said = re.sub(r"^(please|can you|could you|请),\s*", r"\1 ", said.rstrip(" .。!"), flags=re.IGNORECASE)
    said = re.sub(r",\s*(please|now)$", r" \1", said, flags=re.IGNORECASE)
    names: list[str] = []
    for order in _ORDERS:
        match = order.fullmatch(said)
        if match is None or re.search(r"[,.;:!?，。、；：！？\n\"“”‘「『]", match["app"].strip()) or (
                _NO_NAME.search(match["app"])):
            continue
        name = match["app"].strip()
        names += [name, _KIND_OF.sub("", name)]
    return tuple(dict.fromkeys(p for n in names if (p := plain(n)) and p not in _NO_APP))


def mark_of(ear: Mapping) -> str:
    """What the ear said of ``only_close``, for the run log: true, false or missing. Anything else that it gave is no yes."""
    return "missing" if "only_close" not in ear else "true" if ear["only_close"] is True else "false"


def only_that(ear: Mapping, heard: str) -> bool:
    """Whether closing one window is all that the user asked for. The ear may forget to say so: a request or a change that
    is such an order as a whole then counts, if the ear gave ``close_app`` or the words themselves say that it is a window
    or a folder. "关闭音乐" with neither may mean the playing. The ear's no, and its "which one?", stand."""
    if (mark := mark_of(ear)) != "missing":
        return mark == "true"
    return (ear.get("kind") in ("request", "change") and not ear.get("needs_which")
            and bool(names := asked(heard)) and bool(ear.get("close_app") or any(map(_FOLDER.fullmatch, names))))


def may_be_meant(ear: Mapping, heard: str) -> bool:
    """Whether a sentence is about a close at all, so that the run log says why it was not done from here."""
    return bool(ear.get("close_app") or ear.get("only_close") or asked(heard))


def _script(name: str) -> str:
    """"zh" or "en" when every letter of the name is of that writing, else ""."""
    letters = [c for c in name if c.isalpha()]
    return "" if not letters else "zh" if all("\u4e00" <= c <= "\u9fff" for c in letters) else (
        "en" if all(c.isascii() for c in letters) else "")


def translated(names: tuple[str, ...], ear: tuple[str, ...]) -> str:
    """The app's name in the other language, as the ear gave it beside the user's own word; "" when it cannot count. In
    the same writing it never does: the ear then misheard ("计算本") or names something else ("QQ音乐" for QQ)."""
    own, others = [n for n in ear if n in names], [n for n in ear if n not in names]
    return others[0] if own and len(others) == 1 and {_script(own[0]), _script(others[0])} == {"zh", "en"} else ""


def quits(text: str) -> bool:
    """Whether the order is to quit: on macOS an app whose window is closed still runs, so that is not the same."""
    return _QUITS.search(text) is not None


def every(text: str) -> bool:
    """Whether the order is for all windows of the app: "把记事本都关了"."""
    return re.search(r"都\s*" + _CLOSE_ZH, text) is not None


@dataclass(frozen=True)
class Found:
    """What this computer runs by that name. ``MEANT``: by a name that only the ear gave and that is
    no translation of the user's own word.
    ``NONE`` only when it was looked for and is not there."""

    what: str
    app: str = ""  # its name as this computer shows it
    app_id: int = 0
    window: int = 0
    folder: str = ""  # for a window of File Explorer: the folder it shows, or File Explorer's own name when that was said
    left: int = 0  # how many other windows the app has

    @property
    def name(self) -> str:
        """What the user is told was closed. File Explorer itself has a name in each language of the interface: Windows may
        list it as "explorer"."""
        return Message("voiceSaid.fileExplorer") if self.folder and self.folder == self.app else self.folder or self.app


# Runs in the driver. ``names``: the user's words for one window; ``ear``: the names that a model gives it; ``other``: the
# one of these that is the user's word in the other language.
_FIND = """import re, time
def plain(name):
    return ''.join(str(name).casefold().split())
apps = [a for a in computer.list_apps() if a.is_running]
def shown(wanted):
    rows = [a for a in apps if any(plain(n) in wanted for n in (a.display_name, *(a.aliases or ())))]
    return sorted({str(a.display_name) for a in rows if not plain(a.display_name).startswith('openskydive')})
explorer = shown(['explorer'])  # so named in every language
def windows_of(app):
    for last in (False, True):
        cat = computer.list_windows(app_name=app)
        # The desktop and the taskbar (no title) are File Explorer's too. Asked to close, Windows offers to shut down.
        rows = [w for w in cat.windows if not (app in explorer and (w.title or 'Program Manager') == 'Program Manager')]
        if last or (rows and not cat.stop_reasons):
            return rows, not cat.stop_reasons
        time.sleep(0.1)
def folder_names(title, app):
    # The title is the folder's name or, as a setting of File Explorer, its path. Newer versions put their own name behind it.
    title = title.removesuffix(' - ' + app)
    if not re.match(r'[A-Za-z]:\\\\|\\\\\\\\', title):
        return [title]
    names = [title.rstrip('\\\\').rpartition('\\\\')[2]]
    import ctypes
    from ctypes import wintypes
    if title[1] == ':' and ctypes.WinDLL('kernel32').GetDriveTypeW(title[:3]) != 4:  # a network drive may not answer
        # "D:\\\\Downloads" is shown as "下载": the name that Windows gives the folder in its own language.
        class Info(ctypes.Structure):
            _fields_ = [('icon', wintypes.HANDLE), ('index', ctypes.c_int), ('attributes', wintypes.DWORD),
                        ('name', wintypes.WCHAR * 260), ('type', wintypes.WCHAR * 80)]
        ask = ctypes.WinDLL('shell32').SHGetFileInfoW
        ask.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(Info), wintypes.UINT, wintypes.UINT]
        ask.restype = ctypes.c_void_p
        info = Info()
        if ask(title, 0, ctypes.byref(info), ctypes.sizeof(info), 0x200):
            names.insert(0, info.name)
    return names
def latest_window(app):
    rows, whole = windows_of(app)
    if not rows or not whole:
        return ('several', app, 0, 0)
    # File Explorer never runs without the desktop: whether that one window is gone is what counts, as for a folder.
    # The driver lists the window used last first.
    return ('one', app, rows[0].app_id, rows[0].window_ref, app if app in explorer else '', len(rows) - 1)
def folder():
    # A folder's window is File Explorer's. Other apps' titles are not looked at: a web page chooses its own.
    exact, near, unsure = [], False, False
    for app in explorer if folders else ():
        rows, whole = windows_of(app)
        unsure = unsure or not whole
        for row in rows:
            shows = folder_names(str(row.title or ''), app)
            if any(plain(n) in folders for n in shows):
                exact.append(('one', app, row.app_id, row.window_ref, shows[0]))
            near = near or any(f in plain(n) for f in folders for n in shows)  # with other tabs, or a longer name
    if len(exact) == 1 and not unsure:
        return exact[0]
    return ('several', '', 0, 0) if exact or near or unsure else None
def find():
    said = shown(names)
    if said:
        return latest_window(said[0]) if len(said) == 1 else ('several', '', 0, 0)
    also = [a for a in shown(ear) if a not in explorer]
    if also and not any(re.search('文件夹|folder', n) for n in names):  # "微信窗口" is WeChat's, not that of a folder 微信
        if len(also) == 1 and also != shown([other] if other else []):
            return ('meant', also[0], 0, 0)
        return ('several', '', 0, 0) if len(also) > 1 or folder() else latest_window(also[0])
    if at := folder():
        return at
    also = shown(ear)
    return ('several', '', 0, 0) if len(also) > 1 else ('meant', also[0], 0, 0) if also else ('none', '', 0, 0)
"""


def find_code(names: tuple[str, ...], meant: str = "") -> str:
    """Which one window these words name: an app's window used last or, when no app has the name, a folder's.
    ``meant``: what the ear gave as ``close_app``, "Calculator / 计算器". Reads names and
    titles, prints no title but the folder's own, and does nothing to any window."""
    folders = tuple(dict.fromkeys(m[1] for n in names if (m := _FOLDER.fullmatch(n))))
    if not _EXPLORER.isdisjoint(names):
        names += ("explorer",)
    ear = tuple(dict.fromkeys(p for n in unicodedata.normalize("NFKC", meant).split("/") if (p := plain(n))))
    return (f"names, folders, ear = {names!r}, {folders + names if folders else ()!r}, {ear!r}\n"
            f"other = {translated(names, ear)!r}\n{_FIND}"
            f"print({MARK!r}, repr(find()))")


def close_code(found: Found) -> str:
    """Asks that window to close, once, and looks whether it is gone, and whether the app shows a new one: it may ask
    whether to save. File Explorer may well show other folders."""
    new = "" if found.folder else " or w.window_ref not in before"
    left = f"[w for w in cat.windows if w.window_ref == {int(found.window)}{new}]"
    return f"""import time
before = [w.window_ref for w in computer.list_windows(app_name={found.app!r}).windows]
computer.app({int(found.app_id)}).close_window({int(found.window)})
for look in range(8):
    cat = computer.list_windows(app_name={found.app!r})
    left = {left}
    if not left and not cat.stop_reasons:
        break
    time.sleep(0.15)
print({MARK!r}, repr('closed' if not left and not cat.stop_reasons else 'still_open' if left else 'unsure'))"""


def closed_message(found: Found, paused: bool = False) -> Message:
    """What the user is told once it is closed: which window, and how many the app still has."""
    if found.left and not found.folder:
        return Message("voiceSaid.latestWindowClosed" + ("Paused" if paused else ""), name=found.name, count=found.left)
    return Message("voiceSaid.windowClosed" + ("Paused" if paused else ""), name=found.name)


def _printed(result: Mapping) -> str:
    """The rest of the last line of ours, or "" when the call failed."""
    if result.get("isError"):
        return ""
    text = "\n".join(str(block.get("text") or "") for block in result.get("content") or () if isinstance(block, Mapping))
    lines = [line[len(MARK):].strip() for line in text.splitlines() if line.startswith(MARK)]
    return lines[-1] if lines else ""


def found_in(result: Mapping) -> Found:
    """``UNKNOWN`` for anything that does not say so."""
    try:
        what, app, app_id, window, *more = ast.literal_eval(_printed(result))
        folder, left = (*more, "", 0)[:2] if len(more) != 1 else (*more, 0)
        found = Found(str(what), str(app), int(app_id), int(window), str(folder), int(left))
    except (ValueError, SyntaxError, TypeError):
        return Found(UNKNOWN)
    return found if found.what in (ONE, SEVERAL, MEANT, NONE) else Found(UNKNOWN)


def came_of(result: Mapping) -> str:
    """After the close was sent: ``UNSURE`` for anything that does not say so."""
    said = _printed(result).strip("'")
    return said if said in (CLOSED, STILL_OPEN) else UNSURE


# For the model that runs the task, in English as its other notes. It names no app: nothing new leaves the computer.
TOLD_AGENT = ("The user has just closed a window themselves. Look at the screen again before you go on. Do not open it "
              "again unless they ask for it.")
