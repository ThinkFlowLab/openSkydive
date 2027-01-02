"""Asking before input runs as a command: which apps do that, and what a step would run there.

In most apps typed text is text. In a terminal it is a command that reaches every file, past the checks on the
model's own code (code_check.py). So in Safe mode input to such an app is asked about, with the command itself in the
question, unless the model said that the step is harmless (authorizer.py). Normal mode does not ask about it. It only
adds questions: nothing here lets a step through.

An app counts by what it is, never by the words typed into it:

- it has a command-line session under it now (on macOS and Linux a process on a terminal device the app gave it;
  on Windows a console window, a console program or a console host);
- or it tells the system it is for that (macOS: the Shell role for executables; Linux: ``TerminalEmulator``);
- or it is one of the system's own that does it without either, by its fixed id (macOS: Script Editor, Automator;
  Windows: PowerShell ISE and the Run dialog). Those ids are in runs_commands_fixed.py, each with the reason.

Launchers that take a command line beside their search (Linux: Alt+F2, KRunner, rofi; the Windows search) are
asked about for typing only. A file manager (Windows) is asked about for keys that may take files away or start one.
Developer tools (an editor with a terminal pane, none open yet) may open one within a step, which the apps, read before
it, do not show: a line typed after that is not run, and the model is told to send it in a call of its own.

``Apps`` is what a platform's reader says (runs_commands_mac.py, _linux.py, _windows.py), read just before each step
that sends input. ``CommandInput`` joins it with where the step's input goes (code_apps.py). An app is one app under
every name it has (its program, its path, a shortcut's name, a window's title): ``_known_as`` finds those the reader knows
it by, and all is judged by them. What still cannot be told is not asked about: the step is not run, and the model is
told why (authorizer.py).
"""

import ast
import json
import logging
import re
import sys
import threading
import unicodedata
from dataclasses import dataclass, field, replace
from enum import Enum
from functools import reduce
from typing import TYPE_CHECKING, Callable, Iterable, Mapping

from .app_names import AppNames
from .messages import Message
from .code_apps import FRONT, HARMLESS, POINTS, TYPES, UNKNOWN, UNNAMED, App, CodeApps, Reading, Site
from .typed_text import as_typed

if TYPE_CHECKING:
    from .classic_menu import OpenMenus
    from .replace_question import FileWindows

log = logging.getLogger(__name__)


class Kind(Enum):
    COMMANDS = "runs what is typed or clicked in it as commands"
    LAUNCHER = "may run a line typed into it"
    HOST = "may open a command line in itself"  # a developer tool: its terminal pane, a command palette
    UNLISTED = "is in no list"  # not open, or open under a name the system does not list


_MODIFIERS = {"cmd": "super", "command": "super", "win": "super", "windows": "super", "meta": "super",
              "control": "ctrl", "option": "alt", "opt": "alt"}


def chord(key: str) -> frozenset[str]:
    """A shortcut's keys, whatever their order and names: ``Win+R`` is ``super+r``."""
    parts = [part.strip().casefold() for part in key.split("+")]
    return frozenset(_MODIFIERS.get(part, part) for part in parts)


def pastes(key: str) -> bool:
    """Whether this shortcut pastes."""
    return chord(key) in _PASTES


def plain(name: str) -> str:
    """An app's name as it is compared: case and spaces around it ignored, and the ending of its file."""
    text = unicodedata.normalize("NFC", name).strip().casefold().rstrip("/")
    for ending in (".app", ".exe", ".desktop"):
        text = text.removesuffix(ending)
    return text


@dataclass(frozen=True)
class Apps:
    """What the computer's apps do with input, now. Every name an app may be bound by is ``plain``: the names it
    shows, its file's name, its id, its path."""

    commands: frozenset[str] = frozenset()  # apps that run their input as commands, open or not
    launchers: frozenset[str] = frozenset()
    hosts: frozenset[str] = frozenset()  # developer tools with no command line open now
    files: frozenset[str] = frozenset()  # file managers (Windows), where a key may take a file away or open one
    naming: frozenset[str] = frozenset()  # the windows, by title, where a file's name is open for typing: Enter ends that
    all_naming: bool = False  # so has every folder window
    others: frozenset[str] = frozenset()  # names of apps known to be none of these
    other_screens: frozenset[str] = frozenset()  # apps that show another computer, which gets their keys
    whole: bool = True  # False: read for one step (``of``), so an open app may be in no set, and ``open`` may be missed
    # The titles of all open windows, where the reader sees them, each with a name for the process that has it. That name is
    # in the sets above too: a title may change at any time, its process does not.
    windows: Mapping[str, frozenset[str]] = field(default_factory=dict)
    open: bool = False  # an app in ``commands`` is open
    front: Kind | None = None  # what the app in front is
    front_known: bool = True  # False: it could not be told
    front_name: str = ""
    # The system's own shortcuts that open a place to type a command: what the same step types after one goes there,
    # wherever its code sends it. Each is ``chord(...)``.
    run_keys: frozenset[frozenset[str]] = frozenset()
    switch_keys: frozenset[frozenset[str]] = frozenset()  # the system's shortcuts that put another app in front


# What a reader that failed stands for: any app may be one. (Every name is asked about then.)
UNREAD = Apps(open=True, front_known=False)

Reader = Callable[[], Apps]
"""Reads ``Apps``. Runs off the event loop, before every step that sends input: it must be quick (tens of ms). One that
cannot be so for all apps at once has ``of(names, front)`` too: what one step needs, of the apps it names."""

