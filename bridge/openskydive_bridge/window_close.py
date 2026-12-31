"""The one place that tells whether a step closes a window, and which: for both modes and for every way to write it.

Known are ``close_window``, a window's own "Window.Close" action and the shortcuts that close a window, called directly, by
``getattr`` or through a name, also one that an earlier step gave. So is the close button of a title bar, which
element_labels.py tells by its role or by where it stands. An action whose name the code does not show may be a close."""

import ast
import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace

from .chords import RISKY_CHORDS, Pressed, normalize_chord, what_it_does
from .code_apps import CLOSE_ACTION, FRONT, PRESSES, UNKNOWN, Aim, App, Reading, Site, Text, closes_by_text
from .confirmation import instruction
from .gate import input_taken, takes_over_input
from .kept_names import KeptNames
from .messages import Message
from .runs_commands_fixed import WINDOWS_EXPLORER

MAX_TITLE = 80  # characters of a window's title in a question or a note
_EXPLORER = WINDOWS_EXPLORER | {"资源管理器"}
_UNSEEN = frozenset({"Cc", "Cf", "Cn", "Co", "Cs", "Zl", "Zp"})
CLOSE_CHORDS = frozenset(chord for chord, does in RISKY_CHORDS.items() if does.code in (
    "shortcut.closes", "shortcut.closesWindow", "shortcut.closesAll", "shortcut.closesAllTabs"))
_ALL = frozenset({"super+alt+w"})  # closes every window of its app
_TYPES = frozenset({"type_text", "paste"})
_PRESS_KEYS = frozenset({"enter", "return", "space", " "})  # they press the button they are sent to
_AGAIN = (ast.For, ast.AsyncFor, ast.While, ast.comprehension, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp,
          ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)


@dataclass(frozen=True)
class Target:
    app: str  # "" when it is not known
    window: int | None = None
    many: bool = False  # it may close more than one window
    sure: bool = True  # False where the code does not show whether it closes one
    told: bool = True  # False where it closes one window, and the code does not show which
    may: frozenset[int] | None = None  # each window it may close; None: any of the app
    front: bool = False  # it is a shortcut for whichever window has the keyboard


@dataclass(frozen=True)
class Named:
    """What the question can say of the windows of one app that a step may close."""

    app: str
    titles: tuple[str, ...] = ()
    unread: bool = False  # it may also close one whose title is not known
    windows: frozenset[int] | None = None  # the numbers of all of them; None when the app's windows cannot be read
    fixed: bool = False  # the code itself says the numbers: no other window can take their place
    why: str = ""  # why there is not one title, for the run log


@dataclass(frozen=True)
class WindowClose:
    """What a step may close: a target for each app, none when that cannot be told."""

    targets: tuple[Target, ...] = ()
    ways: str = ""  # how the code writes it, for the run log: kinds only, nothing the code says

    @property
    def app(self) -> str:
        names = [*dict.fromkeys(target.app for target in self.targets)]
        return ", ".join(names) if all(names) else ""

    def question(self, step: str, named: tuple[Named, ...] = (), scrub: Callable[[str], str] = str) -> str:
        """``named``: from ``named_windows``, for the windows that are open now."""
        if self is NO_CLOSE:
            return step
        titles = [scrub(title) for each in named for title in each.titles]
        unread = any(each.unread for each in named)
        if self.app and len(titles) == 1 and not unread:
            return Message("ask.closesNamedWindow", step=instruction(step), app=self.app, window=titles[0])
        if self.app and titles:
            windows: str = ", ".join(f"“{title}”" for title in titles)
            if unread:
                windows = Message("ask.andAnUnreadWindow", windows=windows)
            return Message("ask.closesOneOfWindows", step=instruction(step), app=self.app, windows=windows)
        if self.app and len(self.targets) == 1 and self.targets[0].sure and not self.targets[0].many:
            return Message("ask.closesUnreadWindow", step=instruction(step), app=self.app)
        if self.app:
            return Message("ask.closesWindow", step=instruction(step), app=self.app)
        return Message("ask.unknownWindow", step=instruction(step))


