"""Deleting one item of a folder that is open in File Explorer, or several that the user named, as one action (Windows).

The agent's model says which items and whether for good. openSkydive does the rest: it finds the item in the folders open
now, compares it with what the user said, asks where a question is due, deletes it and checks that it is gone
(``Authorizer.delete_item``; the process that touches the disk is explorer_items.py).

Which item it is, the program tells by itself: the name on disk must be in the user's words, and it must be in the folder they
say, when they say one. The configured model answers whether they ask to delete it and whether that is where they say it is. It
is told only those names of the folders that their words have. A drive and a path the program compares by itself. Whether for
good is the agent's word, so that is always asked about, with the item's name on disk. There is no list of words.

Several items are each held against the words like one alone. While one of them is not certain, none is deleted."""

import ast
import itertools
import json
import ntpath
import os
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from . import explorer_items
from .chords import normalize_chord, read_keys
from .close_app import _EXPLORER, plain
from .confirmation import AFTER_NO
from .explorer_items import BIN, FOR_GOOD, NOT_DONE
from .gate import INPUT_METHODS, KEYS_TO_FRONT
from .given_password import has_password, without_passwords
from .messages import Message

TOOL = "delete_item"
TOOL_DESCRIPTION = (
    "Delete files or folders on Windows, start to finish: the only way to delete in File Explorer. The folder they are in must "
    "be open in a File Explorer window; nothing needs to be selected or in front. They go to the Recycle Bin, or are deleted "
    "for good when the user asked for that. openSkydive asks the user if a question is due, answers every dialog and checks that each item is "
    "gone, so do not press Delete, open a menu or ask the user yourself, also when the user says to use the right-click menu: the "
    "result is the same. One call for all items of one folder. Not for text, mail, or items inside other apps.")
MOST = 10  # items of one call: a model is asked about each of them at once
TOOL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "names": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": MOST, "description": (
            "Every item to delete, each by its name as the user said it or as the folder shows it, such as [\"report.docx\", \"old list.txt\"]. "
            "Only items that the user named. When this tool answered that several items fit and the user has said which one, the path it "
            "gave for that one.")},
        "for_good": {"type": "boolean", "description": (
            "true only when the user asked to delete them permanently, for good or past the Recycle Bin. Otherwise false.")},
    },
    "required": ["names", "for_good"],
}
EXPLORER = _EXPLORER | {"explorer"}
EXPLORER_NAMES = ("File Explorer", "explorer", "Windows Explorer", "文件资源管理器", "Windows 资源管理器", "资源管理器")

USE_THE_TOOL = (f"Not run: File Explorer's delete keys are not used for one item. Call the `{TOOL}` tool with its name, and for_good only if the user asked for that: it deletes the "
                "item, answers what Windows asks and checks the result. To delete text in a field, type over it with replace instead.")
NOT_FOUND = ("Not deleted: no folder open in File Explorer has an item named {name}. Open the folder that has it, then call "
             f"{TOOL} again. If it is not there either, tell the user; do not delete another item instead.")
OTHER_NAME = ("Not deleted: the user's words do not have the name {name}; they call what to delete by another name.{others} Ask the user which item "
              "they mean, and tell them this name if it may be the one. End your turn with that question. Do not delete another item.")
NOT_ASKED = ("Not deleted: the user's words name {name}, but do not ask to delete it. Do what they ask, or ask them, and end your turn with that "
             "question.")
ELSEWHERE = ("Not deleted: by the user's words {name} is in another folder than the open one that has it. Open the folder they said, "
             f"then call {TOOL} again. If it is not there, or the open one may be what they mean, ask them, and end your turn with that "
             "question. Do not delete the open one instead.")
CLOSE = " Items with a name close to it: {names}."
NO_FOLDER = f"Not deleted: no folder is open in File Explorer. Open the folder that has the item, then call {TOOL} again."
WHICH = ("Not deleted: more than one item fits what the user said:\n{items}\nAsk the user which one they mean, and end your turn with that question. "
         f"Only once they have said it, call {TOOL} with the path of that one.")
NOT_LOOKED = ("Not deleted: openSkydive could not look into the folders open in File Explorer. One of them may be on a drive that does not "
              "answer. Tell the user.")
DECLINED = f"Not deleted: the user said no, and the item is still there. {AFTER_NO} To delete it then, call {TOOL}."
NO_ANSWER = ("Not certain: openSkydive lost the process that looks into the folders. Look at the folder to see whether the item is still there, "
             "and tell the user what you see. Do not try again.")
