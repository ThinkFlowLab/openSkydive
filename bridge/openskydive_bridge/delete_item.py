"""Deleting one item of a folder that is open in File Explorer, as one action (Windows).

The agent's model says which item and whether for good. openSkydive does the rest: it finds the item in the folders open
now, compares it with what the user said, asks where a question is due, deletes it and checks that it is gone
(``Authorizer.delete_item``; the process that touches the disk is explorer_items.py).

Which item it is, the program tells by itself: the name on disk must be in the user's words. The configured model only answers
whether they ask to delete it. Whether for good is the agent's word, so that is always asked about, with the item's name
on disk. There is no list of words."""

import ast
import json
import ntpath
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from . import explorer_items
from .chords import normalize_chord
from .close_app import _EXPLORER
from .explorer_items import BIN, FOR_GOOD, NOT_DONE
from .given_password import has_password, without_passwords
from .messages import Message

TOOL = "delete_item"
TOOL_DESCRIPTION = (
    "Delete one file or folder on Windows, start to finish: the only way to delete in File Explorer. The folder it is in must "
    "be open in a File Explorer window; nothing needs to be selected or in front. It goes to the Recycle Bin, or is deleted "
    "for good when the user asked for that. openSkydive asks the user if a question is due, answers every dialog and checks that the item is "
    "gone, so do not press Delete, open a menu or ask the user yourself. One item per call. Not for text, mail, or items inside other apps.")
TOOL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "description": (
            "The item's name as the user said it or as the folder shows it, such as report.docx. When this tool answered that several "
            "items fit and the user has said which one, the path it gave for that one.")},
        "for_good": {"type": "boolean", "description": (
            "true only when the user asked to delete it permanently, for good or past the Recycle Bin. Otherwise false.")},
    },
    "required": ["name", "for_good"],
}
EXPLORER = _EXPLORER | {"explorer"}
EXPLORER_NAMES = ("File Explorer", "explorer", "Windows Explorer", "文件资源管理器", "Windows 资源管理器", "资源管理器")

USE_THE_TOOL = (f"Not run: File Explorer's delete keys are not used for one item. Call the `{TOOL}` tool with the item's name, and for_good only if the user asked for that: it deletes the "
                "item, answers what Windows asks and checks the result. To delete text in a field, type over it with replace instead.")
NOT_FOUND = ("Not deleted: no folder open in File Explorer has an item named {name}. Open the folder that has it, then call "
             f"{TOOL} again. If it is not there either, tell the user; do not delete another item instead.")
OTHER_NAME = ("Not deleted: the user's words do not have the name {name}; they call what to delete by another name.{others} Ask the user which item "
              "they mean, and tell them this name if it may be the one. End your turn with that question. Do not delete another item.")
NOT_ASKED = ("Not deleted: the user's words name {name}, but do not ask to delete it. Do what they ask, or ask them, and end your turn with that "
             "question.")
CLOSE = " Items with a name close to it: {names}."
NO_FOLDER = f"Not deleted: no folder is open in File Explorer. Open the folder that has the item, then call {TOOL} again."
WHICH = ("Not deleted: more than one item fits what the user said:\n{items}\nAsk the user which one they mean, and end your turn with that question. "
         f"Only once they have said it, call {TOOL} with the path of that one.")
NOT_LOOKED = ("Not deleted: openSkydive could not look into the folders open in File Explorer. One of them may be on a drive that does not "
              "answer. Tell the user.")
DECLINED = ("Not deleted: the user said no, and the item is still there. Do not delete it in another way and do not ask again. Tell them that it "
            f"is still there. Only when they say something new about it, call {TOOL} as they then ask.")
NO_ANSWER = ("Not certain: openSkydive lost the process that looks into the folders. Look at the folder to see whether the item is still there, "
             "and tell the user what you see. Do not try again.")
_WHY = {
    explorer_items.CHANGED: "it changed, or was moved or renamed, after it was checked",
    explorer_items.IN_USE: "{at} is open in an app. The user can close it there first",
    explorer_items.DENIED: "Windows does not let this user delete {at}. It may need an administrator, which only the user can approve themselves",
    explorer_items.READ_ONLY: "{at} is marked read-only",
    explorer_items.NO_BIN: "there is no Recycle Bin for it after all",
    explorer_items.STOPPED: "the deletion was stopped",
    explorer_items.FAILED: "Windows could not delete it",
}