_ENTER = frozenset({"enter", "return"})
NOT_SHOWN = Message("ask.hidden")
# Shortcuts that paste: the question says that it does not show the clipboard's text (which is not read for it).
_PASTES = frozenset({frozenset({"super", "v"}), frozenset({"ctrl", "v"}), frozenset({"ctrl", "shift", "v"}),
                     frozenset({"shift", "insert"})})
# The driver's line above a window it read: the app's name as a JSON text, then the driver's own id for the open app,
# which code may bind it by ("instance:…", "application:…"). A title is a JSON text too, so it cannot start a line.
_WINDOW = re.compile(r'''^Window (\d+)(?:: ("(?:[^"\\]|\\.)*"))?, App: ("(?:[^"\\]|\\.)*")(?: \(window scope\))?; '''
                     r'''computer\.app\((['"])((?:instance|application):[^'"\s]+)\4\)\.read\(window=\d+\)\.$''', re.M)
# Shortcuts that open no place for a command: they work on the text where it is, or name a new folder or a file. Any
# other may open something: a pane, a palette, an address bar.
_NAMES_A_FILE = frozenset({chord("ctrl+shift+n"), chord("f2")})
_OPENS_NOTHING = frozenset(chord(f"{one}+{key}") for one in ("cmd", "ctrl") for key in "acsvxz") | _NAMES_A_FILE
# Keys that only move, select or name something in a file manager, as a letter does. Any other may take files away (a
# delete key, undo after a copy, Space on a button with the focus, or a key that opens a menu) or start one (Enter).
_IN_FILES = _OPENS_NOTHING - {chord("ctrl+z"), chord("cmd+z")} | {chord(key) for key in (
    "escape", "esc", "tab", "shift+tab", "backspace", "f5", "ctrl+n", "ctrl+t",
    *(before + key for before in ("", "shift+", "ctrl+") for key in ("left", "right", "up", "down", "home", "end",
                                                                     "pageup", "pagedown", "page_up", "page_down")))}
# Puts the cursor into an address bar. It starts nothing itself: what is typed there is asked about, in a step of its own.
_TO_THE_ADDRESS = frozenset({chord("ctrl+l")})
# For the model, in place of a question: what is unclear here is how the call is written, which only it can change.
MAY_HAVE_MOVED = ("Not run: a click or a shortcut in this call may move the keyboard to a place that runs what is "
                  "typed as a command, so openSkydive cannot tell where the text would go. Send the click or shortcut "
                  "in a call of its own, then type in the next call.")
NAME_LEFT = ("Not run: something in this call may move the keyboard between a file's name and its Enter, so openSkydive cannot "
             "tell where the Enter would go. End the call once the name is typed, then send the Enter in the next call.")
NOT_NAMED = ("Not run: this call does not show which app gets its input, and that may be one that runs it as a "
             "command. Write the app in this call, as in computer.app(\"its name\").type_text(...), and a place as a "
             "point or an element of that app.")
NOT_OPEN = ("Not run: openSkydive finds no open app with this name, so it cannot tell what the app does with input. "
            "Open it in a call of its own, or take its name from computer.list_apps(), then send the input in the next call.")
SOME_APP = Message("ask.someApp")
_QUOTES = str.maketrans(dict.fromkeys('"“”„‟＂″', "'"))  # none in a name can look like the end of the name
# Roles of an element that a click only puts the focus or the cursor in; any other (a button, a menu item) may act.
_CLICK_IS_FOCUS = ("text area", "text field", "edit", "text entry", "text", "static text", "document", "scroll area",
                   "scroll pane", "group", "pane", "window", "terminal", "tab", "tab item", "radio button")

_FILES = ("list item", "tree item", "data item", "image")  # what a folder's window shows of its files


@dataclass
class Found:
    """What a step would run, for the question about it."""

    question: Message | None  # the question's words in place of the step's title; None: ``about`` the title
    where: str | Message  # a ``Message``: that the app runs commands is not known
    sites: list[Site] = field(default_factory=list)
    more: bool = False  # the step sends other input too, which ``question`` does not tell of
    unsure: bool = False  # of an app that ``question`` tells of, it is not known that it runs commands

    def about(self, step: str) -> Message:
        """The step's title with where it may run something that cannot be shown."""
        note = Message("ask.inMaybe" if isinstance(self.where, Message) else "ask.inApp", step=step, where=self.where)
        return note if step else note.worded(note.strip())