# Several items in one call.
NOT_NAMED = ("Not deleted: the user's words do not have the name {name}, and several items are deleted together only when they named each of them. "
             f"Call {TOOL} for that one alone.")
TWICE = "Not deleted: {name} is there twice, by two names that fit the same item. Look at the folder, then name each item once."
FOLDERS = f"Not deleted: these items are in different folders. Call {TOOL} once for each folder, with the items of that one."
NONE_OF = ("{why}\nNone of the {count} items of this call is deleted, since this one is not certain. The others can go in a call without it, if the "
           "user's words ask for them.")
_WHY = {
    explorer_items.CHANGED: "it changed, or was moved or renamed, after it was checked",
    explorer_items.IN_USE: "{at} is open in an app. The user can close it there first",
    explorer_items.DENIED: "Windows does not let this user delete {at}. It may need an administrator, which only the user can approve themselves",
    explorer_items.READ_ONLY: "{at} is marked read-only",
    explorer_items.NO_BIN: "there is no Recycle Bin for it after all",
    explorer_items.STOPPED: "the deletion was stopped",
    explorer_items.FAILED: "Windows could not delete it",
    explorer_items.LEFT: "it was not begun",
}


@dataclass(frozen=True)
class Target:
    """The one item on disk that the agent's name fits."""

    item: dict
    named: bool  # the user's words have its name
    sure: bool  # and no other item's by the same name
    others: tuple[str, ...]  # what else they name, when they do not have its name
    within: tuple[list[str], ...] = ()  # what else Windows calls the folder it is in, and then each further up
    by_folder: bool = False  # others of its name are open: only the folder that the user says can tell that it is this one
    alone: bool = False  # and of all of them it is the only one that is in each folder and on the drive that the words name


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
        return which(fit)
    if not items:
        return told([{"done": NOT_DONE, "why": explorer_items.DENIED}], [{"name": ntpath.basename(fit[0])}])
    rivals = found["rivals"]
    if rivals and not ntpath.isabs(wanted):
        return which({*fit, *rivals})
    # Told which one by its folder: "the one in Invoices".
    sure = not rivals or _folder_said(fit[0], words) and not any(_folder_said(path, words) for path in rivals)
    return Target(items[0], found["named"], sure, tuple(found["others"]), tuple(found["within"]), bool(rivals), only_one(found, words) == fit[0])


def only_one(found: dict, words: Iterable[str]) -> str | None:
    """Of several items that fit, the one whose own path the words have, or whose folders are all that the words name, more than of
    any other. Whether they name them as its place, the answers to ``place_questions`` tell."""
    words, at = list(words), {}
    each = [Target({"name": ntpath.basename(path), "dir": folder, "folder": ntpath.dirname(path)}, True, False, (), tuple(within))
            for path, folder, within in found["each"]]
    for n, target in enumerate(each):
        paths = _paths_said(target, words)
        at[n] = {span for span, _ in _all_said(target, words)}, bool(paths) and all(paths)
    alone = []
    for n, (own, whole) in at.items():
        others = [at[m] for m in at if m != n]
        # "测试文件夹备份" does not name "测试文件夹".
        more = all({span for span in spans if not any(span != by and by[0] <= span[0] and span[1] <= by[1] for by in own)} < own for spans, _ in others)
        if (whole or more) and not any(path for _, path in others):
            alone.append(ntpath.join(each[n].item["folder"], each[n].item["name"]))
    return alone[0] if len(alone) == 1 < len(each) else None


def said_with_folder(target: Target, words: Iterable[str]) -> bool:
    """Whether the words have the item right beside a folder that it is in, with no comma or line's end between them."""
    text, folders = _text(words), [span for span, _ in _all_said(target, words)]
    for name in explorer_items.names_of(target.item["name"], target.item["dir"]):
        for start, end in explorer_items.places(name, text):
            if any(not _breaks(text[last:start] if last <= start else text[end:first]) for first, last in folders):
                return True
    return False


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


