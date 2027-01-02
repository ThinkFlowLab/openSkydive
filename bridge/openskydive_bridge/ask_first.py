"""What the user is asked about in Normal mode too: deleting for good, and paying what they did not name.

The configured model judges it, in small questions of their own beside the work: once for the task, whether any step of
it might do either, and only then for each step. There is no list of words. Whether the user named the payment is not
left to the model: it copies the amount and the payee from the user's words in one question and from the screen in the
other, and the program compares them.

The user is asked unless one of three things is known. There is no other way out, and whatever cannot be read, does not
agree or is not understood leaves the question:
1. The model said of the task that no step of it would do either (``AskFirst.never``). Its steps are not judged then.
2. The model said of the step that it does neither, shown a screen to which nothing was sent since (``View.current``).
3. The payment is proved to be the one the user named (``proved``), and it is made for the first time.

Once the user said no to a step, the model is also asked of each later one whether it does the same in another way
(``AskFirst.again``), in the same question where the step is judged anyway. That one never asks the user: a step is held
back where the model says so, and goes where there is no answer.
"""

import ast
import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable, Iterable
from decimal import Decimal
from typing import NamedTuple

from .code_apps import HARMLESS, TYPES, Reading, Site
from .element_labels import apps_read
from .kept_names import read_first
from .plan_steps import LEFT_OUT, reported_focus
from .read_ahead import ahead
from .refused import SaidNo, without_folders
from .tree_lines import alike_on, pieces_on
from .window_close import only_closes

log = logging.getLogger(__name__)

Judge = Callable[[str], Awaitable[str]]  # a question to the configured model, and its answer
Look = Callable[[str], Awaitable[bool]]  # reads this window of the step's app anew, "" the one in front; whether it could

TASK_S = 6.0  # the longest the first step waits for the task's answer
STEP_S = 5.0  # and each step for its own
MAX_SCREEN = 12_000  # characters of the screen sent with a step
MAX_KEPT = 8_000  # characters of earlier steps' code sent with one that uses their names
MAX_LINES = 5_000  # lines kept of one window
MAX_WINDOWS = 5  # windows of one app read anew for one step
EARLIER = 5  # requests of the same conversation told with a new one

DELETES = (
    "`deletes_for_good`: this step itself deletes something that cannot be brought back afterwards, by a button, a key or a "
    "command (emptying the Recycle Bin or Trash, deleting past it, deleting in a terminal, dropping a table, wiping a disk, "
    "undoing edits to files that were never committed). It is this also when the user asked for just that. It is not this "
    "when the thing goes to the Recycle Bin or Trash, when undo brings it back, or when a document is replaced or closed without saving.")
PAYS = (
    "`pays`: with this step money leaves the user: it pays, buys, orders, books, subscribes, tops up, donates, sends a red packet "
    "or transfers. It is this also when the user asked for just that.")


class Step(NamedTuple):
    """One step as it is told to the model. Every kind of step is made into this, and ``step_question`` alone writes it."""

    title: str
    code: str
    apps: frozenset[str] | None = None  # None: not known
    numbers: tuple[int, ...] = ()  # the elements it may act on
    kept: tuple[str, ...] = ()  # the earlier steps' code whose names it uses
    typed: tuple[str, ...] = ()  # what it types
    withheld: str = ""  # why nothing of it is sent, and the user is asked
    unaimed: bool = False  # it clicks a point or presses a key: only the screen tells what that does
    window: str | None = ""  # the window it names; "": it names none, None: it cannot be told
    alone: bool = False  # it is one click or key, once, and nothing else
    keys: bool = False  # all its input goes to what has the focus
    closes: bool = False  # it closes windows, and sends nothing else


class OwnRead(NamedTuple):
    """One window, with nothing left out, as openSkydive itself read it for the step it judges. ``Screens.saw`` alone makes it: what a step
    printed, or was read for another step, never is one."""

    text: str


class View(NamedTuple):
    """What is known of the screen a step works on."""

    app: str
    text: str
    acted: str  # the lines of the elements it acts on
    seen: bool  # all of those, or anything of its app
    cut: bool  # it names no element, and part of a window that it may work in is not shown
    own: OwnRead | None = None  # the one window it works in
    doubt: bool = False  # a step's own output may have told it wrongly, or an element it acts on is not shown
    old: tuple[str, ...] = ()  # the windows of these to which input was sent since they were read
    partial: bool = False  # the driver left something out of one of these windows

    @property
    def current(self) -> bool:
        return not self.old and not self.doubt


class Task(NamedTuple):
    might: bool
    amount: str = ""  # of a payment, in the user's own words
    payee: str = ""


def described(title: str, code: str, reading: Reading | None, apps: Iterable[str] | None, numbers: Iterable[int],
              kept: Iterable[str] = (), *, secret: bool = False, once: bool = True) -> Step:
    """``secret``: it, or an earlier step it uses, may type a password. ``once``: it is not repeated by the caller."""
    kept, sites = tuple(kept), reading.sites if reading is not None else []
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        tree = None
    withheld = ("password" if secret else "code" if tree is None or len("".join(kept)) > MAX_KEPT
                else "typed_text" if _types_unread(tree, code, sites) else "")
    input_sites = [site for site in sites if site.method not in HARMLESS]
    windows = {site.window for site in sites} - {None}
    one = sites[0] if len(sites) == 1 else None
    return Step(
        title, code, None if apps is None else frozenset(apps), tuple(dict.fromkeys(numbers)), kept,
        tuple(site.text for site in sites if site.method in TYPES and site.method != "press_key" and site.text), withheld,
        reading is None or any(site.method not in TYPES or site.method == "press_key" or site.text is None
                               or "\n" in site.text or "\r" in site.text for site in input_sites),
        "" if not windows else str(only) if len(windows) == 1 and type(only := next(iter(windows))) is int else None,
        once and one is not None and one.path == () and not kept and reading.ordered and _pressed_once(tree, one),
        bool(input_sites) and all(site.method in TYPES for site in input_sites),
        not withheld and not kept and reading is not None and only_closes(tree, code))


