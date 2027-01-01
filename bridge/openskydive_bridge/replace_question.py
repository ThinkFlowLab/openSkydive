"""Whether a step may answer a system window that asks if a file that exists may be replaced, however it answers: a click on
a button or at a point, a key, typed text. app_question.py says what follows from it.

Such a window is known by how it is built, not by its words, its language or the app: replace_question_windows.py reads it.
A window that an app draws itself is not known here; app_question.py knows the buttons of some by their names. Only Windows
is read; elsewhere there is no reader, and nothing is held back here.
"""

import ast
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import code_check, delete_item
from .code_apps import FRONT, HARMLESS, MOVES, POINTS, PRESSES, TYPES, App, Reading, Site
from .element_labels import _name_of
from .explorer_items import names_of, places
from .gate import INPUT_METHODS
from .runs_commands import _CLICK_IS_FOCUS, _FILES, _before, _enters, _opens_a_name, chord, names, pastes, role_of
from .runs_commands_fixed import WINDOWS_EXPLORER

if TYPE_CHECKING:
    from .runs_commands import CommandInput

NOT_SHOWN = ("Not run: an app asks whether to replace something that exists, and this call does not show whether its input goes "
             "there. Read the app you mean with computer.app(\"its name\").read(), then send the input to it by that name.")
LOOK_FIRST = ("Not run: input earlier in this call may open a question whether to replace a file, and what comes after it could "
              "answer that unseen. End the call with the input that saves or pastes, read the app, and go on in the next call.")

_SAVES = frozenset({chord("ctrl+s"), chord("ctrl+shift+s"), chord("f12")})  # they may open the dialog that saves
_TO_A_FIELD = frozenset(map(chord, ("ctrl+l", "alt+d", "ctrl+e", "ctrl+f", "f4")))  # Explorer's address and search box
_DROPS = frozenset({"drag", "begin_drag", "drag_point", "release"})
_NO_BUTTON = _CLICK_IS_FOCUS + _FILES + ("combo box", "list", "tree", "header")
_LOOPS = (ast.For, ast.AsyncFor, ast.While, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
_LATER = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)  # what is in them runs when they are called

Labels = Callable[[int], list[str]]
_PRESS_KEYS = frozenset({"enter", "return", "kp_enter", "space", "spacebar"})
# Keys that press no button and are no button's letter.
_PASSIVE = frozenset({"escape", "esc", "tab", "left", "right", "up", "down", "home", "end", "pageup", "pagedown", "page_up",
                      "page_down", "backspace", "delete", "insert", *(f"f{number}" for number in range(1, 25))})
_MODIFIERS = frozenset({"ctrl", "super", "alt", "shift"})


@dataclass(frozen=True)
class FileQuestion:
    """An open question whether to replace a file."""

    app: frozenset[str]  # the names of its app, as ``runs_commands.names`` writes them
    titles: frozenset[str]  # of its window, and of those that this one opened
    replaces: frozenset[str] | None  # the names of the buttons that may replace it; None where they cannot be read
    blocks: bool = True  # its app takes no other input meanwhile
    alone: bool = False  # surely none: every other window of the app is shut to input
    file: str = ""  # the one file that would be replaced, "" where that is not sure
    folder: str = ""  # where it is: the path, or its name alone


@dataclass(frozen=True)
class FileWindows:
    questions: tuple[FileQuestion, ...] = ()
    saving: frozenset[str] = frozenset()  # the names of the apps with the system's dialog that saves a file open
    front: frozenset[str] = frozenset()  # those of the app in front; none when it cannot be told
    others: frozenset[str] = frozenset()  # those of every open app without such a question