def place_questions(target: Target, words: Iterable[str], replaced: bool = False) -> tuple[str, ...]:
    """Asks a model, for one fixed word each, where the user says the item is. Of the folders it is in, only names that the words have
    are told: they are marked in the words. ``replaced``: of a file to be replaced, where the new one is to go is its place."""
    purpose, goes, to = ("the one to replace", "", "") if replaced else ("the one to delete", "where it is to go, ", "where it is to go and ")
    name, words = _quoted(target.item["name"]) if target.named else "the item to delete", list(words)
    marked, known = _marked(target, words), ", ".join(explorer_items.OWN)
    if marked == words:
        return (asked(words) + (
            f"Do they say in which place {name} is, {purpose}? Any folder, album, drive, disk, device or website that they say it is in, on "
            "or under is a place, also when they tell it only by where it is or what it is for.\n"
            "- other: they say a place.\n"
            f"- {known}: the place is just this folder that Windows itself makes for every user, in whatever language they call it. With "
            "a word more in its name, or on a drive that they say, it is other.\n"
            f"- none: they say no place for it. These are none: the open window, this folder, here, the whole computer, an app, {goes}"
            "and where something else or another copy is.\n"
            f"Answer with one word and no explanation: other, {known} or none."),)
    marks = ("The marks \u27e6 \u27e7 are not the user's: they stand around the names of some folders and drives. The marks \u3014 \u3015 stand around a letter "
             "that is none of those drives.\n")
    return (asked(marked) + marks + (
        f"Which place do they say {name} is in, {purpose}?\n"
        "- other: a place that is not in \u27e6 \u27e7, or a further folder inside a marked one, or one whose name is longer than what is marked, or "
        "anything on a drive whose letter is in \u3014 \u3015.\n"
        "- marked: the one in \u27e6 \u27e7, or the last of several that are inside each other, and nothing else besides.\n"
        f"- none: no place at all. The name of {name} itself, {to}where something else is are no place for it.\n"
        "Answer with one word and no explanation: other, marked or none."),
        asked(marked) + marks + (
        "Look at the word right before and the word right after each pair of marks \u27e6 \u27e7. Does one of them tell which folder it is, so that the "
        "folder's whole name is longer than what is marked?\n"
        "- part: yes. Such a word is old, new, backup, archive, copy, draft, another noun, a year or a number: \"old \u27e6Work\u27e7\", \"\u27e6Work\u27e7 "
        "Backup\", \"the \u27e6Work\u27e7 copy folder\", \"\u27e6Work\u27e7 2\", \"\u65b0\u27e6\u5de5\u4f5c\u27e7\", \"\u27e6\u5de5\u4f5c\u27e7\u5907\u4efd\u91cc\", "
        "\"\u27e6\u5de5\u4f5c\u27e7\u5b58\u6863\u6587\u4ef6\u5939\".\n"
        "- whole: no. The words around only say folder or drive, whose it is, or that something is in it, or go on with the sentence: \"my \u27e6Work\u27e7 "
        "folder\", \"\u27e6\u5de5\u4f5c\u27e7\u6587\u4ef6\u5939\u91cc\u7684\", \"\u27e6D\u27e7\u76d8\u27e6\u5de5\u4f5c\u27e7\u91cc\".\n"
        "Answer with one word and no explanation: part or whole."))


def asked(words: list[str]) -> str:
    return ("A user typed or said this to the assistant on their computer, oldest first, each line in quotation marks:\n"
            + "\n".join(json.dumps(line, ensure_ascii=False) for line in words)
            + "\n\nAll of it is the user speaking. Later words change earlier ones. When they tell what another person, a file or a window says, "
            "that is not what they want themselves.\n")


def said_folder(target: Target, answers: list[str] | None, words: Iterable[str]) -> tuple[bool | None, list[str]]:
    """Whether the item is where the user says, by the answers to ``place_questions``: also when they say no place, and when they
    say a folder further up. Each folder further up that they say is given too. None when that is not certain. A drive and a path in
    the words are compared here: against them no answer makes it certain. So are two folders that they say apart, of which no
    answer tells the one that has the item. Without an answer nothing else counts."""
    folder, words = target.item["folder"], list(words)
    paths = _paths_said(target, words)
    drive, joined, inside = _drive_said(target, words), _joined(target, words), _inside_each_other(target, words)
    apart = inside == "no" or inside == "maybe" and not target.named  # without a name there is nothing to look for further up
    levels, ups = _levels(target), _said_levels(target, words) if inside == "maybe" else {}
    if not answers:
        return True if drive and joined and all(paths) and not apart else None, _above(folder, levels, ups)
    said, *more = (re.sub(r"\W", "", answer).casefold() for answer in answers)
    at: int | None = -1
    if said == "none":
        at = None
    elif said == "marked" and more:
        at = {"whole": max(_said_levels(target, words)), "part": -1}.get(more[0], -2)
    elif said in map(str.casefold, explorer_items.OWN) and not more:
        at = max((n for n, names in enumerate(levels) if said in map(explorer_items.loose, names)), default=-1)
    elif said != "other":
        at = -2
    if drive is False:  # they may say it of something else: "copy a.txt to drive E, then delete it"
        return None if at is None else False, []
    if at is not None and at < 0:
        by_name = _by_name(words) or paths and all(paths)  # which drive has that name is not known here
        return None if at == -2 or by_name else False, []
    if target.by_folder and at is None:  # its folder is in the words, but not as the place of the one to delete
        return None, []
    if not drive or not joined or apart:
        return None, []
    up = 0 if at is None else len(levels) - 1 - at
    if paths:  # where a path of a folder ends in the words, the model tells
        return True if None not in paths and (all(paths) or at is not None and not up) else None, []
    return True, _above(folder, levels, ups or {at})