class CommandInput:
    """One run's view: which steps send input to an app that runs it as a command."""

    def __init__(self, read: Reader, scrub: Callable[[str], str], words_of: Callable[[int], list[str]]) -> None:
        self._read = read
        self._scrub = scrub
        self._words_of = words_of  # the labels an element number had
        self._not_asked = _IN_FILES | _TO_THE_ADDRESS
        self._apps = CodeApps()
        self.names = AppNames()  # of the driver's ids; the Authorizer's own, where it has one
        # An open app by the driver's name for it, which the system may not know it by: the titles of its windows, as
        # last read. The system lists the window under the same title, so it tells what the app is.
        self._titles: dict[str, frozenset[str]] = {}
        self._new: dict[str, bool] = {}  # those shown since the last look at the windows; whether for a step to that app
        self._process: dict[str, frozenset[str]] = {}  # the process that had such a title then (``Apps.windows``)
        self._unplaced: dict[str, frozenset[str]] = {}  # no window had it: every process with a window then
        self._windows: dict[tuple[str, int], str] = {}  # the title of an app's window, by the app's name and its number
        self._keys_app: str | None = None
        self._front_told = True
        self._pointed: frozenset = frozenset()  # the apps of the last click through ``computer``: keys may go there
        # The command the user just agreed to have typed, so the Enter that runs it is not asked about again.
        self._typed: tuple[_Place, object] | None = None

    def reading(self, code: str, name_of: Callable[[int], str | None]) -> Reading:
        return self._apps.read(as_typed(code), name_of)

    def left_before(self, names: Iterable[str]) -> None:
        """Names an earlier run left in the worker that may send input: to which app is not known here."""
        self._apps.left_before(names)

    def saw(self, text: str, asked: str | None = None) -> None:
        """Note the names of the apps whose ids this result shows. An id shown with two names stands for neither: a
        text on the screen that looks like the driver's line cannot give a terminal's id another app's name.
        ``asked``: the name of the one app that was read, which the driver may show under another."""
        titles: dict[str, set[str]] = {}
        for number, title, name, _, selector in _WINDOW.findall(text):
            title, name = _unquoted(title), _unquoted(name)
            self.names.saw(selector, name)
            for called in {name, asked} - {None, ""}:
                titles.setdefault(plain(called), set()).update(names([title or ""]))
                self._windows[plain(called), int(number)] = plain(title or "")
        self._show({name: frozenset(shown) for name, shown in titles.items()}, plain(asked) if asked else None)

    def _show(self, titles: dict[str, frozenset[str]], asked: str | None = None) -> None:
        self._titles |= titles
        self._new |= {name: name == asked or self._new.get(name, False) for name in titles}

    def _note(self, apps: Apps, keys_app: str | None) -> None:
        """What the check goes by: the app keys go to, and which process each app is whose windows were just shown."""
        self._keys_app, self._front_told = keys_app, apps.front_known
        for name, asked in [*self._new.items()] if apps.windows else ():
            process = frozenset().union(*(apps.windows.get(title, ()) for title in self._titles[name]))
            if not process and not asked:
                continue  # closed since, or its title changed: a look tells
            self._process[name] = process
            self._unplaced[name] = frozenset() if process else frozenset().union(*apps.windows.values())
            del self._new[name]

    def _lost(self, app: App, apps: Apps) -> bool:
        """Whether nothing tells what this app is: no list has the name, and no window was shown of it, or none that is
        still open."""
        name = plain(app.selector)
        titles = self._titles.get(name)
        if _kind(app, apps) is not Kind.UNLISTED or apps == UNREAD or self.names.unsure(app.selector):
            return False
        if titles is None or not apps.windows:
            return titles is None
        if process := self._process.get(name) or self._unplaced.get(name):
            return not process <= frozenset().union(*apps.windows.values())
        return bool(titles) and not titles & apps.windows.keys()

    @property
    def reads_one(self) -> bool:
        """Whether the reader can tell of the apps one step names, without waiting for all others."""
        return hasattr(self._read, "of")

    def apps(self, reading: Reading | None = None, keys_app: str | None = None) -> Apps:
        """The computer's apps now: all, or with ``reading`` those this step names. ``UNREAD`` when they cannot be read,
        twice in a row. Blocks."""
        for last in (False, True):
            try:
                return self._read() if reading is None else self._read.of(*self._needs(reading, keys_app))
            except Exception:  # noqa: BLE001 - whatever failed, the answer is to ask
                log.warning("Could not read which apps run commands", exc_info=last)
        return UNREAD

    def is_command_line(self, *called: str) -> bool:
        """Treat unknown foreground apps as possible terminals."""
        known = names(called)
        apps = self._in_front(known)
        return apps == UNREAD or apps.front is Kind.COMMANDS or bool(known & apps.commands)

    def takes_no_shortcut(self, program: str) -> bool:
        """Whether the program in front is a command line or another computer's screen, or cannot be told."""
        known = names([program])
        apps = self._in_front(known)
        told = apps.others | apps.hosts | apps.launchers | apps.files
        return apps == UNREAD or apps.front is Kind.COMMANDS or not known.isdisjoint(apps.commands | apps.other_screens) or known.isdisjoint(told)

    def _in_front(self, known: frozenset[str]) -> Apps:
        read_these = getattr(self._read, "of", None)
        try:
            return read_these(known, True) if read_these is not None else self._read()
        except Exception as error:  # noqa: BLE001 - whatever failed, the app is not known
            log.warning("Could not read which apps run commands (%s)", type(error).__name__)
            return UNREAD

    def _needs(self, reading: Reading, keys_app: str | None) -> tuple[frozenset[str], bool]:
        """The names of the apps this step's input may go to, and whether keys may go to the one in front."""
        self._keys_app, self._front_told = keys_app, False
        targets = frozenset().union(*(self._targets(site, reading) for site in reading.sites if site.method not in HARMLESS))
        named = {name for app in targets if isinstance(app, App) for name in _called(app)}
        shown = (known.get(name, ()) for known in (self._titles, self._process) for name in named)
        return frozenset(named.union(*shown)), FRONT in targets

    def told(self, reading: Reading, apps: Apps, keys_app: str | None) -> bool:
        """Whether these tell of every app this step's input may go to."""
        self._note(apps, keys_app)
        targets = {app for site in reading.sites if site.method not in HARMLESS for app in self._targets(site, reading)}
        return apps.whole or all(app == FRONT and apps.front_known or isinstance(app, App)
                                 and self._kind(app, apps) is not Kind.UNLISTED for app in targets)

    def not_found(self, reading: Reading, apps: Apps, keys_app: str | None) -> str | None:
        """An app this step names that no list has and no open window was shown of: closed, or open under another name."""
        self._note(apps, keys_app)
        return next((app.selector for site in reading.sites if site.method not in HARMLESS
                     for app in self._reached(site, reading)
                     if isinstance(app, App) and self._lost(self._named(app), apps)), None)

    def was_open(self, app: str, before: Apps) -> bool:
        """Whether this app, whose windows were just shown, had one of them open already when ``before`` was read."""
        return bool(self._titles.get(plain(app), frozenset()) & before.windows.keys())

    def holds_no_console(self, app: str) -> bool:
        """Whether its program says that no command line can come up in this app, however long it takes to start one."""
        tells = getattr(self._read, "holds_no_console", None)
        try:
            return tells is not None and tells(names([app], self._titles.get(plain(app), ())))
        except Exception:  # noqa: BLE001 - then it is not known
            log.warning("Could not read what an app just opened is", exc_info=True)
            return False

    @staticmethod
    def types(reading: Reading) -> bool:
        return any(site.method in TYPES for site in reading.sites)

    def unmatched(self, reading: Reading, apps: Apps, keys_app: str | None) -> bool:
        """Whether an app this step names is one of those that run commands only as far as its name and the titles its
        windows had when they were last shown do not tell."""
        self._note(apps, keys_app)
        return apps.open and apps != UNREAD and any(
            isinstance(app, App) and _kind(app, apps) is Kind.UNLISTED and self._kind(app, apps) is Kind.COMMANDS
            and not self._process.get(plain(app.selector))
            for site in reading.sites if site.method not in HARMLESS for app in self._targets(site, reading))

    def listed(self, apps: Iterable[tuple[str, Iterable[str]]]) -> None:
        """The titles of the windows that a new list of the apps shows, by the app's name."""
        self._show({plain(name): names(titles) for name, titles in apps if titles})

    @staticmethod
    def texts(reading: Reading) -> frozenset[str]:
        """The lines of text this step types, whichever app they go to."""
        return frozenset(line.strip() for site in reading.sites if site.method in TYPES and site.method != "press_key"
                         for line in (site.text or "").splitlines() if line.strip())

    def shown_in(self, reading: Reading, listed: Mapping[str, Iterable[str]]) -> frozenset[str]:
        """The apps this step sends input to, by their names, titles and processes, as far as they were shown, or ``listed``."""
        called = {self._named(app).selector for site in reading.sites if site.method not in HARMLESS
                  for app in site.apps if isinstance(app, App)}
        shown = {**{plain(name): names(titles) for name, titles in listed.items()}, **self._titles}
        return frozenset().union(*({plain(name), *shown[plain(name)], *self._process.get(plain(name), ())} for name in called if plain(name) in shown))

    @staticmethod
    def sends(reading: Reading) -> bool:
        return any(site.method not in HARMLESS for site in reading.sites)

    def found(self, reading: Reading, apps: Apps, moment: object, keys_app: str | None = None) -> Found | str | None:
        """What this step would run as a command, or None. A text says why the way the call is written does not tell:
        the step is not run then. ``moment`` changes when the run is held or steered.
        ``keys_app``: the app the Authorizer will put in front before keys sent through ``computer``."""
        self._note(apps, keys_app)
        opens = [site for site in reading.sites if _opens_a_command_line(site, apps)]
        sites = [site for site in reading.sites if self._runs(site, reading, apps)
                 or opens and site.method in TYPES and site not in opens]
        # Before any question: what it says would leave out where the unclear input goes.
        why = next((why for site in reading.sites if not opens and (why := self._unclear(site, reading, apps))), None)
        if why or not sites:
            return why
        if self._typed is not None and self._typed[1] == moment and self._only_enter(reading, sites, self._typed[0]):
            return None
        found = self._question(sites, reading, apps)
        found.more = any(site not in sites and site.method not in HARMLESS and not (
            site.method == "click" and self._only_focus(site)) for site in reading.sites)
        return found

    def allowed(self, reading: Reading, found: Found | None, moment: object) -> None:
        """The step runs now, asked about if ``found``."""
        self._apps.allowed(reading)
        if self.sends(reading):
            typed = self._only_typed(reading, found.sites) if found is not None else None
            self._typed = (typed, moment) if typed else None
        if reading.refocuses:  # the Enter would go somewhere else now
            self._typed = None
        pointed = [site.apps for site in reading.sites if site.shared and site.method not in TYPES]
        if pointed:
            self._pointed = frozenset().union(*pointed)

    def ran(self, code: str, whole: bool) -> None:
        self._apps.ran(as_typed(code), whole)
        if not whole:  # only a part of the text may be there: "rm -rf /tmp/x" cut short is another command
            self._typed = None

    # --- the system's own windows about files (replace_question.py)

    def file_windows(self) -> "FileWindows | None":
        """Those open now; None where this computer's reader does not know them, or could not read them. Blocks."""
        read = getattr(self._read, "file_windows", None)
        try:
            return read() if read is not None else None
        except Exception:  # noqa: BLE001 - whatever failed, the app's buttons are still known by their names (app_question.py)
            log.warning("Could not read whether a window asks to replace a file", exc_info=True)
            return None

    # --- the menus that Windows draws (classic_menu.py)

    @property
    def knows_menus(self) -> bool:
        return hasattr(self._read, "open_menus")

    def open_menus(self) -> "OpenMenus | None":
        """Those open now; None where they could not be read. Blocks."""
        try:
            return self._read.open_menus()
        except Exception:  # noqa: BLE001 - whatever failed, it is not known
            log.warning("Could not read whether a menu is open", exc_info=True)
            return None

    def menus_shown(self) -> frozenset[tuple[int, int]] | None:
        """``OpenMenus.shown`` of those open now, and no more, as the last thing before a step is sent; None as above. It waits for no app."""
        try:
            return self._read.menus_shown()
        except Exception:  # noqa: BLE001 - as above
            log.warning("Could not read whether a menu opened", exc_info=True)
            return None

    def targets(self, site: Site, reading: Reading) -> frozenset:
        return self._targets(site, reading)

    def shown_as(self, app: App) -> frozenset[str]:
        """The app's name in the code, the titles its windows were shown with, and its process then."""
        name = plain(app.selector)
        return frozenset(_called(app)) | self._titles.get(name, frozenset()) | self._process.get(name, frozenset())

    def window_title(self, app: App, number: int) -> str | None:
        return self._windows.get((plain(app.selector), number))

    # --- which input

    def _targets(self, site: Site, reading: Reading) -> frozenset:
        """The apps a site may reach, an app bound by the driver's id under its name."""
        return frozenset(self._named(app) if isinstance(app, App) else app for app in self._reached(site, reading))

    def _named(self, app: App) -> App:
        return App(self.names.of(app.selector) or app.selector)

    def _reached(self, site: Site, reading: Reading) -> frozenset:
        """Keys through ``computer`` may reach any app the code has in hand (reading one or giving it the focus may
        bring it forward) or the last click aimed at."""
        if FRONT not in site.apps:
            return site.apps
        apps = frozenset().union(site.apps, self._pointed, reading.named, *(other.apps for other in reading.sites))
        if self._keys_app is None:
            return apps
        # openSkydive's own bar is in front after an answer, which tells nothing; the app it gives way to is known.
        return (apps if self._front_told else apps - {FRONT}) | {App(self._keys_app)}

    def _runs(self, site: Site, reading: Reading, apps: Apps) -> bool:
        if site.method in HARMLESS:
            return False
        kinds = {self._kind(app, apps) for app in self._targets(site, reading)}
        if Kind.COMMANDS in kinds:
            return site.method != "click" or not self._only_focus(site)
        line = site.method in TYPES and Kind.LAUNCHER in kinds
        if line and site.method == "press_key" and site.text is not None and chord(site.text) in _NAMES_A_FILE | _TO_THE_ADDRESS:
            line = False  # no line starts from it
        return line or self._acts_on_files(site, reading, apps)

    def _acts_on_files(self, site: Site, reading: Reading, apps: Apps) -> bool:
        """Input that may take files away in a file manager or start one, or that the code does not show."""
        if site.method not in TYPES:
            return False
        if site.text is not None:
            key, enters = site.method == "press_key", _enters(site)
            if enters and self._ends_a_name(site, reading, apps):
                return False
            if not enters and (not key or len(site.text.strip()) == 1 or chord(site.text) in self._not_asked):
                return False
        return self._to_files(self._targets(site, reading), apps, any)

    def _to_files(self, targets: frozenset, apps: Apps, of: Callable[[Iterable[bool]], bool]) -> bool:
        """Whether any, or all, of these is the file manager."""
        return of(plain(apps.front_name) in apps.files if app == FRONT else isinstance(app, App)
                  and any(name in apps.files for name in self._known_as(app, apps)) for app in targets)

    def _ends_a_name(self, site: Site, reading: Reading, apps: Apps) -> bool:
        """Whether this Enter only ends a file's name that is open for typing."""
        return self._name_since(site, reading, apps) is not None

    def _name_since(self, site: Site, reading: Reading, apps: Apps) -> tuple[int, int] | None:
        """Where the code opens the file's name that this Enter ends, or its start where one is open already. Nothing but
        the name is typed in between, and only there."""
        def types_it(other: Site) -> bool:
            return (other.method in ("type_text", "paste") and other.text is not None and not re.search(r"[\r\n]", other.text)
                    and _one_place(other, site) and other.window in (None, site.window))

        lines = (site.text or "").splitlines() if site.method != "press_key" else []
        if not reading.ordered or len(lines) > 1:  # the second line's Enter opens something
            return None
        for other in sorted(_before(site, reading), key=lambda other: other.place, reverse=True):
            if _opens_a_name(other):
                return other.place if _opens_it_for(other, site) else None
            if other.method not in HARMLESS and not types_it(other):
                return None
        title = next((title for app in self._targets(site, reading) if isinstance(app, App)
                      if (title := self._windows.get((plain(app.selector), site.window)))), None)
        return (0, 0) if (apps.all_naming if title is None else title in apps.naming) else None

    def _unclear(self, site: Site, reading: Reading, apps: Apps) -> str | None:
        """Why this call does not tell whether an app would run this input."""
        if site.method in HARMLESS or site.method == "click" and self._only_focus(site):
            return None
        targets = self._targets(site, reading)
        if UNNAMED in targets or apps.open and (UNKNOWN in targets or FRONT in targets and not apps.front_known):
            return NOT_NAMED
        if any(self._kind(app, apps) is Kind.UNLISTED for app in targets):
            return NOT_OPEN
        if site.method not in TYPES:
            return None
        since = self._name_since(site, reading, apps) if _enters(site) and self._to_files(targets, apps, any) else None
        if since is not None and any(since <= after < site.place and apps != site.apps for after, apps in reading.refocus):
            return NAME_LEFT  # the Enter would not go to the name; in a step of its own it is seen where it goes
        before = _before(site, reading)
        if reading.ordered and self._to_files(targets, apps, all):
            # The key that opens a file's name puts the keyboard there, wherever a click before it was.
            named = max((other.place for other in before if _opens_it_for(other, site)), default=None)
            before = [other for other in before if named is None or other.place > named]
        if _runs_nothing(site):
            # Text with no line's end runs nothing in a command line that a click opens. One that is open is known, unless
            # the click is at a place of the screen that may be any app's. In a file manager it may choose from a menu, so
            # there only a plain click goes before it.
            files = self._to_files(targets, apps, any)
            before = [other for other in before if other.method not in POINTS or files and not self._opens_no_menu(other)
                      or not all(isinstance(app, App) for app in other.apps)]
        moved = (FRONT in site.apps and any(self._switches(other, apps) for other in before)
                 or any(self._kind(app, apps) is Kind.HOST for app in targets) and any(map(self._may_open, before)))
        return MAY_HAVE_MOVED if moved else None

    def _switches(self, site: Site, apps: Apps) -> bool:
        """Another app may be in front after it: a shortcut for that, a key the code does not show, or a click on a
        place of the screen or on something that may open an app (an icon of the Dock, a file)."""
        if site.method == "press_key":
            return site.text is None or chord(site.text) in apps.switch_keys
        return site.method in POINTS and not (site.method == "click" and self._only_focus(site))

    def _may_open(self, site: Site) -> bool:
        """Something new may have the keys after it, a terminal pane for one."""
        if site.method == "press_key":
            keys = chord(site.text) if site.text is not None else frozenset({"?", "ctrl"})
            shortcut = len(keys - {"shift"}) > 1 or any(re.fullmatch(r"f\d+", key) for key in keys)
            return shortcut and keys not in _OPENS_NOTHING
        return site.method in POINTS and not (site.method == "click" and self._only_focus(site))

    def _kind(self, app: object, apps: Apps) -> Kind | None:
        """An open app under a name the system does not list (Chrome for Testing on Linux) is told by the title of its
        window. Where the system lists that under no title either, it is none that runs commands while no such app is
        open; beside one it may be that app. A name in no list that no window was shown of is of an app not open:
        ``_unclear``."""
        kind = _kind(app, apps)
        if kind is not Kind.UNLISTED:
            return kind
        if apps == UNREAD or self.names.unsure(app.selector):  # the id was given two names
            return Kind.COMMANDS
        if self._lost(app, apps):
            return kind
        kinds = {_kind(App(title), apps) for title in self._known_as(app, apps)}
        if kinds and Kind.UNLISTED not in kinds:
            return next((one for one in (Kind.COMMANDS, Kind.LAUNCHER, Kind.HOST) if one in kinds), None)
        if not apps.whole:
            return kind
        return Kind.COMMANDS if apps.open else None

    def _known_as(self, app: App, apps: Apps) -> frozenset[str]:
        """The names by which the reader may know an app: those the code gives it, or, where it knows none of them, its
        process and the titles of its windows, which the driver and the system show alike."""
        called, name = frozenset(_called(app)), plain(app.selector)
        if _kind(app, apps) is not Kind.UNLISTED:
            return called
        titles = self._titles.get(name, called)
        process = self._process.get(name)
        return process | (titles & apps.windows.keys()) if process else titles

    def _opens_no_menu(self, site: Site) -> bool:
        """A plain click at a place, or on something that is no button."""
        if site.method != "click" or not site.plain:
            return False
        words = self._words_of(site.element) if site.element is not None else []
        return all(role_of(label, _CLICK_IS_FOCUS + _FILES) for label in words) if words else not site.elements

    def _only_focus(self, site: Site) -> bool:
        """A plain click on an element whose every label seen says it only takes the focus."""
        if not site.plain:
            return False
        words = self._words_of(site.element) if site.element is not None else []
        return bool(words) and all(role_of(label, _CLICK_IS_FOCUS) for label in words)

    @staticmethod
    def _one_app(sites: list[Site]) -> frozenset | None:
        """The one app all these go to, if the code names it."""
        targets = {site.apps for site in sites}
        only = next(iter(targets)) if len(targets) == 1 else frozenset()
        return only if len(only) == 1 and isinstance(next(iter(only)), App) else None

    def _only_typed(self, reading: Reading, sites: list[Site]) -> "_Place | None":
        """The place, when all a step does is type text it shows, with no line break, into it."""
        quiet = all(site.method in ("type_text", "paste") and site.text is not None
                    and "\n" not in site.text and "\r" not in site.text for site in sites)
        app = self._one_app(sites) if quiet and _straight(reading) else None
        places = {_Place(app, site.elements, site.window) for site in sites} if app is not None else set()
        place = next(iter(places)) if len(places) == 1 else None
        return place if place and len(place.elements) <= 1 and place.window != UNKNOWN else None

    def _only_enter(self, reading: Reading, sites: list[Site], typed: "_Place") -> bool:
        """Only Enter, where the text is: in the same window, and in its element or in no other."""
        enter = (len(sites) == 1 and sites[0].method == "press_key" and sites[0].text is not None
                 and sites[0].text.strip().casefold() in _ENTER)
        return (enter and _straight(reading) and not reading.refocuses and self._one_app(sites) == typed.app
                and sites[0].window == typed.window and sites[0].elements in (frozenset(), typed.elements))

    # --- the question

    def _question(self, sites: list[Site], reading: Reading, apps: Apps) -> Found:
        where = self._where(sites, reading, apps)
        typed = [site for site in sites if site.method in TYPES]
        unsure = any(isinstance(self._where([site], reading, apps), Message) for site in typed)
        if not typed:
            return Found(None, where, sites)
        straight = _straight(reading)
        if len(typed) == 1 and typed[0].method == "press_key" and typed[0].text is not None:
            press = "ask.pressPaste" if chord(typed[0].text) in _PASTES else "ask.press"
            question = Message(press, key=self._fit(typed[0].text), where=where)
        else:
            question = self._runs_what(typed, reading, apps, straight)
        # A click may paste or press Run, a drop leaves its text or path there: neither can be shown.
        if len(typed) != len(sites):
            question = Message("ask.andClick", step=question)
        if not straight:
            question = Message("ask.codeDecides" if len(typed) == 1 else "ask.codeDecidesWhich", step=question)
        if any(site.method == "paste" and len((site.text or "").splitlines()) > 1 for site in typed):
            question = Message("ask.lineByLine", step=question)
        return Found(question, where, sites, unsure=unsure)

    def _runs_what(self, typed: list[Site], reading: Reading, apps: Apps, straight: bool) -> Message:
        groups: list[tuple[str, list[str | None]]] = []  # what goes to one app in a row, app by app
        for site in typed:
            place = self._where([site], reading, apps)
            if not groups or groups[-1][0] != place:
                groups.append((place, []))
            groups[-1][1].append(_shown(site))
        (place, parts), *later = groups
        question = Message("ask.run", where=place, what=self._command(parts, straight))
        for place, parts in later:
            question = Message("ask.runThen", before=question, where=place, what=self._command(parts, straight))
        return question

    def _command(self, parts: list[str | None], straight: bool) -> str:
        """The texts typed in a row. As one command only where they are sure to be typed so, with nothing between."""
        shown: list[str | None] = []
        for part in parts:
            if straight and part and shown and shown[-1]:
                shown[-1] += part
            elif part or part is None and (shown[-1:] != [None] if straight else None not in shown):
                shown.append(part)
        if not straight and None in shown:  # in no order anyway
            shown = [part for part in shown if part] + [None]
        words = [NOT_SHOWN if part is None else f'"{self._fit(part)}"' for part in shown or [None]]
        return reduce(lambda before, what: Message("ask.then" if straight else "ask.also", before=before, what=what), words)

    def _where(self, sites: list[Site], reading: Reading, apps: Apps) -> str | Message:
        """The app that runs commands; a ``Message`` where that is not known of it."""
        named = [app for site in sites for app in self._targets(site, reading)]
        for app in sorted((a for a in named if isinstance(a, App)), key=lambda a: a.selector):
            if self._kind(app, apps) is not None and plain(app.selector) in apps.commands | apps.launchers | apps.hosts:
                return self._fit(app.selector)
        if FRONT in named and apps.front is not None and apps.front_name:
            return self._fit(apps.front_name)
        return self._maybe(named)

    def _maybe(self, named: list[object]) -> Message:
        """The one app it can be, by the name in the call or the driver's for its id. Not its window: a page picks that title."""
        app = named[0] if len(set(named)) == 1 else None
        if not isinstance(app, App) or self.names.unsure(app.selector):
            return SOME_APP
        return Message("ask.maybeApp", app=f'"{self._fit(app.selector).translate(_QUOTES)}"')

    def _fit(self, text: str) -> str:
        """The text with keys taken out, nothing invisible in it. Never cut: the person agrees to all of it."""
        return "".join(c if c == " " or c.isprintable() else "⏎" if c in "\r\n" else f"\\u{ord(c):04x}"
                       for c in self._scrub(text.replace("\r\n", "\n")))


