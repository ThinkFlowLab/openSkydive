"""Windows' own windows that ask whether to replace a file that exists (replace_question.py), by how they are built.

Measured on Windows 10 (19045), 12-31, with each window open on a desktop of its own:

- **Saving a file.** The question is a dialog owned by the system's dialog that saves. That one has the field for the file's
  name under the number 1001; in the dialog that opens a file, whose "create it?" is built the same, it is 1148. The older
  look has 1148 in both, so there a question of either counts. A box with one button only tells something. "Save your
  changes?" is owned by the app's window, not by such a dialog.
- **Copying or moving files.** Explorer shows it in the window of the copy, which also shows how far it is and that a file is
  in use. Only UI Automation tells these apart, by the ids of their parts. An app that has the system copy files for it shows
  the same window.

The ids are the same in every language. What the buttons are called is read only to know them again in the driver's tree, and
the file's name and its folder only to hold them against the user's words.
"""

import ctypes
import logging
import ntpath
import re
import threading
from collections.abc import Callable, Iterable
from ctypes import byref, c_int, c_void_p, c_wchar_p
from typing import Protocol

from .page_focus import _AUTOMATION, _AUTOMATION_FACE, _call, _given_back, _guid
from .replace_question import FileQuestion, FileWindows
from .runs_commands import names

log = logging.getLogger(__name__)

DIALOG, COPYING = "#32770", "OperationStatusWindow"
_NAME_TO_SAVE, _NAME_IN_EITHER = 1001, 1148
_BUTTON = 50000  # UI Automation's number for a button
_LEAVES = frozenset({"CommandButton_2", "CommandButton_7", "2", "7"})  # Cancel and No
_REPLACES, _CHOOSES, _GOES_ON = "IdTileKeepSource", "eltTileSourceCheckbox", "Continue"
_ASKED_OF_SAVED, _ASKED_OF_COPIED, _COPIED_TO = "ContentText", "eltConflictInterruptDescription", "eltSecondLocation"
_IN_QUOTES = re.compile("[\"\u201c\u201e\u00ab\u300c]([^\"\u201c\u201d\u201e\u00ab\u00bb\u300c\u300d]+)[\"\u201c\u201d\u00bb\u300d]")
_PATH = re.compile(r"(?<!\w)[A-Za-z]:(?:\\.*|$)|\\\\[^\\].*")  # "Address: Documents" has none
PARTS_WITHIN_S = 1.0

Part = tuple[str, int, str]  # an element's id, its kind and its name

# Places in the interfaces' tables: of the automation, an element, and a list of elements.
_FROM_WINDOW, _EVERYTHING = 6, 21
_FIND_ALL, _KIND, _NAME, _ID = 6, 21, 23, 29
_LENGTH, _GET = 3, 4
_BELOW = 4  # TreeScope_Descendants