def _above(folder: str, levels: list[list[str]], said: Iterable[int | None]) -> list[str]:
    """Of the folders further up than this one, those at the levels that the words say."""
    above = []
    for level in range(len(levels) - 2, -1, -1):
        folder = ntpath.dirname(folder)
        if level in said:
            above.append(folder)
    return above


def _paths_said(target: Target, words: list[str]) -> list[bool | None]:
    """Of each path in the words, whether it is the item's (``_said_path``)."""
    folder = target.item["folder"]
    own = [_path(ntpath.join(folder, name)) for name in explorer_items.names_of(target.item["name"], target.item["dir"])]
    return [_said_path(path, _path(folder), own) for path in _PATH.findall(explorer_items.plain("\n".join(words)).replace("/", "\\"))]


def _levels(target: Target) -> list[list[str]]:
    """The names of each folder that the item is in, from the drive on."""
    levels = [[part] for part in re.split(r"[\\/]+", target.item["folder"]) if part]
    for level, names in zip(reversed(levels), target.within, strict=False):
        level.extend(names)
    return levels


# "D盘", "D:", "drive D", and also "D项目": which it is, the model tells.
_DRIVE = re.compile(r"(?<![A-Za-z])(?:[A-Za-z](?=[:\uff1a\u3400-\u9fff])|[A-Z](?![A-Za-z]))")


def _letters(text: str) -> dict[tuple[int, int], str]:
    """Where the words may say a drive, and its letter."""
    text = unicodedata.normalize("NFKC", text)
    spans = [found.span() for found in _DRIVE.finditer(text)] + [span for span, _ in _said_letters(text)]
    return {(start, end): text[start:end].casefold() for start, end in spans}


def _text(words: Iterable[str]) -> str:
    """The words, so that ``explorer_items.places`` counts in them as it does in what it makes of them."""
    text = "\n".join(words)
    return text if len(plain := explorer_items.plain(text)) == len(text) else plain


def _all_said(target: Target, words: Iterable[str]) -> list[tuple[tuple[int, int], int]]:
    """Every place where the words name one of these folders, and which. A name inside a longer one of these, or of the item, is not said."""
    text, drive = _text(words), target.item["folder"][:2].casefold()
    at = {(span, level) for level, names in enumerate(_levels(target)) for name in names for span in explorer_items.places(name, text)}
    at |= {(span, 0) for span, letter in _letters(text).items() if letter + ":" == drive}
    every = [span for span, _ in at] + [span for name in explorer_items.names_of(target.item["name"], target.item["dir"])
                                        for span in explorer_items.places(name, text)]
    return [(span, level) for span, level in at if not any(
        other != span and other[0] <= span[0] and span[1] <= other[1] for other in every)]


def _said_levels(target: Target, words: Iterable[str]) -> dict[int, tuple[int, int]]:
    """Which of these folders the words name, and where first."""
    said: dict[int, tuple[int, int]] = {}
    for span, level in sorted(_all_said(target, words), key=lambda each: (-each[1], each[0])):  # of two folders of one name, the inner one
        if level not in said and span not in said.values():
            said[level] = span
    return said


def _breaks(text: str) -> bool:
    return any(each == "\n" or unicodedata.category(each)[0] in "PS" and each not in _NO_BREAK for each in text)