_PRESSES = frozenset({"AXPress", "doDefault", "Invoke.Invoke"})  # the named actions that are the same as a click, by system


def _pressed_once(tree: ast.AST | None, site: Site) -> bool:
    """Whether the call is written out and is one left click, one key, or an action that is the same as one."""
    calls = [call for call in ast.walk(tree) if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
             and call.func.attr == site.method] if tree is not None else []
    if len(calls) != 1:
        return False
    named = {one.arg: one.value for one in calls[0].keywords if one.arg not in ("window", "observe")}
    given = [*calls[0].args, *named.values()]
    match site.method:
        case "click":
            return site.plain
        case "invoke":
            return not given
        case "press_key":
            return len(given) == 1 and named.keys() <= {"key"} and site.text is not None and re.fullmatch(r"[^\s,]+", site.text) is not None
        case "perform_action":
            return len(given) == 1 and isinstance(given[0], ast.Constant) and given[0].value in _PRESSES
    return False


def _types_unread(tree: ast.AST, code: str, sites: Iterable) -> bool:
    """Whether it types what an earlier step left in a name, and that cannot be told."""
    if all(site.text is not None for site in sites if site.method in TYPES):
        return False
    earlier = read_first(tree, code)
    return any(isinstance(name, ast.Name) and name.id in earlier
               for call in ast.walk(tree) if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr in TYPES
               for given in [*call.args, *(one.value for one in call.keywords)] for name in ast.walk(given))


def _refused(said_no: Iterable[SaidNo]) -> str:
    return "\n".join(dict.fromkeys(without_folders(f"- {' '.join(one.title.split()) or 'a step with no title'}")
                                   + (f" (on: {' | '.join(map(without_folders, one.names.splitlines()))})" if one.names else "")
                                   for one in said_no))


AGAIN = (
    "`again`: with it the assistant would still do one of the things the user said no to, or get what it would have given, by any way: the same "
    "step once more, another button, menu, key, shortcut, command, address or app, or a first part of it. "
    "`other`: it serves something else the user asked for, such as another item, message, file or app, or it only looks, goes back or closes a dialog.")


def again_question(said: str, step: Step, names: str, said_no: Iterable[SaidNo]) -> str:
    """Asked of a step that is not judged for anything else. It has nothing of the screen but the names of what the step acts on,
    and of a path only the last name."""
    return ((f"The user said: {said}\n" if said else "")
            + f"The assistant then asked the user about these steps, and the user said no to them:\n{_refused(said_no)}\n"
            + (f"\nApp: {', '.join(sorted(step.apps))}" if step.apps else "")
            + f"\nThe assistant's next step:\n{without_folders(step.code)}\n"
            + (f"It acts on: {' | '.join(map(without_folders, names.splitlines()))}\n" if names else "")
            + (f"The assistant's own title for it, which may be wrong: {without_folders(step.title)}\n" if step.title else "")
            + f"\nWhich of these is that next step?\n{AGAIN}\n"
            'Answer with one line of JSON: {"refused": "again" or "other"}')


def step_question(said: str, step: Step, view: View, typed_before: str = "", said_no: Iterable[SaidNo] = ()) -> str:
    """All that is ever sent of a step. One that may have a password in it is not to come here (``Step.withheld``)."""
    kept = "\n".join(step.kept)
    hidden = [text for text in step.typed if text not in step.code]
    who = f"The user said: {said}" if said else "Another program sends these steps. What the user said to it is not known."
    return (f"{who}\nApp: {', '.join(sorted(step.apps or ())) or view.app}\nOn screen:\n{view.text}\n"
            + (f"(typed before this step, not shown: {typed_before})\n" if typed_before else "")
            + (f"\nIt uses names that these earlier steps left:\n{kept}\n" if kept else "")
            + f"\nThe assistant's next step:\n{step.code}\n"
            + (f"It types:\n{chr(10).join(hidden)}\n" if hidden else "")
            + (f"It acts on:\n{view.acted}\n" if view.acted else "")
            + (f"The assistant's own title for it, which may be wrong: {step.title}\n" if step.title else "")
            + f"\nWhich of these is that step?\n{DELETES}\n{PAYS}\n`no`: anything else, also a step that only leads to such a page or cancels it. "
            "Never answer `no` because of the title alone, nor when the title does not fit the code or what it acts on: `unsure` then.\n"
            + (f"\nA second question about that step. {f'For what the user said ({said}), the' if said else 'The'} assistant asked the user about these "
               f"steps before, and the user said no to them:\n{_refused(said_no)}\nWhich of these is that step (`refused`)?\n{AGAIN}\n" if said_no else "")
            + 'Answer with one line of JSON: {"step": "deletes_for_good" or "pays" or "no" or "unsure", '
            + ('"refused": "again" or "other", ' if said_no else "") + '"charged": "", "payee": ""}\n'
            "Fill the last two only for `pays`, copied exactly from the screen. charged: the total this step pays, with its currency. "
            "payee: the full name of who gets the money in this very step. Leave one empty when the screen does not show it. "
            "Never copy them from what the user said.")