def answers(reading: Reading, windows: FileWindows, commands: "CommandInput", labels_of: Callable[[int], list[str]]) -> bool | str:
    """Whether this step may answer such a question, or why that cannot be told, for the model. ``labels_of``: what an
    element's number was seen with."""
    unclear = False
    for site in reading.sites:
        if not _may_answer(site):
            continue
        for question in windows.questions:
            if _presses_another(site, question, labels_of):
                continue
            for app in commands.targets(site, reading):
                reached = _reaches(app, site, question, windows, commands)
                if reached:
                    return True
                unclear |= reached is None
    if unclear:
        return NOT_SHOWN
    return LOOK_FIRST if any(_after_a_save(site, reading, windows, commands, labels_of) for site in reading.sites) else False


def answered(reading: Reading, windows: FileWindows, commands: "CommandInput", labels_of: Callable[[int], list[str]]) -> FileQuestion | None:
    """The question that this step surely answers, where all it does is one press in its window. ``ask_first.Step.alone`` tells
    whether it is one press; what else the code does is looked for here."""
    if len(windows.questions) != 1 or len(reading.sites) != 1:
        return None
    (question,), (site,), apps = windows.questions, reading.sites, commands.targets(reading.sites[0], reading)
    if not _only_presses(reading, question, windows, commands):
        return None
    app = next(iter(apps)) if len(apps) == 1 else None
    if not question.file or not question.replaces or not isinstance(app, App):
        return None
    called = commands.shown_as(app)
    if not called & question.app or called & windows.others:
        return None
    of_element = site.method in PRESSES and bool(site.aims)
    if of_element and not all(aim.what and all(_named_so(one, question.replaces, labels_of) for one in aim.what) for aim in site.aims):
        return None
    numbers = {site.window, *(aim.window for aim in site.aims)} - {None}
    if not all(isinstance(number, int) for number in numbers):
        return None
    titles = {commands.window_title(app, number) for number in numbers} or {None}  # the driver often shows such a window with none
    if of_element and question.alone:
        inside = True  # its buttons are listed under the window behind it, too, which is shut
    elif titles != {None}:
        inside = titles <= question.titles
    elif of_element:
        inside = not question.blocks  # Explorer calls no other button so
    else:
        inside = question.alone and bool(windows.front & question.app)
    return question if inside else None


def _only_presses(reading: Reading, question: FileQuestion, windows: FileWindows, commands: "CommandInput") -> bool:
    """Whether this press is all that the code does, told by what it does and not by how it is written. What else it may do is a
    driver's method that sends something, what ``Reading.refocus`` has (every method that is not known to look, and each app it
    gets at, which one that is not open would be opened by), or what code_check.py refuses, such as a file."""
    (site,), opened = reading.sites, question.app | windows.others
    sent = [node.attr for node in _nodes(reading.code) if isinstance(node, ast.Attribute) and node.attr in INPUT_METHODS]
    return (sent == [site.method] and not reading.closes
            and all(apps and all(isinstance(app, App) and commands.shown_as(app) & opened for app in apps) for _, apps in reading.refocus)
            and code_check.check(reading.code) is None)


def over(windows: FileWindows) -> str:
    """The file that these questions are about, "" where there is not surely one."""
    (question, *more) = windows.questions or (None,)
    return f"{question.folder}\\{question.file}" if question is not None and question.file and not more else ""


def _named_so(one: object, buttons: frozenset[str], labels_of: Callable[[int], list[str]]) -> bool:
    """Whether an element, by its number or its name, is surely one of these buttons."""
    labels = labels_of(one) if isinstance(one, int) else [f"button {one[1]}"]
    return bool(labels) and {_name_of(label) for label in labels} <= {_name_of(f"button {name}") for name in buttons} - {""}


def file_said(question: FileQuestion, words: list[str]) -> delete_item.Target:
    """The file that would be replaced, for the questions about what the user's words say of it. Its name is told only where they have it."""
    item = {"name": question.file, "dir": False, "folder": question.folder}
    text = "\n".join(words)
    named = any(places(name, text) for name in names_of(question.file, False)) if question.file else False
    return delete_item.Target(item, named, named, ())