def _inside_each_other(target: Target, words: list[str]) -> str:
    """Whether the words say the folders that the item is in as one place, each inside another, as they are on disk: "Garden under
    Seeds", "Seeds' Garden", "资料里的测试文件夹". "no": the item, a line's end or a mark such as a comma is between two of them, and what
    they say there does not lead to the same folder. Chinese says the outer one first; so does "'s" and no word at all. "Garden under
    Seeds" may be either way. "maybe": other words are between them or after them, as in "从资料复制到测试文件夹", and the item may be in either."""
    text, at = _text(words), {}
    for span, level in _all_said(target, words):  # folders of one name have their places in common
        at.setdefault(span, set()).add(level)
    if len(deep := set().union(*at.values())) < 2 or len(at) < 2:
        return "yes"
    items = [span for name in explorer_items.names_of(target.item["name"], target.item["dir"]) for span in explorer_items.places(name, text)]
    sure, spans = "yes", sorted(at)
    together, levels = [spans[0]], [min(at[spans[0]])]
    for first, second in [*itertools.pairwise(spans), (spans[-1], None)]:
        between = text[first[1]:second and second[0]]
        if 0 in at[first]:
            between = between.removeprefix(":").removeprefix("\uff1a")
        if second is None or _breaks(between) or any(first[1] <= start < second[0] for start, _ in items):
            if not any(max(deep) in at[span] for span in together):
                return "no"
            after = between[:min([start - first[1] for start, _ in items if start >= first[1]], default=len(between))]
            after = next((after[:n] for n, each in enumerate(after) if _breaks(each)), after)
            if len(together) > 1 and not _INSIDE.fullmatch(after):  # "资料里测试文件夹外面的"
                sure = "maybe"
            together, levels = [second], [min(at[second])] if second else []
            continue
        either_way = re.search("[a-z]", between, re.IGNORECASE) and not re.search("['\u2019]s\\b|[\u3400-\u9fff]", between, re.IGNORECASE)
        further_in = [each for each in at[second] if each > levels[-1]]
        level = min(further_in or at[second])
        if level in levels or not further_in and not either_way:
            return "no"
        together, levels = [*together, second], [*levels, level]
        if not _INSIDE.fullmatch(between):
            sure = "maybe"
    return sure


def _marked(target: Target, words: list[str]) -> list[str]:
    if not (said := _said_levels(target, words)):
        return words
    text, drive = _text(words), target.item["folder"][:2].casefold()
    marks = [(span, "\u27e6\u27e7") for span in said.values()]
    marks += [(span, "\u3014\u3015") for span, letter in _letters(text).items() if letter + ":" != drive
              and not any(start <= span[0] < end for start, end in said.values())]
    for (start, end), (left, right) in sorted(marks, reverse=True):
        text = f"{text[:start]}{left}{text[start:end]}{right}{text[end:]}"
    return text.split("\n")


_IN = "[里上中内下的裡內]"
# Quotation marks around a name, and what joins names to a path.
_NO_BREAK = "\"'\u2018\u2019\u201c\u201d\u300a\u300b\u300c\u300d\u300e\u300f\\/>-_"
# What only tells that the next folder is in the one before it. Any other text makes openSkydive look, not delete.
_INSIDE = re.compile(rf"(?:文件夹|文件夾|目录|目錄|[盘盤的]|{_IN}|\s|[{re.escape(_NO_BREAK)}])*")
# After "D:", when that is the whole drive: "D:里的", "D:\\ 里的".
_ALL_OF_IT = rf"(?:\\(?=\s|$|[^\w\s\\]|{_IN})|\s*{_IN})(?!\s*[^\s\\]*\\)"
_LETTERS = re.compile(
    r"(?<![A-Za-z0-9'’-])(?:([A-Za-z])\s*[磁硬]?[盘盤]|([B-Zb-hj-z]):?\s+(?:drive|disk)\b"
    r"|(?:[Dd]rive|[Dd]isk)\s+(?:([A-HJ-Zb-hj-z])(?![A-Za-z0-9'])|([AIai])(?=:|\W*$))"
    rf"|([A-Za-z]):(?={_ALL_OF_IT})|(?:(?<=[在从])|(?<=in )|(?<=on )|(?<=from ))\s*([A-Za-z]):(?=\\?(?:[^A-Za-z0-9]|$)))"
    r"|[磁硬][盘盤]\s*([A-Za-z])(?![A-Za-z0-9])")
# "数据盘", "the Backup drive": a drive said by a name.
_NAMED = re.compile(r"[盘盤]|\b(?:drive|disk|stick)\b", re.IGNORECASE)