class Dialogs:
    """The calls to Windows about one window. No message is sent to it but by UI Automation, and to ask what its field for a name has."""

    def __init__(self) -> None:
        from ctypes import wintypes as w

        loader = getattr(ctypes, "WinDLL", None)
        if loader is None:  # a test elsewhere, with a system of its own
            return
        user = loader("user32", use_last_error=True)
        self._Each = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        for call, result, *arguments in (
            ("EnumChildWindows", w.BOOL, w.HWND, self._Each, w.LPARAM), ("GetWindow", w.HWND, w.HWND, w.UINT),
            ("GetDlgCtrlID", ctypes.c_int, w.HWND), ("IsWindowVisible", w.BOOL, w.HWND), ("IsWindowEnabled", w.BOOL, w.HWND),
            ("GetWindowLongW", w.LONG, w.HWND, ctypes.c_int),
            ("GetWindowTextW", ctypes.c_int, w.HWND, w.LPWSTR, ctypes.c_int),
            ("SendMessageTimeoutW", ctypes.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPWSTR, w.UINT, w.UINT, c_void_p),
            ("GetClassNameW", ctypes.c_int, w.HWND, w.LPWSTR, ctypes.c_int)):
            function = getattr(user, call)
            function.restype, function.argtypes = result, arguments
        self._user = user

    def owner(self, handle: int) -> int | None:
        return self._user.GetWindow(handle, 4)  # GW_OWNER

    def kind(self, handle: int) -> str:
        kind = ctypes.create_unicode_buffer(257)
        self._user.GetClassNameW(handle, kind, len(kind))
        return kind.value

    def takes_input(self, handle: int) -> bool:
        """Not one that is shut, nor one that is never active: Windows' own marks for typing are such windows of the app."""
        return bool(self._user.IsWindowEnabled(handle)) and not self._user.GetWindowLongW(handle, -20) & 0x08000000  # WS_EX_NOACTIVATE

    def inside(self, handle: int) -> list[tuple[str, int]]:
        """The class and the number of each visible control in it."""
        return [(self.kind(part), self._user.GetDlgCtrlID(part)) for part in self._controls(handle)]

    def saves_as(self, handle: int) -> tuple[str, str]:
        """What a dialog that saves has as the file's name, and what its bar says of the folder; "" for what is not told."""
        name = place = ""
        for part in self._controls(handle):
            kind, number, text = self.kind(part), self._user.GetDlgCtrlID(part), ctypes.create_unicode_buffer(1025)
            if kind == "Edit" and number in (_NAME_TO_SAVE, _NAME_IN_EITHER):
                self._user.SendMessageTimeoutW(part, 0x000D, len(text), text, 0x2, 200, None)  # WM_GETTEXT, unless it hangs
                name = text.value
            elif kind == "ToolbarWindow32" and number == _NAME_TO_SAVE:
                self._user.GetWindowTextW(part, text, len(text))
                place = text.value
        return name, place

    def _controls(self, handle: int) -> list[int]:
        parts: list[int] = []

        def each(part, _):
            parts.append(part)
            return True

        self._user.EnumChildWindows(handle, self._Each(each), 0)
        return [part for part in parts if self._user.IsWindowVisible(part)]

    def parts(self, handle: int) -> list[Part] | None:
        """Its elements for UI Automation; None when they cannot be read in time."""
        found: list[list[Part]] = []

        def read() -> None:
            try:
                found.append(_parts(handle))
            except Exception as error:  # noqa: BLE001 - whatever failed, they are not known
                log.warning("Could not read the parts of a system window (%s)", type(error).__name__)

        reading = threading.Thread(target=read, name="file-question", daemon=True)
        reading.start()
        reading.join(PARTS_WITHIN_S)
        return found[0] if found else None


class Shown(Protocol):
    """A visible top-level window (``runs_commands_windows.Window``)."""

    handle: int
    pid: int
    kind: str
    title: str


def file_windows(windows: Iterable[Shown], front: int | None, dialogs: Dialogs, named: Callable[[int], frozenset[str]]) -> FileWindows:
    """What of these are about files. ``front``: the process in front, None when that is not known. ``named``: a process's names."""
    ours = [window for window in windows if window.kind in (DIALOG, COPYING)]
    owners = {window.handle: dialogs.owner(window.handle) for window in ours}
    saving = {window.pid for window in ours if window.kind == DIALOG and saves(dialogs, window.handle)}
    questions, asking = [], set()
    for window in ours:
        asks, buttons, parts = replaces(dialogs, window.handle, window.kind)
        if asks:
            asking.add(window.pid)
            titles = names([window.title], (other.title for other in ours if owners[other.handle] == window.handle))
            alone = not any(dialogs.takes_input(other.handle) for other in windows if other.pid == window.pid and other != window)
            questions.append(FileQuestion(named(window.pid), titles, buttons, window.kind == DIALOG, alone,
                                          *_file(dialogs, owners[window.handle], window.kind, parts)))
    if not questions and not saving:
        return FileWindows()
    others = {window.pid for window in windows} - asking if questions else set()
    return FileWindows(tuple(questions), frozenset().union(*map(named, saving)), named(front) if front is not None else frozenset(),
                       frozenset().union(*map(named, others)))


def saves(dialogs: Dialogs, handle: int) -> bool:
    """Whether this dialog is the system's that saves a file (in the older look: that saves or opens one)."""
    inside = dialogs.inside(handle)
    kinds = {kind for kind, _ in inside}
    new = "DUIViewWndClassName" in kinds
    return (new or "SHELLDLL_DefView" in kinds) and ("Edit", _NAME_TO_SAVE if new else _NAME_IN_EITHER) in inside


