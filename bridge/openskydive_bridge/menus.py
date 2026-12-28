"""The commands in an app's menu bar on macOS, which the driver reads without opening a menu."""

import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from .chords import what_it_does
from .controls import Control, controls, plain, shown_name
from .gate import risky_element

_BAR, _SCOPE = "Application menu:", "Scope: application menu."
_TOLD, _LISTED = "INSTANT_MENUS ", "INSTANT_ITEMS "
BETWEEN = " > "
FURTHER = "\nINSTANT_FURTHER\n"  # between the window and what was read besides
# An app names these in its own language, except the bar in simplified Chinese.
_TOP = re.compile(r"\t\d+ (?:menu bar item|選單列項目) (.+)")
_ITEM = "(?:check |radio )?menu item|菜单项|選單項目"
_APPLE = "Apple"  # the driver's name for the first menu, in every language
# A command goes to the app's main window: the window that was read must be that one.
_MAIN = re.compile(r'Window (\d+): .*\n(?:.*\n)*?Window \1: "(?:[^"\\]|\\.)*" \(main[,)]')
_ROW = re.compile(rf"(?P<tabs>\t*)(?P<number>\d+) (?:(?P<item>{_ITEM})|menu|菜单|選單|separator)(?: \((?P<states>[a-z, -]+)\))?(?: (?P<name>.*))?")
_VIEW = re.compile(rf"(?m)^((\t+)\d+ (?:{_ITEM})\n)(?:\2\t\t*+(?!\d+ (?:menu|菜单|選單)\b).*\n)+")
_SHORTCUT = re.compile(r', Shortcut: "?([⌃⌥⇧⌘]+)([^\s",]+)')
_GLYPHS = {"⌃": "ctrl", "⌥": "alt", "⇧": "shift", "⌘": "cmd", "⌫": "backspace", "⌦": "delete", "↩": "return", "⎋": "escape"}
_LABEL = re.compile(rf"(?:{_ITEM})(?: \([a-z, -]+\))? (.+)")
_ENDS = re.compile(
    r"\b(?:close|quit|exit|revert|restart|shut ?down|(?:log|sign) ?(?:out|off)|disconnect|beenden|schließen|abmelden)\b"
    "|关闭|關閉|退出|结束|結束|登出|注销|断开|斷開|中斷連線|复原|復原|还原|還原|重新启动|重新啟動|重新開機|关机|關機", re.IGNORECASE)
# A menu bar in a Linux window with what is under it, and one closed menu there.
_LINUX_BAR = re.compile(r"(?m)^(\t*)\d+ menu bar\b.*\n((?:\1\t.*\n)*)")
_LINUX_TOP = re.compile(r"(\t+)(\d+) menu(?: \([a-z, -]+\))? .+\n\1\tChildren: 0/(\d+) read; partial: .*\n(?:\1\t.*\n)*")
# Said of every element that is read by itself. A menu is whole when it also has as many commands as its window says.
_LINUX_LEFT_OUT = frozenset({"Window tree partial: Only the parent of the requested node was not read.",
                             "Window tree partial: Related objects remain unread within this node/depth/time budget."})
_QUOTED = re.compile(r'"(?:[^"\\]|\\.)*"')
_PARTLY = re.compile(r"\b(?:partial|incomplete|unavailable|diff)\b")
_ELLIPSIS = re.compile(r"\s*(?:…|\.\.\.)$")
_KEY = re.compile(r"\s*\([A-Za-z0-9]\)$")  # as in "导出(E)...", which nobody says

# Every other command gets the question to the model that a click on a button gets. Nothing here undoes, clears, closes or sends.
_HARMLESS = frozenset(map(plain, (
    "New", "New Window", "New Tab", "Open", "Save", "Save As", "Copy", "Select All", "Find", "Find Next", "Find Previous", "Print", "Page Setup",
    "Zoom", "Zoom In", "Zoom Out", "Actual Size", "Minimize", "Enter Full Screen", "Exit Full Screen", "Full Screen", "Show Ruler", "Hide Ruler", "Word Wrap", "Status Bar",
    "Bold", "Italic", "Underline",
    "新建", "新建窗口", "新建标签页", "打开", "保存", "存储", "另存为", "拷贝", "复制", "全选", "查找", "查找下一个", "查找上一个", "打印", "页面设置",
    "缩放", "放大", "缩小", "实际大小", "最小化", "进入全屏幕", "退出全屏幕", "全屏", "显示标尺", "隐藏标尺", "自动换行", "状态栏", "粗体", "斜体", "下划线",
    "新增", "新增視窗", "開啟", "打開", "儲存", "另存新檔", "拷貝", "複製", "全選", "尋找", "尋找下一個", "尋找上一個", "列印", "縮放", "縮小", "實際大小",
    "顯示尺標", "隱藏尺標", "自動換行", "狀態列", "粗體", "斜體", "底線",
)))