def questions_of_words(target: delete_item.Target, words: list[str]) -> tuple[str, ...]:
    """What a model is asked of the user's words, each to answer with one word: whether they ask for the file to be replaced, and
    where they say it is. Nothing of the window is told but a name that the words have."""
    name = json.dumps(target.item["name"], ensure_ascii=False) if target.named else ""
    there = f"a file {name}" if name else "a file of the same name"
    return (delete_item.asked(words) + (
        f"The assistant saves, copies or moves a file, and {there} is already there. What is to become of that one, by these words?\n"
        "- replace: they ask to replace or overwrite that file itself, in any words, or every file that is already there.\n"
        "- keep: it is to stay as it is, or they want to be asked.\n"
        "- other: they say nothing of it. It is this too when they only speak of replacing another file, or something inside a document, such "
        "as a word, a text, a picture or a value by another.\n"
        "Answer with one word and no explanation: replace, keep or other."),
        *(delete_item.place_questions(target, words, replaced=True) if name else ()))


def said_so(answers: list[str]) -> bool:
    return re.sub(r"\W", "", answers[0]).casefold() == "replace"


def said_of_it(target: delete_item.Target, answers: list[str], words: list[str]) -> bool:
    """Whether they surely ask for this very file: by its name, and in no other folder than it is in."""
    if not target.named or not said_so(answers):
        return False
    there, above = delete_item.said_folder(target, answers[1:], words)
    return there is True and not above


def _may_answer(site: Site) -> bool:
    """Whether this input can press a button, wherever it goes."""
    if site.method in HARMLESS or site.method in MOVES:
        return False
    if site.method != "press_key" or site.text is None:
        return True
    keys = chord(site.text)
    if keys & _PRESS_KEYS:
        return True
    return not (keys - _MODIFIERS <= _PASSIVE or keys & {"ctrl", "super"})


def _presses_another(site: Site, question: FileQuestion, labels_of: Callable[[int], list[str]]) -> bool:
    """Whether this presses an element that is surely none of the buttons that replace the file, such as No."""
    if question.replaces is None or site.method not in PRESSES or not site.aims:
        return False
    replaces = {_name_of(f"button {name}") for name in question.replaces}
    for aim in site.aims:
        if aim.what is None:
            return False
        for one in aim.what:
            labels = labels_of(one) if isinstance(one, int) else [f"button {one[1]}"] if one[1].strip() else []
            if not labels or not replaces.isdisjoint(map(_name_of, labels)):
                return False
    return True


def _reaches(app: object, site: Site, question: FileQuestion, windows: FileWindows, commands: "CommandInput") -> bool | None:
    """Whether input to this app may reach the question; None when that cannot be told."""
    if app == FRONT:
        return bool(windows.front & question.app) if windows.front else None
    if not isinstance(app, App):
        return None
    called = commands.shown_as(app)
    if not called & question.app:
        return False if called & windows.others else None
    if question.blocks or not isinstance(site.window, int):
        return True
    title = commands.window_title(app, site.window)
    return title is None or title in question.titles


def _after_a_save(site: Site, reading: Reading, windows: FileWindows, commands: "CommandInput", labels_of: Labels) -> bool:
    """Whether input before this one, in the same call, may have opened such a question, which this one may answer unseen."""
    if not _may_answer(site) or site.method in PRESSES and site.element is not None:  # a number is of an element seen before
        return False
    targets = commands.targets(site, reading)
    return any(targets & commands.targets(other, reading) and _may_open_one(other, site, reading, windows, commands, labels_of)
               for other in _earlier(site, reading))