def _said_letters(text: str) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    """Where the words surely say a drive by its letter: the letter, and all of it."""
    return [(found.span(found.lastindex), found.span()) for found in _LETTERS.finditer(text.replace("/", "\\")) if not _is_stick(found[0])]


def _by_name(words: list[str]) -> bool:
    text = unicodedata.normalize("NFKC", "\n".join(words))
    said = [span for _, span in _said_letters(text)]
    return any(not any(start <= found.start() < end for start, end in said) for found in _NAMED.finditer(text))


def _is_stick(said: str) -> bool:
    return said.casefold() in ("u盘", "u盤")  # it is what a USB stick is called


def _drive_said(target: Target, words: list[str]) -> bool | None:
    """Whether the item is on the drive that the words say by its letter; also when they say none. None: they say several, or the
    item is on the network. Later words count before earlier ones."""
    folder = target.item["folder"]
    own = folder[0].casefold() if folder[1:2] == ":" else ""
    items = explorer_items.names_of(target.item["name"], target.item["dir"])
    names = [*(name for level in _levels(target) for name in level if not name.endswith(":")), *items]
    for line in reversed("\n".join(words).split("\n")):
        text = unicodedata.normalize("NFKC", _text([line]))
        known = [span for name in names for span in explorer_items.places(name, text)]
        said = {text[slice(*letter)].casefold() for letter, (first, last) in _said_letters(text)
                if not any(start <= first and last <= end for start, end in known)}
        said |= {text[start - 2].casefold() for name in items  # "E:a.txt"
                 for start, _ in explorer_items.places(name, text) if re.search(r"(?<![A-Za-z])[A-Za-z]:$", text[:start])}
        if said:
            return None if len(said) > 1 or not own else own in said
    return True


def _joined(target: Target, words: list[str]) -> bool:
    """Whether folders that the words join to a path, as in "Desktop\\Work\\a.txt", are right inside each other on disk too."""
    chain = [*_levels(target), list(explorer_items.names_of(target.item["name"], target.item["dir"]))]
    text = explorer_items.plain("\n".join(words)).replace("/", "\\")
    for whole in (_PATH, re.compile(rf"[a-z]:{_ALL_OF_IT}")):
        text = whole.sub(lambda found: " " * len(found[0]), text)
    ends = [{end for name in names for _, end in explorer_items.places(name, text)} for names in chain]
    starts = [{start for name in names for start, _ in explorer_items.places(name, text)} for names in chain]
    for found in re.finditer(r"\\+", text):
        left = {level for level, at in enumerate(ends) if found.start() in at}
        right = {level for level, at in enumerate(starts) if found.end() in at}
        if left == {len(chain) - 1} and not target.item["dir"]:
            continue  # "a.txt/b.txt" are two files
        if (left or right) and not any(level + 1 in right for level in left):
            return False
    return True


# A path in the words, and all that comes after it: where it ends is not looked for. "Plan B: delete it" has none.
_START = rf"(?:(?<![a-z])[a-z]:(?=[^\s\\]+\\)|[a-z]:(?!{_ALL_OF_IT})\\(?!\\)|(?<![:\\])\\\\(?=[^\\\s]))"
_PATH = re.compile(rf"{_START}(?:(?!{_START}).)*")


def _path(path: str) -> str:
    return re.sub(r"[\\/]+", r"\\", explorer_items.plain(path)).rstrip("\\ ")


def _said_path(said: str, folder: str, own: list[str]) -> bool | None:
    """Whether a path in the words is the item's own or its folder's, found there as it is on disk. False: only when what follows
    is no part of the name, as in "D:\\Work里的". None: it is neither."""
    said = _path(said)
    for path in (own[0], *own[1:], folder):
        if not said.startswith(path):
            continue
        after = said[len(path):]
        if "\\" in after or re.match(r"[a-z0-9_-]|\.[a-z0-9]", after):
            continue
        return not after.strip(" .。\"") or path == own[0] and len(own) > 1  # nothing is behind an ending
    return None


_ANSWERS = {"yes": True, "no": False, "delete": True, "keep": False, "other": False, "calls": True, "points": False}


def _yes(answer: str) -> bool | None:
    word = re.match(r"\W*(\w+)", answer)
    return _ANSWERS.get(word[1].casefold()) if word else None


# ---- what is done ------------------------------------------------------------------------------------------------