def _file(dialogs: Dialogs, owner: int | None, kind: str, parts: list[Part]) -> tuple[str, str]:
    """The one file that would be replaced and its folder, by its path or by its name alone; "" for what is not sure."""
    def told(part: str) -> str:
        said = [name for each, _, name in parts if each == part]
        return said[0] if len(said) == 1 else ""

    if kind == COPYING:  # which files the window with a choice for each would replace, its boxes tell
        name = _IN_QUOTES.findall(told(_ASKED_OF_COPIED))
        return (name[0], told(_COPIED_TO)) if len(name) == 1 and not any(part[0] == _CHOOSES for part in parts) else ("", "")
    name, bar = dialogs.saves_as(owner)
    path = _PATH.search(bar)
    path = ntpath.normpath(ntpath.join(path[0] if path else "", name.strip()))
    folder, name = ntpath.split(path)
    if not (path[1:2] == ":" or path.startswith("\\\\")) and (folder or not name):  # a further folder in one that is not known
        return "", ""
    # The question has the ending that the dialog adds. It is about another file when it does not have the name.
    whole = re.search(rf"(?<!\w){re.escape(name)}(?:\.[A-Za-z0-9]+)?", told(_ASKED_OF_SAVED))
    return (whole[0], folder or re.split("[:\uff1a]", bar, maxsplit=1)[-1].strip()) if whole else ("", "")


def replaces(dialogs: Dialogs, handle: int, kind: str) -> tuple[bool, frozenset[str] | None, list[Part]]:
    """Whether this window asks whether to replace a file, the names of the buttons that may (None: not read), and its parts."""
    if kind == COPYING:
        parts = dialogs.parts(handle)
        if parts is None:
            return False, None, []
        wanted = {_REPLACES, _GOES_ON} if any(part[0] == _CHOOSES for part in parts) else {_REPLACES}
        buttons = [part for part in parts if part[0] in wanted]
        return bool(buttons), _names(buttons), parts
    owner = dialogs.owner(handle) if kind == DIALOG else None
    if not owner or dialogs.kind(owner) != DIALOG or not saves(dialogs, owner):
        return False, None, []
    if saves(dialogs, handle) or sum(kind == "Button" for kind, _ in dialogs.inside(handle)) == 1:
        return False, None, []
    parts = dialogs.parts(handle) or []
    return True, _names([part for part in parts if part[1] == _BUTTON and part[0] not in _LEAVES]), parts


def _names(buttons: list[Part]) -> frozenset[str] | None:
    """What these are called; None when that does not tell each of them."""
    called = frozenset(name for _, _, name in buttons)
    return called if called and "" not in called else None


def _parts(handle: int) -> list[Part]:
    ole, automation = ctypes.OleDLL("ole32"), c_void_p()
    ole.CoInitializeEx(None, 0)
    try:
        ole.CoCreateInstance(byref(_guid(_AUTOMATION)), None, 1, byref(_guid(_AUTOMATION_FACE)), byref(automation))
        window, every, found, length = c_void_p(), c_void_p(), c_void_p(), c_int()
        with _given_back(automation), _given_back(window), _given_back(every), _given_back(found):
            _checked(automation, _FROM_WINDOW, handle, byref(window))
            _checked(automation, _EVERYTHING, byref(every))
            _checked(window, _FIND_ALL, _BELOW, every, byref(found))
            _checked(found, _LENGTH, byref(length))
            return [_part(found, place) for place in range(length.value)]
    finally:
        ole.CoUninitialize()


def _part(found: c_void_p, place: int) -> Part:
    element, kind = c_void_p(), c_int()
    with _given_back(element):
        _checked(found, _GET, place, byref(element))
        _checked(element, _KIND, byref(kind))
        return _text(element, _ID), kind.value, _text(element, _NAME)


def _text(element: c_void_p, place: int) -> str:
    text = c_void_p()
    _checked(element, place, byref(text))
    try:
        return ctypes.cast(text, c_wchar_p).value or ""
    finally:
        ctypes.WinDLL("oleaut32").SysFreeString(text)


def _checked(thing: c_void_p, place: int, *given: object) -> None:
    if not thing or _call(thing, place, *given):
        raise OSError("UI Automation gave no answer")