def _kind(app: object, apps: Apps) -> Kind | None:
    """What an app does with input, if that can be told; ``CommandInput._unclear`` sees to the rest."""
    if app == FRONT:
        return apps.front if apps.front_known else Kind.COMMANDS if apps == UNREAD else None
    if app in (UNNAMED, UNKNOWN):
        return Kind.COMMANDS if apps == UNREAD else None
    for one in _called(app):
        if one in apps.commands:
            return Kind.COMMANDS
        if one in apps.launchers:
            return Kind.LAUNCHER
        if one in apps.hosts:
            return Kind.HOST
    return None if plain(app.selector) in apps.others else Kind.UNLISTED


def _called(app: App) -> tuple[str, str]:
    """An app's name; a path also counts by its file's."""
    name = plain(app.selector)
    return name, name.replace("\\", "/").rsplit("/", 1)[-1]


def _unquoted(text: str) -> str | None:
    try:
        return json.loads(text) if text else None
    except ValueError:
        return None


@dataclass(frozen=True)
class _Place:
    """Where typed text waits for its Enter."""

    app: frozenset
    elements: frozenset
    window: object


def _before(site: Site, reading: Reading) -> list[Site]:
    """The input that may come before this one: by its place in the code, or any where that is not the order."""
    if reading.ordered:
        return [other for other in reading.sites if other.place < site.place]
    return [other for other in reading.sites if other is not site]