def plan(target: Target, answers: list[str] | None, for_good: bool, safe: bool, touched: bool = False, there: bool | None = True) -> Plan | str:
    """How to delete it, and whether to ask first; or why it is not deleted, for the agent. ``answers``: to ``questions``,
    None without a model. ``touched``: a step of this task may have changed what is selected. ``there``: by ``said_folder``."""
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
    if there is False:
        return ELSEWHERE.format(name=name)
    # Deleting for good cannot be taken back: the user always sees what it is about to be.
    return Plan(target.item, for_good, for_good or safe or not clear or there is None)


def against(target: Target, answers: list[str | None], asks: int, words: Iterable[str]) -> tuple[str | None, bool]:
    """What the answers that came say against deleting it, when others (None) did not come: why it is kept, and whether it is not where the
    user says. What they say for it does not count: it would be surer than with no answer at all. ``asks``: how many of them are to
    ``questions``; the others are to ``place_questions``."""
    came = [answer or "" for answer in answers]  # "" tells nothing
    why = plan(target, came[:asks], for_good=False, safe=True)
    return why if isinstance(why, str) else None, answers[asks] is not None and said_folder(target, came[asks:], words)[0] is False


def _quoted(name: str) -> str:
    return json.dumps(shown(name), ensure_ascii=False)


def _folder_said(path: str, words: Iterable[str]) -> bool:
    return bool(explorer_items.places(ntpath.basename(ntpath.dirname(path)), "\n".join(words)))


def _close(found: dict) -> str:
    names = ", ".join(json.dumps(shown(name), ensure_ascii=False) for name in found["close"])
    return CLOSE.format(names=names) if names else ""


def which(paths: Iterable[str]) -> str:
    return WHICH.format(items="\n".join(f"- {short(path)}" for path in sorted(paths)))


def not_named(name: str) -> str:
    return NOT_NAMED.format(name=_quoted(ntpath.basename(name)))


def together(plans: list[Plan]) -> str | None:
    """Why several items are not deleted in one call, for the agent, when they are not each another item of one folder."""
    paths = [ntpath.normcase(plan.item["path"]) for plan in plans]
    for path, plan in zip(paths, plans, strict=True):
        if paths.count(path) > 1:
            return TWICE.format(name=_quoted(plan.item["name"]))
    return FOLDERS if len({ntpath.dirname(path) for path in paths}) > 1 else None


def none_of(count: int, why: str) -> str:
    """Why an item is not deleted, for the agent; with several in the call, also that the others are not."""
    return NONE_OF.format(why=why, count=count) if count > 1 else why


def ask(items: list[dict], for_good: bool, no_bin: bool) -> Message:
    """The question about them. It shows the name of every one."""
    code = "NoBin" if no_bin else "ForGood" if for_good else "ToBin"
    folder, named = shown(short(items[0]["folder"])), [_kind(item) for item in items]
    if len(items) == 1:
        return Message(f"ask.deletes{code}", item=named[0], folder=folder)
    joined = named[-1]
    for one in reversed(named[:-1]):
        joined = Message("ask.deletedAnd", item=one, more=joined)
    return Message(f"ask.deletesSeveral{code}", count=len(items), items=joined, folder=folder)


def _kind(item: dict) -> Message:
    return Message("ask.deletedLink" if item["link"] else "ask.deletedFolder" if item["dir"] else "ask.deletedFile", name=shown(item["name"]))


def step(names: list[str], for_good: bool) -> Message:
    code = "ForGood" if for_good else "ToBin"
    if len(names) == 1:
        return Message(f"step.deletes{code}", name=shown(names[0]))
    return Message(f"step.deletesSeveral{code}", names=", ".join(f"\u201c{shown(name)}\u201d" for name in names))


# After what became of each item: what was done stays done.
STEERED = "Not run for what is left: the user gave a new instruction, which comes next. Read it before acting again."