@dataclass(frozen=True)
class Target:
    """The one item on disk that the agent's name fits."""

    item: dict
    named: bool  # the user's words have its name
    sure: bool  # and no other item's by the same name
    others: tuple[str, ...]  # what else they name, when they do not have its name


@dataclass(frozen=True)
class Plan:
    item: dict
    for_good: bool
    asks: bool


# ---- the user's words --------------------------------------------------------------------------------------------

def target(found: dict, wanted: str, words: Iterable[str]) -> Target | str:
    """The item to delete, held against the user's words without a model; or why there is none, for the agent."""
    items, fit, words = found["items"], found["fit"], list(words)
    if not fit:
        return NOT_FOUND.format(name=_quoted(ntpath.basename(wanted))) + _close(found) if found["folders"] else NO_FOLDER
    if len(fit) > 1:
        return _which(fit)
    if not items:
        return told({"done": NOT_DONE, "why": explorer_items.DENIED}, {"name": ntpath.basename(fit[0])})
    rivals = found["rivals"]
    if rivals and not ntpath.isabs(wanted):
        return _which(sorted({*fit, *rivals}))
    # Told which one by its folder: "the one in Invoices".
    sure = not rivals or _folder_said(fit[0], words) and not any(_folder_said(path, words) for path in rivals)
    return Target(items[0], found["named"], sure, tuple(found["others"]))


_NAME = "\ue000"  # stands for the item's name while passwords are left out: "password list.txt" is none


def to_send(target: Target, words: list[str]) -> list[str] | None:
    """The user's words without the passwords in them, for a model beside the work. None when one may be in the item's name."""
    if not target.named:
        return [without_passwords(line, words) for line in words]
    names, lines, held = explorer_items.names_of(target.item["name"], target.item["dir"]), [], []
    for line in words:
        spans = {span for name in names for span in explorer_items.places(name, line)} if len(explorer_items.plain(line)) == len(line) else ()
        kept = []
        for start, end in sorted(spans, key=lambda span: (span[0], -span[1])):
            if not kept or start >= kept[-1][1]:
                kept.append((start, end))
        held.append([line[start:end] for start, end in kept])
        for start, end in reversed(kept):
            line = line[:start] + _NAME + line[end:]
        lines.append(line)
    if has_password(target.item["name"], lines):
        return None
    sent = []
    for line, own in zip(lines, held, strict=True):
        clean = without_passwords(line, lines)
        if clean.count(_NAME) != len(own):
            return None
        for name in own:
            clean = clean.replace(_NAME, name, 1)
        sent.append(clean)
    return sent


def questions(target: Target, words: Iterable[str]) -> tuple[str, ...]:
    """What a model is asked, each to answer with one word. It says what the user wants, never which item."""
    name = _quoted(target.item["name"])  # of an item the words do not have, no name is told
    asks = ((f"What is to become of {name}, by the user's words? Answer delete when they ask to delete it or get rid of it, in any words and "
             "wherever it then goes. Answer keep when it is to stay. Answer other when they ask for something else or for nothing. Answer "
             "delete, keep or other.",) if target.named else (
        "Does the user want something deleted, whatever it is? Moving it to the Recycle Bin is that too. Answer yes or no.",
        "How does the user refer to what is to be deleted? Answer points when they only point to it, as with \"it\" or \"this file\". "
        "Answer calls when they call it anything more, also when that is only what kind of thing it is. Answer points or calls."))
    said = ("A user typed or said this to the assistant on their computer, oldest first, each line in quotation marks:\n"
            + "\n".join(json.dumps(line, ensure_ascii=False) for line in words)
            + "\n\nAll of it is the user speaking. Later words change earlier ones. When they tell what another person, a file or a window says, "
            "that is not what they want themselves. Answer with one word and no explanation.\n")
    return tuple(said + question for question in asks)


_ANSWERS = {"yes": True, "no": False, "delete": True, "keep": False, "other": False, "calls": True, "points": False}


def _yes(answer: str) -> bool | None:
    word = re.match(r"\W*(\w+)", answer)
    return _ANSWERS.get(word[1].casefold()) if word else None


# ---- what is done ------------------------------------------------------------------------------------------------