def _enters(site: Site) -> bool:
    """Whether an Enter is all this key does, or is in this text."""
    if site.text is None:
        return False
    return chord(site.text) <= _ENTER if site.method == "press_key" else "\n" in site.text or "\r" in site.text


def _opens_a_name(site: Site) -> bool:
    return site.method == "press_key" and site.text is not None and chord(site.text) in _NAMES_A_FILE


def _opens_it_for(other: Site, site: Site) -> bool:
    """Whether the key ``other`` has surely opened a file's name in the window that ``site`` types into."""
    return (_opens_a_name(other) and _one_place(other, site) and other.window == site.window != UNKNOWN
            and site.surely_after(other))


def _one_place(other: Site, site: Site) -> bool:
    """Whether both go to one app, and the code tells which."""
    return other.apps == site.apps and len(site.apps) == 1


def _runs_nothing(site: Site) -> bool:
    """Text with no line's end, or a key that only moves or edits: in a command line it would wait there for its Enter."""
    if site.text is None:
        return False
    return chord(site.text) in _IN_FILES if site.method == "press_key" else "\n" not in site.text and "\r" not in site.text


def _opens_a_command_line(site: Site, apps: Apps) -> bool:
    return site.method == "press_key" and site.text is not None and chord(site.text) in apps.run_keys