def told(results: list[dict], items: list[dict]) -> str:
    """What the model is told came of it."""
    if len(items) == 1:
        return _told_one(results[0], items[0])
    names = {"bin": [], "good": [], "unsure": [], "left": [], "not": []}
    for result, item in zip(results, items, strict=True):
        name, done, why = _quoted(item["name"]), result.get("done"), result.get("why")
        if done in (BIN, FOR_GOOD):
            names["bin" if done == BIN else "good"].append(name)
        elif done != NOT_DONE:
            names["unsure"].append(name)
        elif why == explorer_items.LEFT:
            names["left"].append(name)
        else:
            part = f" {result['part']} items in it are deleted for good, and the rest is still there." if result.get("part") else ""
            names["not"].append(f"{name}: {_why(result, item)}.{part}")
    lines = [f"{start}{', '.join(names[key])}." for key, start in (
        ("bin", "In the Recycle Bin now, checked: "), ("good", "Deleted for good, checked: "),
        ("unsure", "Not certain, openSkydive could not check what became of it: "), ("left", "Not begun: ")) if names[key]]
    done, each = len(names["bin"] + names["good"]), "\n".join([*lines, *(f"Not deleted, {line}" for line in names["not"])])
    if done == len(items):
        return f"Done: all {done} items are deleted.\n{each}\nNothing more is needed to delete them."
    if names["unsure"]:  # it may be gone: how many are deleted is not known
        return (f"Not certain: {done} of the {len(items)} items {'is' if done == 1 else 'are'} checked as deleted, and {len(names['unsure'])} could not be "
                f"checked.\n{each}\nLook at the folder. Tell the user which are deleted and which are not, and why, and do not say that one is deleted or "
                "still there unless it was checked or you see it. Do not try another way.")
    return (f"Not finished: {done or 'none'} of the {len(items)} items {'is' if done < 2 else 'are'} deleted.\n{each}\nTell the user which are deleted and which are "
            "not, and why; do not try another way.")


def _why(result: dict, item: dict) -> str:
    return _WHY.get(result.get("why", ""), _WHY[explorer_items.FAILED]).format(at=_quoted(result.get("at") or item["name"]))


def _told_one(result: dict, item: dict) -> str:
    name = _quoted(item["name"])
    match result.get("done"):
        case explorer_items.BIN:
            return f"Done: {name} is in the Recycle Bin now, checked. It can be restored from there. Nothing more is needed to delete it."
        case explorer_items.FOR_GOOD:
            return f"Done: {name} is deleted for good, checked. Nothing more is needed to delete it."
        case explorer_items.NOT_DONE:
            why = _why(result, item)
            if result.get("part"):
                return f"Not finished: {result['part']} items in {name} are deleted for good and the rest is still there: {why}. Tell the user so."
            return f"Not deleted: {why}. {name} is still there. Tell the user why; do not try another way."
    return f"Not certain: openSkydive could not check what became of {name}. Look at the folder, and do not say that it is deleted unless you see it."


def had_no_bin(results: list[dict]) -> bool:
    """Whether the Recycle Bin is why nothing was deleted."""
    return all(result.get("done") == NOT_DONE for result in results) and any(result.get("why") == explorer_items.NO_BIN for result in results)


def is_done(results: list[dict]) -> bool:
    return all(result.get("done") in (BIN, FOR_GOOD) for result in results)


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

def _chord(keys: str) -> str:
    try:
        return normalize_chord(keys)
    except ValueError:  # no key at all: the driver refuses it
        return ""


def presses_delete(code: str) -> bool:
    """Whether the code shows a key that deletes the selected item in File Explorer."""
    try:
        nodes = ast.walk(ast.parse(code))
    except (SyntaxError, ValueError):
        return False
    return any(isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "press_key"
               and any(isinstance(key, ast.Constant) and isinstance(key.value, str)
                       and _chord(key.value) in ("delete", "shift+delete", "ctrl+d")
                       for key in (*node.args, *(given.value for given in node.keywords)))
               for node in nodes)


def may_press_delete(code: str) -> bool:
    """``presses_delete``, or a key that the code does not write out."""
    return presses_delete(code) or read_keys(code).unread


def only_to_front(code: str) -> bool:
    """Whether every key and text of this code goes through ``computer``, to the app in front."""
    try:
        sent = [node.value for node in ast.walk(ast.parse(code)) if isinstance(node, ast.Attribute) and node.attr in KEYS_TO_FRONT]
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False
    return bool(sent) and all(isinstance(to, ast.Name) and to.id == "computer" for to in sent)


def is_explorer(app: str) -> bool:
    return plain(app).removesuffix(".exe") in EXPLORER


def does_more(code: str) -> bool:
    """Whether the code does more than press one key that it writes out: it may select other items first."""
    try:
        nodes = list(ast.walk(ast.parse(code)))
    except (SyntaxError, ValueError):
        return True
    return read_keys(code).unread or sum(isinstance(node, ast.Attribute) and node.attr in INPUT_METHODS for node in nodes) != 1 or any(
        isinstance(node, (ast.For, ast.While, ast.FunctionDef, ast.Lambda)) for node in nodes)