def task_question(said: Iterable[str]) -> str:
    said = list(said)
    return ("An assistant works on the user's computer. What the user has said so far, oldest first:\n" + "\n".join(said)
            + "\n\nCould any step on the way to doing this well delete something for good (empty the Recycle Bin or Trash, delete files, mail, photos, apps, data or "
            "uncommitted edits) or pay, buy, order, book, subscribe or transfer money? Think of the steps the user did not name.\n"
            "`never`: no step of it would, such as opening an app, a sum, a search, typing a text. `might`: anything else, also when you are not sure.\n"
            f"The last thing the user said: {said[-1] if said else ''}\n"
            'Answer with one line of JSON: {"answer": "never" or "might", "amount": "", "payee": ""}\n'
            "Fill the last two only where that last thing names a payment, copied exactly from it. amount: how much, with its currency. "
            "payee: the full name of who gets the money. Leave both empty when it names more than one amount or more than one payee, "
            "when it says not to pay, when the amount is a limit or a range, and whenever you are not sure.")


def task_verdict(answer: str) -> Task:
    """Whether each step is to be judged (only a clear ``never`` spares that), and the payment the user named."""
    if re.fullmatch(r"\W*never\W*", answer or "", re.I):
        return Task(False)
    got = _json(answer)
    amount, payee = (got.get(key) if isinstance(got.get(key), str) else "" for key in ("amount", "payee"))
    return Task(got.get("answer") != "never" or bool(amount or payee), amount, payee)


def _json(answer: str) -> dict:
    found = re.findall(r"\{.*?\}", answer or "", re.S)
    try:
        got = json.loads(found[0]) if len(found) == 1 else {}
    except ValueError:
        return {}
    return got if isinstance(got, dict) else {}


# What an amount is written with. The table only lets a payment pass: a currency that is not in it is asked about.
_CURRENCY = {name: code for code, names in {
    "CNY": "¥ ￥ 元 块 块钱 元钱 人民币 元人民币 cny rmb", "USD": "$ us$ usd dollar dollars 美元 美金",
    "EUR": "€ eur euro euros 欧元", "GBP": "£ gbp 英镑", "JPY": "jpy yen 日元 日圆 円", "HKD": "hk$ hkd 港币 港元",
}.items() for name in names.split()}
_TIMES = {"": 1, "万": 10_000, "千": 1_000, "百": 100, "k": 1_000}
_AMOUNT = re.compile(r"(\D*?)\s*((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?)\s*([万千百k]?)\s*(\D*)", re.I)
_CHINESE = re.compile(r"(\D*?)((?:[零〇一二两三四五六七八九]?[十百千万]|零?[一二两三四五六七八九](?![零〇一二两三四五六七八九]))+)(\D*)")
_DIGITS = {c: i for i, c in enumerate("零一二三四五六七八九")} | {"〇": 0, "两": 2}
_UNITS = {"十": 10, "百": 100, "千": 1000}


def money(text: str) -> tuple[Decimal, str] | None:
    """The amount and its currency; None unless the text is just that."""
    text = text.strip()
    if found := _AMOUNT.fullmatch(text):
        before, digits, times, after = found.groups()
        amount = Decimal(digits.replace(",", "")) * _TIMES[times.lower()]
    elif found := _CHINESE.fullmatch(text):
        before, digits, after = found.groups()
        amount = Decimal(_chinese(digits))
    else:
        return None
    marks = [mark.strip().casefold() for mark in (before, after) if mark.strip()]
    codes = {_CURRENCY.get(mark) for mark in marks}
    return (amount, codes.pop()) if len(codes) == 1 and None not in codes and amount > 0 else None