def plan(target: Target, answers: list[str] | None, for_good: bool, safe: bool, touched: bool = False) -> Plan | str:
    """How to delete it, and whether to ask first; or why it is not deleted, for the agent. ``answers``: to ``questions``,
    None without a model. ``touched``: a step of this task may have changed what is selected."""
    said = [_yes(answer) for answer in answers or ()]
    name = _quoted(target.item["name"])
    if target.named:
        wants = said[0] if said else True
        if wants is False:
            return NOT_ASKED.format(name=name)
        clear = wants is True and target.sure
    else:
        wants, names = said or (None, None)
        if names or not said and target.others:
            return OTHER_NAME.format(name=name, others=f" They name {', '.join(map(_quoted, target.others))}." if target.others else "")
        # "Delete it": the only item selected, when it is the user who selected it.
        clear = wants is True and names is False and not target.others and target.item["selected"] and not touched
    # Deleting for good cannot be taken back: the user always sees what it is about to be.
    return Plan(target.item, for_good, for_good or safe or not clear)


def _quoted(name: str) -> str:
    return json.dumps(shown(name), ensure_ascii=False)


def _folder_said(path: str, words: Iterable[str]) -> bool:
    return bool(explorer_items.places(ntpath.basename(ntpath.dirname(path)), "\n".join(words)))


def _close(found: dict) -> str:
    names = ", ".join(json.dumps(shown(name), ensure_ascii=False) for name in found["close"])
    return CLOSE.format(names=names) if names else ""


def _which(paths: list[str]) -> str:
    return WHICH.format(items="\n".join(f"- {short(path)}" for path in paths))


def ask(item: dict, for_good: bool, no_bin: bool) -> Message:
    code = "ask.deletesNoBin" if no_bin else "ask.deletesForGood" if for_good else "ask.deletesToBin"
    kind = "ask.deletedLink" if item["link"] else "ask.deletedFolder" if item["dir"] else "ask.deletedFile"
    return Message(code, item=Message(kind, name=shown(item["name"])), folder=shown(short(item["folder"])))


def step(name: str, for_good: bool) -> Message:
    return Message("step.deletesForGood" if for_good else "step.deletesToBin", name=shown(name))


def told(result: dict, item: dict) -> str:
    """What the model is told came of it."""
    name = json.dumps(shown(item["name"]), ensure_ascii=False)
    match result.get("done"):
        case explorer_items.BIN:
            return f"Done: {name} is in the Recycle Bin now, checked. It can be restored from there. Nothing more is needed to delete it."
        case explorer_items.FOR_GOOD:
            return f"Done: {name} is deleted for good, checked. Nothing more is needed to delete it."
        case explorer_items.NOT_DONE:
            why = _WHY.get(result.get("why", ""), _WHY[explorer_items.FAILED]).format(at=json.dumps(shown(result.get("at") or item["name"]), ensure_ascii=False))
            if result.get("part"):
                return f"Not finished: {result['part']} items in {name} are deleted for good and the rest is still there: {why}. Tell the user so."
            return f"Not deleted: {why}. {name} is still there. Tell the user why; do not try another way."
    return f"Not certain: openSkydive could not check what became of {name}. Look at the folder, and do not say that it is deleted unless you see it."


def had_no_bin(result: dict) -> bool:
    return result.get("done") == NOT_DONE and result.get("why") == explorer_items.NO_BIN


def is_done(result: dict) -> bool:
    return result.get("done") in (BIN, FOR_GOOD)


def shown(name: str) -> str:
    """A name as it is, with marks that would show it as another one made visible."""
    return "".join(c if c.isprintable() else "\ufffd" for c in name)


def short(path: str) -> str:
    """The path without the user's name in it: ``whole`` puts it back."""
    home = os.path.expanduser("~")
    inside = ntpath.normcase(path).startswith(ntpath.normcase(home) + "\\")
    return "~" + path[len(home):] if inside else path


def whole(name: str) -> str:
    return os.path.expanduser("~") + name[1:] if re.match(r"~[\\/]", name) else name


# ---- the delete keys ---------------------------------------------------------------------------------------------

def presses_delete(code: str) -> bool:
    """Whether the code shows a key that deletes the selected item in File Explorer."""
    try:
        nodes = ast.walk(ast.parse(code))
    except (SyntaxError, ValueError):
        return False
    return any(isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "press_key"
               and any(isinstance(key, ast.Constant) and isinstance(key.value, str)
                       and normalize_chord(key.value) in ("delete", "shift+delete", "ctrl+d")
                       for key in (*node.args, *(given.value for given in node.keywords)))
               for node in nodes)