def _shown(site: Site) -> str | None:
    """A typed text, or a key as a question shows it."""
    if site.text is None or site.method != "press_key":
        return site.text
    if chord(site.text) in _PASTES:
        return None
    return "\n" if site.text.strip().casefold() in _ENTER else f"[{site.text}]"


def role_of(label: str, roles: tuple[str, ...]) -> bool:
    text = label.casefold()
    return any(text == role or (text.startswith(role) and not text[len(role)].isalnum()) for role in roles)


def _straight(reading: Reading) -> bool:
    """Whether all the input of a step that ran to its end was sent, once and in order, and nothing in it hides that
    something failed: the window with the text may have closed. What the code does with what it read does not count."""
    return reading.whole and not _hides_a_failure(ast.parse(reading.code))


def _hides_a_failure(node: ast.AST) -> bool:
    if isinstance(node, (ast.Try, ast.TryStar)):
        return not _only_reads(node)
    return isinstance(node, (ast.With, ast.AsyncWith)) or any(map(_hides_a_failure, ast.iter_child_nodes(node)))


CLOSED_SAID = " so the whole app is read."


def _only_reads(line: ast.stmt) -> bool:
    if not isinstance(line, ast.Try):
        return False
    inside = list(ast.walk(line))
    more = (ast.NamedExpr, ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
    return (all(isinstance(node, (ast.Try, ast.Expr, ast.If, ast.Raise)) for node in inside if isinstance(node, ast.stmt))
            and any(isinstance(node, ast.Constant) and str(node.value).endswith(CLOSED_SAID) for node in inside)
            and any(isinstance(node, ast.Raise) for node in inside) and not any(isinstance(node, more) for node in inside)
            and all((isinstance(call.func, ast.Attribute) and call.func.attr == "read")
                    or (isinstance(call.func, ast.Name) and call.func.id in ("print", "str"))
                    for call in inside if isinstance(call, ast.Call)))


def names(*several: Iterable[str]) -> frozenset[str]:
    """Names as ``Apps`` holds them."""
    return frozenset(name for group in several for name in map(plain, group) if name)


def by_title(windows: Iterable[tuple[str, str]]) -> dict[str, frozenset[str]]:
    """``Apps.windows`` from the title of each open window and its process."""
    found: dict[str, frozenset[str]] = {}
    for title, process in windows:
        found |= {name: found.get(name, frozenset()) | names([process]) for name in names([title])}
    return found


def command_apps_reader(platform: str | None = None) -> Reader:
    """This computer's reader."""
    system = platform or sys.platform
    if system == "darwin":
        from .runs_commands_mac import MacApps

        return MacApps()
    if system == "win32":
        from .runs_commands_windows import WindowsApps

        return WindowsApps()
    if system.startswith("linux"):
        from .runs_commands_linux import LinuxApps

        return LinuxApps()
    return lambda: UNREAD


class ReadAhead:
    """A reader whose first read, the slow one, begins now. The first call waits for it and then reads what is so by then."""

    def __init__(self, read: Reader) -> None:
        self._read = read
        self._early: threading.Thread | None = threading.Thread(target=self._begin, name="apps-ahead", daemon=True)
        self._early.start()

    def _begin(self) -> None:
        try:
            self._read()
        except Exception:  # noqa: BLE001 - whatever failed, the first call reads again
            log.warning("Could not read ahead which apps run commands", exc_info=True)

    def __call__(self) -> Apps:
        early, self._early = self._early, None  # waited for once: a read that hangs stops no later task
        if early is not None:
            early.join()
        return self._read()

    def __getattr__(self, name: str) -> Callable:
        """``of`` and ``holds_no_console``, where this computer's reader has them: they wait for no other app."""
        return getattr(self._read, name)