NO_CLOSE = WindowClose()


@dataclass(frozen=True)
class _Found:
    """One place in the code that may close a window."""

    apps: frozenset
    window: object
    place: tuple[int, int] = (0, 0)
    every: bool = False  # it closes all of them
    may: frozenset | None = None  # as ``Closing.may``
    way: str = "unread"
    front: bool = False


_Span = tuple[tuple[int, int], tuple[int, int]]
# The windows whose close button an element of these apps may be, and whether it can be nothing else.
ClosedBy = Callable[[Aim, frozenset[str]], tuple[frozenset[int | None], bool]]


def window_close(reading: Reading, pressed: Pressed, kept: KeptNames, front: Callable[[], str],
                 closed_by: ClosedBy = lambda aim, apps: (frozenset(), False),
                 every: bool = True, refuses: bool = False) -> WindowClose:
    """``front``: gives the app that has the keyboard, called only for a close that goes there. ``every``: with each way in which the step may close a window, for a question
    that names them all; not needed where nothing is asked. ``refuses``: the driver presses no shortcut that was not asked
    about, so that a key that is not shown closes nothing unless the question has a shortcut that does."""
    closes = [close for close in reading.closes if close.called and close.sure]
    found = [_Found(close.apps, close.window, close.place, may=close.may, way=close.way) for close in closes]
    chords = {chord for chord in pressed.known if chord in CLOSE_CHORDS}
    # Keys that this code does not show are asked about, or refused by the driver, whatever they do.
    shown = chords or every and not refuses or kept.used_by(reading.code)
    presses = [site for site in reading.sites if shown and site.method == "press_key" and closes_by_key(site.text)]
    found += [_Found(site.apps, site.window, site.place, (both := normalize_chord(site.text) in _ALL), None if both else site.may,
                     "shortcut", front=not site.aims) for site in presses]
    if chords and not presses:  # it is there, but not where it goes
        found.append(_Found(frozenset({UNKNOWN}), UNKNOWN, every=True, way="shortcut"))
    buttons = {here: [pressed_on for site in reading.sites if site.kept is here and _presses(site)
                      if (pressed_on := _by_button(site, closed_by))] for here in (False, True)}
    # Where the method was taken says it already; an earlier step may have taken it.
    by_button = buttons[False] or buttons[True]
    found += [button for button, sure in by_button if sure]
    kept_on = [_Found(close.apps, UNKNOWN, close.place, True, way="kept") for close in reading.closes if close.sure]
    perhaps = [_Found(close.apps, close.window, close.place, may=close.may, way=close.way)
               for close in reading.closes if not close.sure]
    perhaps += [button for button, sure in by_button if not sure]
    if not found:  # a method that is only kept or handed on: what it is given to may use it on every window
        found = kept_on
    if not found and not perhaps and kept.used_by(reading.code) and any(closes_by_text(step.code) for step in kept.stored):
        found.append(_Found(frozenset({UNKNOWN}), UNKNOWN, way="kept"))
    if every:
        if buttons[False]:
            perhaps += [button for button, _ in buttons[True]]
        if apps := _unseen(reading, bool(chords), refuses, kept, bool(found or perhaps)):
            perhaps.append(_Found(apps, UNKNOWN, every=True, way="kept"))
    if not found and not perhaps:
        return NO_CLOSE
    again = _repeated(reading.code)
    return WindowClose(_targets(found, front, again, True) + _targets(perhaps, front, again, False),
                       ",".join(sorted({each.way for each in found + perhaps})))