# These only sound like closing. The last one is Undo in Traditional Chinese.
_ENDS_NOTHING = _HARMLESS | frozenset(map(plain, ("Close-Up", "Restart Playback", "跳到结束", "還原")))
# Menus that list people, apps, files, pages or scripts, whose names are no commands.
_LISTS = frozenset(map(plain, (
    "Share", "Open Recent", "Recent", "Recent Items", "Recent Files", "Recently Closed", "History", "Bookmarks", "Favorites", "Services", "Open With", "Send To", "Move To", "Copy To",
    "Scripts", "Macros", "Zuletzt benutzt",
    "共享", "分享", "打开最近使用", "最近使用", "最近打开", "最近的项目", "最近关闭", "历史记录", "书签", "收藏夹", "服务", "打开方式", "发送到", "移到", "移动到", "拷贝到", "脚本",
    "打開最近使用過的檔案", "最近使用過的項目", "瀏覽記錄", "書籤", "喜好項目", "服務", "打開檔案的應用程式", "移至", "腳本", "指令碼", "工序指令",
)))
_WINDOW = re.compile(r'(?m)^Window \d+: ("(?:[^"\\]|\\.)*")')


@dataclass(frozen=True)
class Item:
    number: int
    path: tuple[str, ...]  # the names of its menus, then its own
    enabled: bool
    opens: bool  # a menu of its own


def _read(app: str, reads: Iterable[str]) -> str:
    """Prints what the reads say in one line, because the driver may leave out or reorder what it shows of them itself."""
    return _telling(app, ", ".join(f'app.read(view="tree", {options}full=True).text' for options in reads))


def _telling(app: str, told: str) -> str:
    return f"import json\napp = computer.app({json.dumps(app)})\nprint({json.dumps(_TOLD)} + json.dumps([{told}]))"


def bar_code(seen: str, app: str, window: int) -> str:
    """A read of the whole app: a read of one window leaves out the menu bar."""
    return _read(app, [""])


def menus_code(seen: str, app: str, window: int) -> str | None:
    """A read of each menu in the menu bar that was read just before."""
    titles = [title for told in _told(seen)[:1] for title in _titles(told[0])]
    return _read(app, [f"menu_path=[{json.dumps(title)}], window={window}, " for title in titles]) if titles else None


def _told(seen: str) -> list[list[str]]:
    return [json.loads(line.removeprefix(_TOLD)) for line in seen.split("\n") if line.startswith(_TOLD)]


def _titles(tree: str) -> list[str]:
    """The menus beside the Apple menu, or none where the menu bar is not known for sure."""
    lines = tree.split("\n")
    if lines.count(_BAR) != 1:
        return []
    first, *rest = [shown_name(row[1]) for line in lines[lines.index(_BAR):] if (row := _TOP.fullmatch(line))] or [""]
    return rest if first == _APPLE else []


def _commands(rows: str) -> list[str]:
    """The lines of a menu without what an item without a name shows in itself, such as the search field of the Help menu."""
    def bare(view: re.Match[str]) -> str:
        return view[1] + "".join(line for line in re.findall(".*\n", view[0]) if _PARTLY.search(_QUOTED.sub("", line)))

    return _VIEW.sub(bare, rows).split("\n")


def _in_part(lines: list[str]) -> bool:
    """Whether a menu says that something is missing, or has a line that may be a command and is not understood."""
    others = [line.strip() for line in lines if not _ROW.fullmatch(line)]
    return any(line[:1].isdecimal() or _PARTLY.search(_QUOTED.sub("", line)) for line in others)


def _items(menu: str, lines: list[str]) -> Iterator[Item]:
    rows = [row for line in lines if (row := _ROW.fullmatch(line))]
    path: list[str] = []
    for row, after in zip(rows, [*rows[1:], None]):
        depth, name = len(row["tabs"]), shown_name(row["name"] or "").strip()
        path = [*path[:depth], *[""] * (depth - len(path)), name]
        if name and depth:  # on Linux a menu has the name itself
            yield Item(int(row["number"]), tuple(filter(None, (menu, *path))), "disabled" not in (row["states"] or ""),
                       not row["item"] or after is not None and len(after["tabs"]) > depth)


Listed = tuple[tuple[str, ...], bool, str]  # the names of a command's menus and its own, whether it opens a menu, and its shortcut


def listed(found: Iterable[Listed]) -> str:
    """Commands that were read another way, for ``items``. An app may grey one out only when its menu opens."""
    return _LISTED + json.dumps(list(found))


def _mac_items(titles: list[str], menus: list[str]) -> tuple[Item, ...]:
    shown = [menu.partition(f"\n{_SCOPE}\n") for menu in menus]
    if any(not scope or not _MAIN.match(head) or _in_part([*head.split("\n"), *_commands(rows)]) for head, scope, rows in shown):
        return ()
    return tuple(item for title, (_, _, rows) in zip(titles, shown) for item in _items(title, _commands(rows)))