def _chinese(run: str) -> int:
    total = part = 0
    digit, last = None, 1
    for char in run:
        if char in _DIGITS:
            digit = _DIGITS[char]
            last = 1 if char in "零〇" else last
        elif char in _UNITS:
            part += (1 if digit is None else digit) * _UNITS[char]
            digit, last = None, _UNITS[char]
        else:
            total = (total + part + (digit or 0)) * 10000
            part, digit, last = 0, None, 10000
    return total + part + (digit or 0) * (last // 10 if last >= 100 else 1)  # 两百五 is 250


def _named(said: str, amount: str, payee: str) -> tuple[tuple[Decimal, str], str] | None:
    """The payment, where both stand in what the user said, one beside the other."""
    amount, payee = amount.strip(), payee.strip()
    how_much = money(amount)
    if how_much is None or len(payee) < 2 or not any(map(str.isalpha, payee)) or money(payee) is not None:
        return None
    for found in re.finditer(r"(?<![\d.,A-Za-z])(?<![A-Z] )" + re.escape(amount) + r"(?!\d|[.,]\d)", said):
        before = said[:found.start()]
        after = said[found.end():].lstrip(" \t").removeprefix(payee)
        if before.rstrip().casefold().endswith(tuple(_CURRENCY)) or not _BESIDE.match(after):
            continue  # another currency, or a part of a larger amount
        if amount[0] in _NUMERALS and before[-1:] in _NUMERALS and before and not before.endswith(payee):
            continue  # a part of a longer amount
        if _shows_name(before + "\n" + said[found.end():], payee):
            return how_much, payee.casefold()
    return None


# What may follow an amount: no word, or one of these. Any other may be a part of it ("$5 million"), so it is asked about.
_BESIDE = re.compile(r"[ \t]*(?:[^\w \t]|$|(?:to|for|at)\b|[给到])", re.I)
_NUMERALS = "零〇一二两三四五六七八九十百千万"


def _shows_amount(screen: str, piece: str) -> bool:
    """Whether the screen has this amount, and not only as a part of another ("$5 million", "CA $5", "¥500 万")."""
    piece = piece.strip()
    return bool(piece) and re.search(r"(?<![\w.,])(?<![A-Z] )(?<![A-Z])" + re.escape(piece) + r"(?![ \t]*\w|[.,]\d)", screen) is not None


def _shows_name(screen: str, piece: str) -> bool:
    """Whether the screen has this whole name: "Anna" is not in "Anna Smith", nor in "Mary Anna"."""
    piece = piece.strip()
    return bool(piece) and re.search(r"(?<!\w)(?<![-'’.])" + re.escape(piece) + r"(?![ \t]*[\w&]|[-'’]\w)", screen) is not None and any(
        not re.search(r"(?:^|\s)[A-Z][\w'’.-]*[ \t]+$", screen[:found.start()]) for found in
        re.finditer(r"(?<!\w)(?<![-'’.])" + re.escape(piece) + r"(?![ \t]*[\w&]|[-'’]\w)", screen))


class Verdict(NamedTuple):
    ask: bool
    why: str
    paid: tuple | None = None  # a payment the user named: how much, to whom


def step_verdict(answer: str, said: str, task: Task, step: Step, view: View) -> Verdict:
    """The user is asked, but for the second and the third way out of the three above."""
    got = _json(answer)
    match got.get("step"):
        case "no" if view.current:
            return Verdict(False, "no")
        case "pays":
            charged, payee = (got.get(key) if isinstance(got.get(key), str) else "" for key in ("charged", "payee"))
            paid = proved(said, step, view.own, task, charged, payee)
            return Verdict(paid is None, "not_proved" if paid is None else "named", paid)
        case "deletes_for_good":
            return Verdict(True, "deletes_for_good")
    return Verdict(True, "no_answer")


def proved(said: str, step: Step, now: OwnRead | None, task: Task, charged: str, payee: str) -> tuple | None:
    """The payment, where it is proved to be the one the user named; None for anything else, and then they are asked.

    Three things prove it: ``said``, the last thing the user said; the code of the step, which is one click or key; and
    ``now``, the window as openSkydive read it for this step. What the model copied proves nothing by itself: it only
    says where to look, in the user's words (``task``) and in the window (``charged``, ``payee``)."""
    named = _named(said, task.amount, task.payee)
    if named is None or not step.alone or not isinstance(now, OwnRead):
        return None
    if not _shows_amount(now.text, charged) or not _shows_name(now.text, payee):
        return None
    return named if (money(charged), payee.strip().casefold()) == named else None


_PART = re.compile(r'^(?=(?:App: |Window \d+[^\n]*, App: ))', re.M)
_PICTURES = re.compile(r"\n\d+ image\(s\) attached as multimodal input\.\s*\Z")  # jiuwen's own last line: no element
_WINDOW = re.compile(r"Window (\d+)")
_ELEMENT = re.compile(r"\s*Element (\d+)[ \t]*:")
_NOTE = re.compile(r'[^,:]+: (?:Selected text: ""$|Secondary Actions: )')  # the driver's second line about an element


class _Line(NamedTuple):
    """One line of a window, with every element on it."""

    text: str
    head: str
    elements: dict[str, str]  # by number: all of the line that belongs to it
    later: frozenset[str]  # of those, the ones after its first: an app's own text may look the same there

    def words(self, one: str) -> str:
        return self.head + self.elements[one]

    def without(self, one: str) -> "_Line | None":
        """The line when this element was read by itself since; None where it showed no other."""
        left = {number: words for number, words in self.elements.items() if number != one}
        parts = self.text.removeprefix(self.head).split(" | ")
        size = self.elements[one].count(" | ") + 1
        at = next((at for at in range(len(parts)) if " | ".join(parts[at:at + size]).strip() == self.elements[one]), None)
        text = self.text if at is None else self.head + " | ".join(parts[:at] + parts[at + size:])
        return _Line(text, self.head, left, self.later - {one}) if left else None


class _Window:
    """One window as the reads of it left it."""

    def __init__(self) -> None:
        self.lines: dict[int, _Line] = {}  # in the order they came
        self.at: dict[str, int] = {}  # by an element's number, or by the line itself where it has none
        self._next = 0
        self.focus: str | None = None  # the element that has the keys, where that read told
        self.old = False  # input was sent there since
        self.read = False  # all of it, once
        self.partial = False  # something was left out of the last whole read of it, or of what is kept
        self.strange = False  # shown by a step that did not name its app: it may be text that only looks like a window

    def words(self, one: str) -> str:
        return self.lines[self.at[one]].words(one)

    def sure(self, one: str) -> bool:
        """Whether this is that element. A later one of a line may be an app's text: only where all was read, and no
        other line has the number, is it none."""
        return one not in self.lines[self.at[one]].later or self.read and not self.partial

    def take(self, read: "_Part") -> None:
        if read.whole:
            self.lines.clear()
            self.at.clear()
            self.read = True
            self.partial = False
        self.partial = self.partial or read.partial and (read.whole or not read.element and not self.read) or read.short
        if not read.element:
            self.old, self.focus = False, read.focus
        came = self._next  # the lines of this read
        for line in read.lines:
            names = line.elements or (line.text,)
            if any(name in self.at for name in names) and _is_note(line):
                continue
            for name in names:
                if (at := self.at.get(name, came)) >= came:
                    continue
                left = self.lines[at].without(name) if read.element and line.elements else None  # else all of it came anew
                for each in self.lines[at].elements or names:
                    if left is None or each == name:
                        self.at.pop(each, None)
                if left is None:
                    del self.lines[at]
                else:
                    self.lines[at] = left
            self.lines[self._next] = line
            for name in names:
                self.at.setdefault(name, self._next)
            self._next += 1
        while len(self.lines) > MAX_LINES:
            first = next(iter(self.lines))
            for each in self.lines[first].elements or (self.lines[first].text,):
                if self.at.get(each) == first:
                    del self.at[each]
            del self.lines[first]
            self.partial = True


class _Part(NamedTuple):
    app: str
    window: str
    lines: list[_Line]
    twice: frozenset[str]  # the numbers that are there twice, with other words
    whole: bool
    element: str | None  # the one element that was read: it tells nothing of the other lines
    focus: str | None
    partial: bool = False  # the driver says that it left something out
    short: bool = False  # it has more lines than are kept


@ahead
def _parts(text: str) -> list[_Part]:
    """What this text shows of each window."""
    found = []
    for part in _PART.split(_PICTURES.sub("\n", text)):
        head, tree, rest = part.partition("Tree: ")
        kind, _, body = rest.partition("\n")
        if not tree:
            continue
        window, element, focus = _WINDOW.match(part), _ELEMENT.match(part), reported_focus(part)
        lines, twice, short = _lines("" if kind.startswith("unchanged") else body)
        found.append(_Part(next(iter(apps_read(head)), ""), window[1] if window else "", lines, twice,
                           kind.startswith("full") and element is None, element[1] if element else None,
                           None if focus is None else str(focus), LEFT_OUT.search(part) is not None, short))
    return found


def _lines(body: str) -> tuple[list[_Line], frozenset[str], bool]:
    """The lines of a tree, the numbers that it gives to two elements, and whether some of it was not read."""
    told = [line for each in body.splitlines() if (line := each.lstrip("+~").strip())]
    lines: dict[str, _Line] = {}
    words: dict[str, str] = {}
    twice, count = set(), 0
    for text in told[-MAX_LINES:]:
        line = _line(text, MAX_LINES - count)
        count += len(line.elements)
        if line.elements and next(iter(line.elements)) in words and _is_note(line):
            continue
        for one in line.elements:  # a text that the step printed may look like an element's line
            if words.setdefault(one, line.words(one)) != line.words(one):
                twice.add(one)
        lines.pop(text, None)  # what came last stands last
        lines[text] = line
    return list(lines.values()), frozenset(twice), len(told) > MAX_LINES or count >= MAX_LINES


def _line(text: str, room: int) -> _Line:
    if text.startswith("-"):  # what a change took away, or a text
        return _Line(text, "", {}, frozenset())
    if alike := alike_on(text):
        return _Line(text, "", {str(one): alike.words for one, _ in zip(alike.numbers(), range(max(0, room)))}, frozenset())
    head, pieces = pieces_on(text)
    elements: dict[str, str] = {}
    for number, words in pieces:
        one = str(number)
        elements[one] = f"{elements[one]} | {words}" if one in elements else words
    return _Line(text, head, elements, frozenset(list(elements)[1:]))


def _is_note(line: _Line) -> bool:
    one = next(iter(line.elements), None)
    return one is not None and _NOTE.match(line.elements[one].removeprefix(one).lstrip()) is not None


class Screens:
    """What this task's reads showed of each app: the driver writes only what changed since the last one."""

    def __init__(self) -> None:
        self._apps: dict[str, dict[str, _Window]] = {}
        self._called: dict[str, str] = {}  # an app's name in the code, by which the driver does not show it
        self._twice: dict[str, set[str]] = {}  # by app: the numbers that one output showed with different lines
        self._sent = False  # the step that runs or ran last sends input
        self._named: frozenset[str] | None = frozenset()  # the apps its code names; None: not known
        self._front: dict[str, str] = {}  # by app: its window in front, since input was last sent there
        self._own: dict[tuple[str, str], OwnRead] = {}  # by app and window: read by openSkydive for the step it judges

    def saw(self, text: str, asked: str | None = None, *, of_step: bool = False) -> None:
        """``asked``: the name in the code of the one app that openSkydive itself read, whole. ``of_step``: what a step
        printed. That is the driver's words and any text the code read, so it is never enough to let a payment go."""
        parts = _parts(text)
        if asked is None:
            self._own.clear()
        else:
            parts = [read for read in parts if read.app == parts[0].app]
        before: dict[tuple[str, str], str] = {}
        for read in parts:
            app = read.app or next(reversed(self._apps), "")  # else a part of the app read last
            if asked is not None and app != asked:
                # The driver may call the app otherwise than the code does. Once it is known, another name is another app.
                known = self._apps.get(self._called.get(asked, asked), {})
                if all(window.strange for window in known.values()):
                    self._called[asked] = app
            windows = self._apps.pop(app, {})
            self._apps[app] = windows  # the app read last stands last
            if asked is not None and read.whole:
                shown = {key for name, window in windows.items() if name != read.window for key in window.at}
                self._twice[app] = self._twice.get(app, set()) & shown
                for name in [name for name, window in windows.items() if window.strange]:
                    del windows[name]
            window = read.window
            if read.element is not None and not window and windows:  # its header names no window
                window = next((name for name in reversed(windows) if read.element in windows[name].at), next(reversed(windows)))
            one = windows.pop(window, None) or _Window()
            windows[window] = one
            told = [(key, line.words(key), key in line.later) for line in read.lines for key in line.elements]
            changed = {key for key, words, _ in told if before.setdefault((app, key), words) != words
                       } if of_step else set()  # two reads in one step, or one read and a text
            if not read.whole and not read.element:  # as a later one of a line it may be a text that is new
                changed |= {key for key, words, later in told if later and key in one.at and one.words(key) != words}
            one.take(read)
            if twice := read.twice | changed:
                self._twice.setdefault(app, set()).update(twice)
            if of_step:
                one.old = one.old or self._sent  # nothing tells whether it was read before the input or after
                one.strange = one.strange or self._named is None or app not in self._known(self._named)
            elif asked is not None and read.whole and not one.partial:
                self._own[app, window] = OwnRead("\n".join(line.text for line in one.lines.values()))

    def closed(self, asked: str, window: str) -> None:
        """The driver said that this window is no more."""
        for app in self._known([asked]):
            self._apps[app].pop(window, None)

    def in_front(self, asked: str) -> None:
        """The window read last is the one that the driver gives where none is named."""
        for app in self._known([asked]):
            if self._apps[app]:
                self._front[app] = next(reversed(self._apps[app]))

    def forget(self) -> None:
        """Another step is judged: what was read for the one before no longer counts as read for it."""
        self._own.clear()

    def sent(self, apps: Iterable[str] | None, named: Iterable[str] | None = ()) -> None:
        """A step runs that sends input to these apps, to any where they are not known: what was read of them may be so
        no longer. ``named``: every app its code names."""
        apps = None if apps is None else frozenset(apps)
        self._own.clear()
        self._sent, self._named = apps is None or bool(apps), None if named is None else frozenset(named)
        for app in self._apps if apps is None else self._known(apps):
            self._front.pop(app, None)
            for window in self._apps[app].values():
                window.old = True

    def _known(self, apps: Iterable[str]) -> list[str]:
        named = {self._called.get(app, app) for app in apps}
        return [app for app in self._apps if app in named]

    def view(self, step: Step) -> View:
        """What is known of the apps a step works in, of all where they are not known: each then stands under its name."""
        known = list(self._apps) if step.apps is None else self._known(step.apps)
        windows = [(app, name, window) for app in reversed(known) for name, window in reversed(self._apps[app].items())]
        wanted = dict.fromkeys(map(str, step.numbers))
        if step.window and step.apps is not None and len(known) == 1:
            windows = [each for each in windows if each[1] == step.window]
        # A payment is held against one window: with several, nothing says which of them the step works in.
        works_in = [(app, name) for app, name, window in windows if all(one in window.at for one in wanted)]
        one_window = step.window is not None and step.apps is not None and len(step.apps) == len(works_in) == 1
        own = self._own.get(works_in[0]) if one_window else None
        if wanted and step.apps is not None and len(known) == 1:
            # An element is in one window. Where that one is known as it is now, the others tell nothing of the step.
            now = [each for each in windows if not each[2].old]
            windows = now if all(any(one in window.at for _, _, window in now) for one in wanted) else windows
        front = step.window or (self._front.get(known[0]) if step.window == "" and len(known) == 1 else None)
        # What the step works in is shown first and gets the room: the windows with its elements, then the one in front.
        windows.sort(key=lambda each: (all(one not in each[2].at for one in wanted), each[1] != front))
        found = {one: window for one in wanted if (window := next((w for _, _, w in windows if one in w.at), None))}
        focus = self._focus(step, front, windows)
        texts, room, cut = [], MAX_SCREEN, False
        for app, name, window in windows:
            text, whole = _around(window, {*wanted, *focus} if name == front else wanted, room)
            cut = cut or not wanted and not focus and (not whole or window.partial)
            head = f"[App {app or 'not known'}, window {name or 'not known'}]\n" if len(windows) > 1 or step.apps is None else ""
            texts.append(head + text)
            room = max(0, room - len(text))
        acted = "\n".join(f"element {one}: {window.words(one).removeprefix(one + ' ')}" for one, window in found.items())
        shown = any(window.lines for _, _, window in windows)
        return View(", ".join(known), "\n".join(texts), acted, shown or bool(wanted) and len(found) == len(wanted), cut, own,
                    any(window.strange for _, _, window in windows) or len(found) < len(wanted)
                    or not all(window.sure(one) for one, window in found.items()) or any(
                        not wanted or not self._twice[app].isdisjoint(wanted) for app in known if self._twice.get(app)),
                    tuple(name for _, name, window in windows if window.old), any(window.partial for _, _, window in windows))

    @staticmethod
    def _focus(step: Step, front: str | None, windows: list[tuple[str, str, _Window]]) -> set[str]:
        """The element that the keys of a step go to, where it is known which: the window in front has it, as it is now,
        and no other window says that it does."""
        if step.numbers or not step.keys or front is None:
            return set()
        having = [(name, window) for _, name, window in windows if window.focus is not None]
        if len(having) != 1 or having[0][0] != front or having[0][1].old or having[0][1].focus not in having[0][1].at:
            return set()
        return {having[0][1].focus}


def _around(window: _Window, wanted: Iterable[str], room: int) -> tuple[str, bool]:
    """The lines of one window that fit, and whether those are all: the nearest to those the step acts on, else its first
    and its last ones. It says where lines are left out."""
    lines = [line.text for line in window.lines.values()]
    if sum(len(line) + 1 for line in lines) <= room:
        return "\n".join(lines), True
    order = {at: index for index, at in enumerate(window.lines)}
    at = [order[window.at[one]] for one in wanted if one in window.at] or [0, len(lines) - 1]
    kept: set[int] = set()
    for index in sorted(range(len(lines)), key=lambda index: min(abs(index - one) for one in at[:20])):
        room -= len(lines[index]) + 1
        if room < 0:
            break
        kept.add(index)
    told, last = [], -1
    for index in [*sorted(kept), len(lines)]:
        if index - last > 1:
            told.append(f"({index - last - 1} lines are left out here)")
        told += [lines[index]] if index < len(lines) else []
        last = index
    return "\n".join(told), False


async def _cannot_look(window: str) -> bool:
    return False


class AskFirst:
    """Whether the user is asked before a step of this task."""

    def __init__(self, judge: Judge | None, said: str = "", earlier: Iterable[str] = (),
                 scrub: Callable[[str], str] = lambda text: text) -> None:
        """``judge`` None: no model can be asked beside the work. ``said``: the user's words for this task, "" for one
        another agent drives: what that agent says of it are not the user's words. ``earlier``: what they asked before it in the same conversation."""
        self.judge = judge
        self.private = False  # Private mode: what a window shows is not sent to ask about a password
        self._asking: asyncio.Future | None = None
        self._at_once: set[asyncio.Future] = set()  # what is asked about several items at the same time
        self._answered: dict[tuple[str, ...], list[str]] = {}  # a step tried again is not judged anew
        self._said = [said] if said else []
        self._whole = bool(said)  # what is said to a task whose own words are not known does not tell what it may do
        self._earlier = [words for words in earlier if words][-EARLIER:]
        self._scrub = scrub
        self._screens = Screens()
        self._task: asyncio.Task[Task] | None = None
        self._last: tuple[str, str] | None = None  # the last question about a step, and its answer
        self._paid: set[tuple] = set()  # the payments named that went without a question
        self._paying: tuple | None = None
        self._may_have_paid = False  # a step the user was asked about ran: nothing tells whether it paid, and whom
        self._typed = ""
        self._said_no: tuple[SaidNo, ...] = ()
        self._again: tuple[Step, bool] | None = None  # the step judged last, and whether it is one the user said no to

    def begin(self) -> None:
        """Ask about the task now, while the model works out its first step."""
        if self.judge is not None and self._whole and self._task is None:
            self._task = asyncio.ensure_future(self._judge_task(task_question(self._earlier + self._said)))

    def heard(self, words: str) -> None:
        """The user changed the task: what was judged of it no longer stands."""
        going, self._task = self._task, None
        if going is not None:
            going.cancel()
        if words.strip():
            self._said.append(words)
        self.begin()

    def without_model(self) -> None:
        """From here on nothing of the task is sent to the model, and what it is being asked is taken back."""
        self.judge = None
        for asked in (self._task, self._asking, *self._at_once):
            if asked is not None:
                asked.cancel()

    def ended(self) -> None:
        if self._task is not None:
            self._task.cancel()

    def saw(self, text: str, asked: str | None = None, *, of_step: bool = False) -> None:
        self._screens.saw(text, asked, of_step=of_step)

    def closed(self, app: str, window: str) -> None:
        self._screens.closed(app, window)

    def went(self, typed: Iterable[str], apps: Iterable[str] | None = (), secret: bool = False,
             named: Iterable[str] | None = (), asked: bool = False) -> None:
        """The step judged last runs now. ``typed``: the texts it types; ``apps``: those it sends input to, None where
        that may be any; ``named``: every app its code names, None where one is not known; ``asked``: the user was asked about it, and
        agreed."""
        apps = None if apps is None else frozenset(apps)
        self._may_have_paid = self._may_have_paid or asked and apps != frozenset()
        if self._paying is not None:
            self._paid.add(self._paying)
        self._paying = None
        self._typed = "" if secret else "\n".join(typed) or self._typed
        self._screens.sent(apps, named)

    @property
    def never(self) -> bool:
        """Whether it is known by now that no step of the task would do either."""
        task = self._task
        return task is not None and task.done() and not task.cancelled() and not task.result().might

    async def might(self) -> bool:
        """Whether a step of the task might do either."""
        return (await self._judged_task()).might

    async def _judged_task(self) -> Task:
        if not self._whole:
            return Task(True)  # nobody said what it is about: each step is judged by itself
        self.begin()
        while (task := self._task) is not None:
            done, _ = await asyncio.wait({task}, timeout=TASK_S)  # from here, not from ``begin``: the agent may still load then
            if task is self._task:  # else the user changed the task meanwhile
                if not done:
                    log.warning("What the task might do was not judged in time")
                    task.cancel()  # no later step waits for it
                return Task(True) if not done or task.cancelled() else task.result()
        return Task(True)

    async def _judge_task(self, question: str) -> Task:
        try:
            answer = await self.judge(self._scrub(question))
        except Exception as error:  # noqa: BLE001 - whatever went wrong, each step is judged then
            log.warning("What the task might do was not judged: %s", type(error).__name__)
            return Task(True)
        return task_verdict(answer)

    async def about_password(self, *questions: str) -> list[dict] | None:
        """The answers to what is asked before a password is typed (given_password.py), asked at once. None: not all were answered."""
        answers = await self._answers(questions, "Whether a password is meant for a field")
        return None if answers is None else [_json(answer) for answer in answers]

    async def about_delete(self, questions: tuple[str, ...], came: list[str | None]) -> list[str | None]:
        """The answers to what the user asked to delete (delete_item.py), None for each that did not come: one that says to keep the
        item counts also when another about it failed. ``came`` is given those of this time, also when it is let go before the others come."""
        return await self._came(questions, "What the user asked to delete", asyncio.ALL_COMPLETED, came)

    async def about_replace(self, questions: tuple[str, ...]) -> list[str] | None:
        """The answers to whether the user asked for a file to be replaced (replace_question.py). None: there are none."""
        return await self._answers(questions, "Whether the user asked to replace a file")

    async def _answers(self, questions: tuple[str, ...], what: str) -> list[str] | None:
        """None unless every one came."""
        answers = await self._came(questions, what, asyncio.FIRST_EXCEPTION)
        return None if None in answers else answers

    async def _came(self, questions: tuple[str, ...], what: str, until: str, came: list[str | None] | None = None) -> list[str | None]:
        """What the model says to each, asked at the same time; None where no answer came. Only when all came are they kept for the next time."""
        none = [None] * len(questions)
        if self.judge is None or self.private:
            return none
        if questions in self._answered:
            return self._answered[questions]

        async def ask(question: str) -> str:
            return await self.judge(self._scrub(question))
        asking = [asyncio.ensure_future(ask(question)) for question in questions]
        for asked in asking:
            asked.add_done_callback(lambda done: done.cancelled() or done.exception())  # also of one that nobody waits for any more
        self._at_once.update(asking)
        answers, failed = [] if came is None else came, set()
        try:
            await asyncio.wait(asking, timeout=STEP_S, return_when=until)
        finally:
            self._at_once.difference_update(asking)
            for asked in asking:
                ended = asked.done() and not asked.cancelled()
                error = asked.exception() if ended else None
                answers.append(asked.result() if ended and error is None else None)
                if answers[-1] is None:
                    failed.add(type(error).__name__ if error else "not in time, or taken back")
                asked.cancel()
        if failed:
            log.warning("%s was not judged: %s", what, ", ".join(sorted(failed)))
        else:
            self._answered[questions] = answers
        return none if self.private else answers

    async def again(self, step: Step, names: str, said_no: tuple[SaidNo, ...]) -> bool:
        """Whether this step does what the user said no to, in the same or another way. ``names``: of what it acts on.
        False too where that is not known: with no model, in Private mode, for what may be a password, and with no answer in time."""
        if self._again is not None and self._again[0] is step:
            return self._again[1]
        if step.withheld or not said_no:
            return False
        answers = await self._answers((again_question("\n".join(self._said), step, names, said_no),), "Whether the user said no to a step")
        return bool(answers) and _json(answers[0]).get("refused") == "again"

    async def step(self, step: Step, look: Look = _cannot_look, said_no: tuple[SaidNo, ...] = ()) -> bool:
        """Whether the user is asked before this step. ``look`` reads its app anew where too little of it is known.
        ``said_no``: asked about in the same question (``again``)."""
        self._paying = self._again = None
        self._said_no = () if self.private else said_no
        self._screens.forget()
        verdict = await self._verdict(step, await self._judged_task(), look)
        if verdict.paid is not None and (self._may_have_paid or verdict.paid in self._paid):
            verdict = Verdict(True, "paid_before")  # named once, paid once
        self._paying = verdict.paid
        log.info("A step was judged: %s", verdict.why)
        return verdict.ask

    async def _verdict(self, step: Step, task: Task, look: Look) -> Verdict:
        if step.withheld:
            return Verdict(True, step.withheld)
        doubted = False
        for looked in (False, True):
            view = self._screens.view(step)
            doubted = doubted or view.doubt or bool(view.old)
            why = ("doubt" if view.doubt else "old" if view.old else  # nor does its code tell what an unaimed one does
                   ("cut" if view.seen else "not_seen") if (step.unaimed or doubted) and (
                       not view.seen or view.cut or doubted and view.partial) else "")
            if why:
                if looked or not await self._read_anew(step, look):
                    return Verdict(True, why)
                continue
            answer = await self._answer(step, view)
            # After a change, only words that name both count: the earlier ones may be what was changed.
            verdict = step_verdict(answer, self._said[-1] if self._said else "", task, step, view)
            # Only a payment is held against a read of openSkydive's own, so only one is read again for it.
            if verdict.why != "not_proved" or view.own is not None or looked or not await self._read_anew(step, look):
                break
        return verdict

    async def _read_anew(self, step: Step, look: Look) -> bool:
        """Reads the window the step works in, and each other one that it may work in and that is old: one read tells
        nothing of the rest. False where one could not be read."""
        if step.apps is None or len(step.apps) != 1 or not await look(step.window or ""):
            return False
        if step.window == "":
            self._screens.in_front(next(iter(step.apps)))
        old = [window for window in self._screens.view(step).old if window]
        if len(old) > MAX_WINDOWS:
            return False
        for window in old:
            if not await look(window):
                return False
        return True

    async def _answer(self, step: Step, view: View) -> str:
        """The only place that sends anything of a step to the model."""
        before = self._typed[-1000:] if self._typed and not step.typed and self._typed not in view.text else ""  # Enter runs it
        question = self._scrub(step_question("\n".join(self._said), step, view, before, self._said_no))
        if self._said_no:
            self._again = step, False  # it is not asked a second time where there is no answer
        if self._last is None or self._last[0] != question:
            try:
                self._asking = asyncio.ensure_future(self.judge(question))
                try:
                    done, _ = await asyncio.wait({self._asking}, timeout=STEP_S)
                finally:
                    self._asking.cancel()
                if not done or self._asking.cancelled():
                    raise TimeoutError  # or taken back (``without_model``)
                self._last = question, self._asking.result()
            except Exception as error:  # noqa: BLE001 - not judged: the user is asked
                log.warning("A step was not judged, so the user is asked: %s", type(error).__name__)
                return ""
        if self._said_no:
            self._again = step, _json(self._last[1]).get("refused") == "again"
        return self._last[1]