def _unseen(reading: Reading, chords: bool, refuses: bool, kept: KeptNames, closes: bool) -> frozenset:
    """The apps that the step may close any window of in a way that is not followed: by a method that is taken and called
    where that is not seen, or by what an earlier step left. ``closes``: it closes one in a way that is followed."""
    later = kept.uses(reading.code) - reading.clear
    codes = [reading.code, *(step.code for step in kept.stored if later)]
    texts = [value.value for held in reading.any.values() for value in held if isinstance(value, Text)]
    texts += [text for code in codes for text in _texts(code)]
    # Beside another close, each key and each action that is not told counts as one: the question names every window it may reach.
    keys = chords or not refuses and (closes or any(map(closes_by_key, texts)))
    acts = closes or any(CLOSE_ACTION in text.casefold() for text in texts)
    methods = {"close_window"} | ({"press_key"} if keys else set()) | ({"perform_action", "invoke"} if acts else set())
    apps = frozenset().union(*(reading.loose.get(method, frozenset()) for method in methods))
    if keys:
        apps = apps.union(*(site.apps for site in reading.sites if site.method == "press_key" and site.text is None))
    if later and (keys or acts or any(map(closes_by_text, codes))):
        apps |= reading.earlier or {UNKNOWN}
    return apps


def _texts(code: str) -> list[str]:
    try:
        return [node.value for node in ast.walk(ast.parse(code)) if isinstance(node, ast.Constant) and isinstance(node.value, str)]
    except (SyntaxError, ValueError, RecursionError):
        return []


def _targets(found: list[_Found], front: Callable[[], str], again: list[_Span], sure: bool) -> tuple[Target, ...]:
    apps: dict[str, list[_Found]] = {}
    for each in found:
        number = each.window if type(each.window) is int or each.window is None else UNKNOWN
        every = each.every or type(number) is not int and any(start <= each.place <= end for start, end in again)
        for app in {_name(value, front).casefold() for value in each.apps}:
            apps.setdefault(app, []).append(replace(each, window=number, every=every))
    written = {name.casefold(): name for each in found
               for name in sorted((_name(value, front) for value in each.apps), reverse=True)}
    return tuple(_target(written[app], places, sure) for app, places in sorted(apps.items()))


def _presses(site: Site) -> bool:
    """Whether this may press the element it is done on."""
    if site.method == "press_key" and not site.kept:
        return site.text is None or site.text.casefold() in _PRESS_KEYS
    return site.kept or site.method in PRESSES or site.method in _TYPES


def _by_button(site: Site, closed_by: ClosedBy) -> tuple[_Found, bool] | None:
    """The window whose close button this may press, and whether it can press nothing else."""
    apps = frozenset(value.selector.casefold() for value in site.apps if isinstance(value, App))
    known = apps if len(apps) == len(site.apps) else frozenset()
    told = [(aim, *closed_by(aim, known)) for aim in site.aims]
    windows = {window if aim.window is None else aim.window for aim, held, _ in told for window in held}
    if not windows:
        return None
    may = frozenset(windows) if all(type(window) is int for window in windows) else None
    if site.window is not None:
        windows, may = {site.window}, site.may
    sure = all(sure for *_, sure in told)
    if site.method in _TYPES and not site.kept and not sure:
        return None  # typing is for a field: only into this very button may it press it
    window = windows.pop() if len(windows) == 1 else UNKNOWN
    return (_Found(site.apps, window, site.place, may=may, way="button"),
            sure and (site.method != "press_key" or site.text is not None))


def closes_by_key(text: str | None) -> bool:
    return text is not None and what_it_does(text) is not None and normalize_chord(text) in CLOSE_CHORDS


def _name(value: object, front: Callable[[], str]) -> str:
    name = value.selector if isinstance(value, App) else front() if value == FRONT else ""
    return name if name.isprintable() else ""


def _target(app: str, places: list[_Found], sure: bool) -> Target:
    windows = {each.window for each in places}
    one = len(windows) == 1 and (len(places) == 1 or all(type(window) is int for window in windows))
    window = windows.pop() if one else None
    told = [each.may for each in places]
    may = None if None in told else frozenset().union(*told)
    front = may == {None} and len(places) == 1 and places[0].front and not places[0].every
    if may is not None and None in may:
        may = None
    return Target(app, window if type(window) is int else None, not one or any(each.every for each in places), sure,
                  window is not UNKNOWN, may, front)