def _may_open_one(site: Site, then: Site, reading: Reading, windows: FileWindows, commands: "CommandInput", labels_of: Labels) -> bool:
    targets, before = commands.targets(site, reading), _earlier(site, reading)
    called = frozenset().union(*(commands.shown_as(app) for app in targets if isinstance(app, App)))
    if called & names(WINDOWS_EXPLORER):  # files, into a folder
        if site.method in _DROPS or site.method == "press_key" and site.text is not None and pastes(site.text):
            left = max((other.place for other in before if _presses_save(other, reading, labels_of) is not False
                        and not _to_a_field(other)), default=(0, 0))
            return not any(_to_a_field(other) and other.place > left for other in before)
    presses = _presses_save(site, reading, labels_of)
    if presses is False or presses is None and any(  # what comes next there is a text: it was the name's field
            site.place < other.place <= then.place and _types_text(other) and (other.text is None or not _one_key(other))
            and targets & commands.targets(other, reading) for other in reading.sites):
        return False
    if called & windows.saving:
        return presses or _one_key(then)
    if site.method in POINTS and site.element is not None:  # seen before that dialog could open
        return False
    opened = [other for other in before if other.method == "press_key" and other.text is not None and chord(other.text) in _SAVES
              and targets & commands.targets(other, reading)]
    # Ctrl+S saves a file that has a name with no dialog. Text typed after it, up to this, is taken for the name in one.
    named = _types_text(site) or any(_types_text(other) and any(save in _earlier(other, reading) for save in opened) for other in before)
    return bool(opened) and (bool(presses and named) or _one_key(then) and bool(presses or named))


def _to_a_field(site: Site) -> bool:
    """Whether this opens a field for text in Explorer: a file's name, the address, the search."""
    return _opens_a_name(site) or site.method == "press_key" and site.text is not None and chord(site.text) in _TO_A_FIELD


def _presses_save(site: Site, reading: Reading, labels_of: Labels) -> bool | None:
    """Whether this presses the button that saves, in the dialog that has it; None when it may."""
    if site.method == "press_key":
        keys = chord(site.text) if site.text is not None else None
        return None if keys is None or "alt" in keys else bool(keys & _PRESS_KEYS)
    if site.method in TYPES:
        return _enters(site) if site.text is not None else None if _has_a_line_break(reading.code) else False
    if site.method not in POINTS or site.method in ("right_click", "open_menu"):
        return False
    labels = labels_of(site.element) if site.element is not None else []
    if not labels:
        return None
    # Anything but a plain click may open a file in the list, which is to save over it.
    return not (site.method == "click" and site.plain and all(role_of(label, _NO_BUTTON) for label in labels))


def _nodes(code: str) -> list[ast.AST]:
    try:
        return list(ast.walk(ast.parse(code)))
    except (SyntaxError, ValueError, RecursionError, MemoryError):  # it does not run either
        return []


def _has_a_line_break(code: str) -> bool:
    """Whether a text that the code writes, but for one it prints, has one: a text it computes may then."""
    nodes = _nodes(code)
    printed = {part for node in nodes if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print"
               for part in ast.walk(node)}
    return any(isinstance(node, ast.Constant) and isinstance(node.value, str) and re.search(r"[\r\n]", node.value)
               for node in nodes if node not in printed)


def _types_text(site: Site) -> bool:
    return site.method in TYPES and site.method != "press_key"


def _one_key(site: Site) -> bool:
    """Input as one sends to answer a question: not a text to be written."""
    return not _types_text(site) or site.text is None or len(site.text.strip()) <= 1


def _earlier(site: Site, reading: Reading) -> list[Site]:
    """The input that may come before this one. In a loop or a function that is all of it, itself too."""
    if reading.ordered:
        return _before(site, reading)
    again, later = [], False
    for node in _nodes(reading.code):
        if isinstance(node, _LOOPS + _LATER):
            start, end = (node.lineno, node.col_offset), (node.end_lineno, node.end_col_offset)
            if any(start <= other.place <= end for other in reading.sites):
                again.append((start, end))
                later |= isinstance(node, _LATER)
    if later or any(other.kept for other in reading.sites):
        return reading.sites
    return [other for other in reading.sites if other.place < site.place
            or any(start <= site.place <= end and start <= other.place <= end for start, end in again)]