def _tops(tree: str) -> list[tuple[int, int]]:
    """The number of each menu in the one menu bar of a Linux window, and of the commands that it has itself."""
    bars = [bar[2] for bar in _LINUX_BAR.finditer(tree)]
    menus = list(_LINUX_TOP.finditer(bars[0])) if len(bars) == 1 else []
    return [(int(menu[2]), int(menu[3])) for menu in menus] if "".join(menu[0] for menu in menus) == "".join(bars) else []


def linux_code(seen: str, app: str, window: int) -> str | None:
    """A read of each menu in the menu bar of the window that was read just before."""
    reads = ", ".join(f"app.element({number}).read().text" for number, _ in _tops(seen))
    return _telling(app, reads) if reads else None


def _linux_items(menus: list[str], counts: list[int]) -> tuple[Item, ...]:
    lines = [[line for line in menu.split("\n") if line not in _LINUX_LEFT_OUT and not line.lstrip().startswith("Description: ")] for menu in menus]
    if any(_in_part(menu) or sum(bool(re.match(r"\t\d", line)) for line in menu) != count for menu, count in zip(lines, counts)):
        return ()
    return tuple(item for menu in lines for item in _items("", menu))


def press_on_linux(control: Control, app: str, window: int, markers: tuple[str, str, str]) -> str:
    pressed, sent, _ = map(json.dumps, markers)
    return f'computer.app({json.dumps(app)}).element({control.number}).perform_action("click")\nprint({pressed})\nprint({sent})'


def items(seen: str) -> tuple[Item, ...]:
    """Every command in the menus, or none when a part of them was not read: only then is one match the only one."""
    for line in seen.split("\n"):
        if line.startswith(_LISTED):
            return tuple(Item(-1, tuple(path), True, opens) for path, opens, _ in json.loads(line.removeprefix(_LISTED)))
    match _told(seen):
        case [[bar], menus] if len(titles := _titles(bar)) == len(menus):
            return _mac_items(titles, menus)
        case [menus] if len(counts := [count for _, count in _tops(seen)]) == len(menus):
            return _linux_items(menus, counts)
    return ()


def label_of(control: Control, seen: str) -> str:
    """How the driver would write a command of ``listed``."""
    rows = (row for line in seen.split("\n") if line.startswith(_LISTED) for row in json.loads(line.removeprefix(_LISTED)))
    return next(f"menu item {path[-1]}, Shortcut: {shortcut}" for path, _, shortcut in rows if BETWEEN.join(path) == control.name)


def _bare(name: str) -> str:
    return plain(_KEY.sub("", _ELLIPSIS.sub("", name)))


def _named(seen: str, name: str) -> Item | None:
    wanted = _bare(name)
    found = [item for item in items(seen) if wanted and _bare(item.path[-1]) == wanted]
    return found[0] if len(found) == 1 else None


def _as_control(item: Item) -> Control:
    """It goes by the names of its menus and its own."""
    return Control(item.number, "menu", BETWEEN.join(item.path), item.enabled, None, False, False)


def find(seen: str, name: str, kind: str | None, literal: str) -> Control | None:
    """The one command with this whole name, greyed out or not."""
    item = _named(seen, name)
    return None if item is None or item.opens else _as_control(item)


def _only_there(seen: str, item: Item) -> bool:
    """Whether nothing else that is known of can have this name: a thing in the window, another window, or what a menu lists."""
    shown = [control.name for control in controls(seen.partition(FURTHER)[0])]
    windows = [json.loads(title) for title in _WINDOW.findall(seen)]
    return bool(shown) and _bare(item.path[-1]) not in map(_bare, shown + windows) and not _LISTS.intersection(map(_bare, item.path[:-1]))


def find_place(seen: str, name: str, kind: str | None, literal: str) -> Control | None:
    """The one command or submenu with this whole name. Without "in the menu" in the question, it may be about something else of that name."""
    item = _named(seen, name)
    return None if item is None or not kind and not _only_there(seen, item) else _as_control(item)


def _name_on(label: str) -> str:
    row = _LABEL.fullmatch(label)
    return shown_name(row[1]).strip() if row else ""


def can_lose(label: str) -> bool:
    """Whether the command closes, quits or reverts, by its words or by its shortcut in any language, or is one that the gate asks about."""
    name, shortcut = _name_on(label), _SHORTCUT.search(label)
    chord = "+".join(_GLYPHS.get(key, key) for key in (*shortcut[1], shortcut[2])) if shortcut else label.partition(", Shortcut: ")[2].replace("Strg", "Ctrl")
    ends = _bare(name) not in _ENDS_NOTHING and _ENDS.search(name)
    return bool(ends or risky_element(f"menu item {name}") or chord and what_it_does(chord))


def harmless(label: str, path: str) -> bool:
    """Whether the name alone says so: it is on the list, or it ends in an ellipsis, with which an app says that it asks for more first.
    A menu that lists files or scripts can have any name in it."""
    name = _name_on(label)
    listed = _LISTS.intersection(map(_bare, path.split(BETWEEN)[:-1]))
    return not listed and (bool(_ELLIPSIS.search(_KEY.sub("", name))) or _bare(name) in _HARMLESS)