def _repeated(code: str) -> list[_Span]:
    try:
        nodes = ast.walk(ast.parse(code))
    except (SyntaxError, ValueError, RecursionError):
        return []
    return [((node.lineno, node.col_offset), (node.end_lineno or 0, node.end_col_offset or 0))
            for node in nodes if isinstance(node, _AGAIN) and hasattr(node, "lineno")]


_ROW = re.compile(r"""\bapp=\d+ window=(\d+) ('(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*"|<untitled>)""")


def list_windows(app: str) -> str:
    return f"print(computer.list_windows(app_name={app!r}))"


def windows_in(text: str, newest_last: bool) -> list[tuple[int, str]]:
    """The windows a list shows, number and title, the one used last first."""
    rows = {int(row[1]): _written(row[2]) for row in _ROW.finditer(text)}
    return [*reversed(rows.items())] if newest_last else [*rows.items()]


def _is_explorer(app: str) -> bool:
    return app.casefold().removesuffix(".exe") in _EXPLORER


def _folders(app: str, windows: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """The windows without the desktop and the taskbar (no title), which are File Explorer's too and stand before a folder in
    the list when they were used last. All of them where it has no other."""
    if not _is_explorer(app):
        return windows
    return [row for row in windows if row[1] not in ("", "Program Manager")] or windows


def _written(title: str) -> str:
    try:
        return "" if title == "<untitled>" else str(ast.literal_eval(title))
    except (SyntaxError, ValueError):
        return ""


def shown_title(title: str) -> str:
    """A window's title on one line, without characters that are not seen, and cut where it is long."""
    seen = "".join(" " if unicodedata.category(c) in _UNSEEN else c for c in title[:10 * MAX_TITLE])
    seen = " ".join(seen.split())
    return seen if len(seen) <= MAX_TITLE else seen[:MAX_TITLE - 1].rstrip() + "…"


def named_windows(close: WindowClose, windows: Mapping[str, list[tuple[int, str]] | None],
                  shortcut: bool) -> tuple[Named, ...]:
    """Every window that this step may close, app by app: the one it closes where that can be told, and otherwise each
    that it may be. ``shortcut``: its keys go to the window in front, which is the app's one used last."""
    apps: dict[str, list[Target]] = {}
    for target in close.targets:
        apps.setdefault(target.app.casefold(), []).append(target)
    return tuple(_named(targets, windows.get(targets[0].app), shortcut) for targets in apps.values())


def _named(targets: list[Target], rows: list[tuple[int, str]] | None, shortcut: bool) -> Named:
    app = targets[0].app
    if not app:
        return Named(app, unread=True, why="app_unknown")
    if rows is None:
        return Named(app, unread=True, why="list_not_read")
    fixed = all(target.may is not None for target in targets)
    if fixed:
        numbers = frozenset().union(*(target.may for target in targets))
    elif shortcut and len(targets) == 1 and targets[0].front:
        numbers = frozenset(number for number, _ in rows[:1])
    else:
        numbers = frozenset(number for number, _ in rows)
    titles = {number: shown_title(title) for number, title in rows if number in numbers}
    unread = not titles or len(titles) < len(numbers) or not all(titles.values())
    if len(numbers) > 1:
        why = "several_windows" if fixed else "any_window"
    else:
        why = "" if not unread else "no_title" if titles else "not_listed"
    return Named(app, tuple(title for title in titles.values() if title), unread, numbers, fixed, why)


def same_windows(asked: tuple[Named, ...], now: tuple[Named, ...]) -> bool:
    """Whether a step that may close these windows now can close none that the question did not name."""
    before = {each.app: each for each in asked}
    return all(each.windows and each.windows <= (before[each.app].windows or frozenset()) for each in now
               if before[each.app].titles and not each.fixed)


def _names_it(words: str, app: str, number: int, windows: list[tuple[int, str]]) -> bool:
    """Whether the words have the title of this window, or a whole part of it that no other window of the app has."""
    parts = {n: {part.strip(" *").casefold() for part in re.split(r"\s[-–—|]\s", title)} for n, title in windows}
    if _is_explorer(app):  # a setting of File Explorer has the folder's whole path as the title
        for held in parts.values():
            held |= {part.rstrip("\\").rpartition("\\")[2] for part in held if re.match(r"[a-z]:\\|\\\\", part)}
    others = set().union(*(held for n, held in parts.items() if n != number)) | {app.casefold(), ""}
    return any(re.search(rf"(?<![a-z0-9]){re.escape(part)}(?![a-z0-9])", words.casefold())
               for part in parts.get(number, set()) - others)


class ClosedWindows:
    """What one request of the user has closed so far. Nothing here asks: it keeps a request to close one window from
    closing more, and has the model look at the user's words again before it closes a second one."""

    def __init__(self) -> None:
        self._closed: dict[str, set[int]] = {}
        self._stood: dict[str, set[int]] = {}  # the windows the app had when its first one was closed
        self._told: set[str] = set()
        self._checked: set[str] = set()  # the apps the model was told the window used last of

    def not_now(self, words: str, target: Target, windows: list[tuple[int, str]] | None) -> str | None:
        """Why this close is not run, for the model, or None."""
        app = target.app.casefold()
        if not app or not target.sure:
            return None
        one = requested_close(words, target.app)
        shown = [number for number, _ in windows or ()]  # a step that closes them all closes the desktop too
        own = [number for number, _ in _folders(app, windows or [])]
        closed = self._closed.get(app, set())
        others = self._stood.get(app, set()) - closed
        if closed:
            more = target.window in others if target.window is not None else bool(others.intersection(shown))
        else:
            more = target.many and (windows is None or len(shown) > 1)
        if more:
            if one:
                left = "" if windows is None else f" {len(own)} open now."
                return ONLY_ONE.format(app=target.app, left=left)
            if app not in self._told:
                self._told.add(app)
                return ONLY_IF_ALL.format(app=target.app)
        elif (not closed and target.window in shown and target.window != own[0] and app not in self._checked
              and not _names_it(words, target.app, target.window, windows or [])):
            self._checked.add(app)
            return THE_LATEST.format(app=target.app, count=len(own), window=own[0])
        return None

    def goes(self, target: Target, windows: list[tuple[int, str]] | None, titled: bool = True) -> str | None:
        """Notes a close that is let through. What the model is told with the step's result, where the app has more windows,
        with the title of the one it closes where ``titled``."""
        app, rows = target.app.casefold(), dict(windows or ())
        if not app or not target.sure:
            return None
        self._stood.setdefault(app, set(rows))
        own = dict(_folders(app, windows or []))
        number = target.window if target.window is not None else next(iter(own), None)
        self._closed.setdefault(app, set()).update(rows if target.many else () if number is None else (number,))
        if number is None or number in own:
            rows = own  # what is told of
        if len(rows) < 2:
            return None
        if target.many:
            return SEVERAL_WENT.format(app=target.app, count=len(rows))
        title = shown_title(rows.get(number, "")) if titled and number is not None else ""
        which = f"window {number}" + (f" ({title!r})" if title else "") if target.told else "one of them"
        return ONE_WENT.format(app=target.app, count=len(rows), which=which, left=len(rows) - 1)


ONLY_ONE = ("Not run: the user asked to close one {app} window, and one was closed or this step closes several.{left} Leave the "
            "others open, and tell the user which one was closed and how many are left.")
ONLY_IF_ALL = ("Not run: this closes more than one {app} window. Send the same step again only if the user asked for all of them, "
               "or for this one too. Otherwise close only the one used last, and tell the user how many are left.")
THE_LATEST = ("Not run: {app} has {count} windows, and this step closes another one than the one used last, which is "
              "window={window}. If the user's words say it is this one, send the same step again. If not, close "
              "window={window} and leave the others open. Do not ask the user which.")
WINDOWS_CHANGED = ("Not run: the open windows changed while the user was asked, so this step may close one that the question did not "
                   "name. List the windows again, and send the step again with the number of the window written in it.")
ONE_WENT = ("({app} had {count} windows, and this step closes {which}. If it is gone, {left} more stay open: tell the user which "
            "one was closed and how many are left. If the app asks whether to save, leave that to the user unless they said.)")
SEVERAL_WENT = ("({app} had {count} windows before this step. Tell the user what was closed and what is still open. If the app asks "
                "whether to save, leave that to the user unless they said.)")


# All that code may be made of to be known to only close windows. What is not listed is not known.
_PLAIN = (ast.Module, ast.Assign, ast.Expr, ast.For, ast.If, ast.Constant, ast.Name, ast.Attribute, ast.Call, ast.keyword,
          ast.List, ast.Tuple, ast.Subscript, ast.JoinedStr, ast.FormattedValue, ast.Compare, ast.BoolOp, ast.UnaryOp,
          ast.expr_context, ast.cmpop, ast.boolop, ast.unaryop)
_CLOSES = frozenset({"close_window", "focus"})  # bringing a window to the front changes nothing in it
_MAY_CLOSE = frozenset({"perform_action", "invoke", "press_key"})  # each call is held to what closes a window
_LOOKS = frozenset({"app", "list_apps", "list_windows"})  # of ``computer``
_ON_TEXT = frozenset({"lower", "casefold", "strip", "startswith", "endswith"})
_BUILT_IN = frozenset({"print", "range", "len", "str", "int", "enumerate"})


def only_closes(tree: ast.AST, code: str) -> bool:
    """Whether the code is known to close windows, however many and of whichever apps, and to do nothing else but look.
    Every call in it must be one that is listed here, written out where it is called."""
    taken = {getattr(node, "attr", None) for node in input_taken(tree)}
    closes = taken & (_MAY_CLOSE | {"close_window"})
    return (bool(closes) and taken <= _CLOSES | _MAY_CLOSE and ("press_key" in taken or not takes_over_input(code))
            and all(isinstance(node, _PLAIN) and _known(node) for node in ast.walk(tree)))


def _known(node: ast.AST) -> bool:
    match node:
        case ast.Call(func=ast.Name(id=name)):
            return name in _BUILT_IN
        case ast.Call(func=ast.Attribute(attr="press_key"), args=[ast.Constant(value=str() as key)]):
            return closes_by_key(key)
        case ast.Call(func=ast.Attribute(attr="perform_action" | "invoke"), args=[ast.Constant(value=str() as action)], keywords=[]):
            return action.casefold() == CLOSE_ACTION
        case ast.Call(func=ast.Attribute(attr="element"), args=[ast.Constant()]):
            return True
        case ast.Call(func=ast.Attribute(value=ast.Name(id="computer"), attr=name)):
            return name in _LOOKS
        case ast.Call(func=ast.Attribute(attr="read"), args=[], keywords=[]):
            return True  # with anything given, it may open a menu or bring the window to the front
        case ast.Call(func=ast.Attribute(attr=name)):
            return name in _CLOSES | _ON_TEXT
        case ast.Call():
            return False
        case ast.Attribute(attr=name, ctx=context):
            return isinstance(context, ast.Load) and not name.startswith("_")
        case ast.Subscript(ctx=context):
            return isinstance(context, ast.Load)
        case ast.Name(id=name, ctx=ast.Store()):
            return name != "computer" and name not in _BUILT_IN
    return True


def requested_close(words: str, app: str) -> bool:
    match = re.fullmatch(r"(?:(?:please )?close |(?:请)?关闭 *)(.+?)[.。!！]?", words.strip(), re.I)
    if not match:
        return False
    target = match[1].casefold()
    return target == app.casefold() or {target, app.casefold()} == {"calculator", "计算器"}
