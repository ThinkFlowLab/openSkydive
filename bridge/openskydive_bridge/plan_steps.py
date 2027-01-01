"""The steps of ``run_plan``: what the model may write, how each is checked against the app's tree, and its code.

A plan is a few steps in one app, each with a check that runs without the model. Every step
becomes a short piece of computer-use SDK code that reaches the app only through
``computer.app(<the app>)`` and its elements: the driver's object input, which works with the
app in the background and never moves the user's pointer or takes the foreground. Nothing here
writes ``computer.click`` or other desktop-wide input. The code is what the bridge's gate is
asked about and what the driver runs, so a step is checked exactly as a ``computer_use`` call is.

The element rules come from PR #6's planner (the label beside each number, the check a toggle
needs, password fields); the label comparison is its ``labels_match`` with the states and roles
the tree writes beside a name.
"""

import json
import os
import math
import re
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from functools import wraps
from itertools import islice
from typing import TypeVar

from .app_selector import DESCRIPTION as APP_DESCRIPTION
from .app_selector import MAX_CANDIDATES, Selector, candidates, selector
from .chords import MAY_OPEN, SAFE_CHORDS, is_typing, normalize_chord, risky_chord
from .element_labels import MAX_ELEMENTS, NOT_READ, numbers_with, text_inside, tree_labels
from .element_sets import TooMuch
from .gate import _ROLES, risky_element, risky_words
from .read_ahead import while_wanted
from .tree_lines import Element, alike_on, by_themselves_on, elements_on, words_on

TOOL = "run_plan"
KINDS = ("click", "double_click", "type", "key", "scroll", "wait")
EXPECT_KINDS = ("tree_text", "screen_change", "region_change", "none")
DIRECTIONS = ("up", "down", "left", "right")
MAX_STEPS = 24
MAX_WAIT = 10.0
# The most characters one type step may type. A step that sends input is cut at code_loop.INPUT_CALL_LIMIT (15 s), and
# a cut step has typed only part of its text; 200 characters leave 75 ms a character. Not measured on a desktop: the
# driver's typing speed per system is not known here (review of #159, N2).
MAX_TYPE_CHARS = 200
MAX_PASTE_CHARS = 4000  # text of several lines, which goes in at once


def type_length(text: str) -> int:
    """How long a type step's text is against MAX_TYPE_CHARS: in UTF-16 units, so an emoji or another character outside
    the Basic Multilingual Plane counts as two, as a driver that sends one key event per UTF-16 unit types it."""
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def _most_chars(text: str) -> int:
    return MAX_PASTE_CHARS if breaks_a_line(text) else MAX_TYPE_CHARS


def has_lone_surrogate(text: str) -> bool:
    """Whether the text holds half of a UTF-16 pair on its own (JSON "\\ud800"): no character, nothing to type."""
    return any(0xD800 <= ord(c) <= 0xDFFF for c in text)


LONE_SURROGATE = "type text holds a lone UTF-16 surrogate (half of an emoji's pair), which is no character"


def too_long(number: int, text: str) -> str:
    return (f"step {number} types {type_length(text)} characters, more than one step may type ({_most_chars(text)}): "
            "split it into several type steps, in order")
MAX_PAGES = 10.0
_BREAKS = re.compile(r"[\r\n]")


def breaks_a_line(text: str | None) -> bool:
    """Whether this text has several lines. It is pasted: the driver's type_text loses line breaks in Notepad."""
    return _BREAKS.search(text or "") is not None


def text_rule(platform: str) -> str:
    """What a type step's text may hold, for the model. Several lines in one step were tried on Windows only."""
    line = f"one line of text, at most {MAX_TYPE_CHARS} characters (more in several type steps)"
    if platform != "win32":
        return line
    return (f"{line}; or text of several lines with its line breaks and no tabs, at most {MAX_PASTE_CHARS} characters, "
            "which is pasted: check it with screen_change")

STEP_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["kind", "title", "expect"],
    "properties": {
        "kind": {"type": "string", "enum": list(KINDS)},
        "title": {"type": "string", "description": "A few words for the user, e.g. 'Press 7'."},
        "element": {"type": "integer", "description": "Element number from the app's tree, with `label`."},
        "label": {"type": "string", "description": "The words after that number in the tree."},
        "window": {"type": "integer", "description": "type or key without `element`: the number of the window in the "
                                                     "app's tree that has the focus, as in 'Window 0'."},
        "at": {
            "type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2,
            "description": "Instead of `element`: a point in the app's latest screenshot, in its pixels.",
        },
        "text": {"type": "string", "description": f"type: {text_rule(sys.platform)}. "
                                                   "key: a key or chord such as 'cmd+a'."},
        "direction": {"type": "string", "enum": list(DIRECTIONS)},
        "pages": {"type": "number", "description": f"scroll: pages, at most {MAX_PAGES:g}; default 1."},
        "seconds": {"type": "number", "description": f"wait: seconds, at most {MAX_WAIT:g}."},
        "risky": {"type": "boolean", "description": "True if it sends, submits, deletes, pays or is hard to undo. In a terminal or a "
                                                    "box that runs commands always give it: true if the command changes or "
                                                    "deletes something that is hard to undo, false if not."},
        "expect": {
            "type": "object",
            "additionalProperties": False,
            "required": ["kind"],
            "properties": {
                "kind": {"type": "string", "enum": list(EXPECT_KINDS),
                         "description": "Keys of a keypad, Clear included: none, and tree_text with the result on the last one."},
                "text": {"type": "string", "description": "tree_text: exact text the tree will then contain."},
            },
        },
    },
}

TOOL_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["app", "steps"],
    "properties": {
        "app": {"type": "string", "description": APP_DESCRIPTION},
        "steps": {"type": "array", "items": STEP_SCHEMA, "minItems": 1, "maxItems": MAX_STEPS},
        "done": {"type": "boolean", "description": "True if the last step's tree_text check proves the task done."},
        "summary": {"type": "string", "description": "With done: one sentence for the user."},
    },
}

TOOL_DESCRIPTION = (
    "Use this instead of a computer_use code block whenever you can already write two or more steps in one "
    "app (keys of a keypad, fields of a form, a row of checkboxes), from its tree or its latest screenshot "
    "(`at` points). Carries them out in order, each checked right after it (on the app's tree, or the pixels "
    "around an `at` point); no model turn in between. Stops at the first step that fails its check or is refused; "
    "the user is asked before a step marked risky, "
    "and reports which steps ran. The app keeps working in the background."
)

PROMPT_SECTION = f"""

## run_plan: several checked steps in one call

Besides computer_use you have `run_plan`, a tool of its own (call it directly, never inside computer_use code). Once you have read an app's tree or its screenshot, give every
step you can already predict from it (pressing keys of a keypad, filling the fields of a form, ticking a
row of checkboxes, a sequence of buttons or points) as one `run_plan` call, rather than one computer_use
call per step or the same steps batched in one computer_use code block: run_plan checks each step without
a model turn. Where the tree does not show the targets (a page drawn in a canvas), place the steps with
`at` and check them with `region_change`. Stop the plan where the screen will change in a way you cannot
predict (a page loads, a menu or dialog opens, a list scrolls).

- `app` is the exact selector you passed to computer.app(...); element numbers are that App's.
- `steps` has at most {MAX_STEPS} steps; a longer plan is refused and none of it runs.
- Each step: `kind` ({", ".join(KINDS)}), `title`, and its place: `element` with `label` (the words
  after the number in the tree), or `at`, a point in the app's latest screenshot.
- `expect` is checked right after the step: `tree_text` with `text` (the tree will then contain
  exactly this text: a display value, a field's new value, a checkbox's new state; write enough of the
  line, as the tree writes it, that it cannot match something already there: for a display line
  `4 text 84`, write `text 84`, not `84` (marks such as U+200E around values are ignored); it holds
  only if the text shows more often than before the step), `screen_change`
  (the app's tree changes), `region_change` (the pixels around the step's `at` change; only for a click,
  double_click or scroll at a point, for what the tree does not show) or `none`. A click on a checkbox,
  switch or radio button needs `tree_text`.
- Check only text that will show exactly so once the step is done. While a number or sum is typed a
  display often shows the whole entry (`text 12×7`), not the key just pressed: give those steps `none`
  and check the result on the last one (`text 84` after =). Write a result as the app shows numbers: many
  group the digits (`1,368`, not `1368`). A failed check says what the app shows there instead.
- A step that may change nothing (Clear on a display that may be at 0, a tab that may be open) gets
  `none` and stays in one plan with the steps after it: its check would fail and end the plan.
- A step whose check fails ends the plan; you get the tree and what ran. So does a dialog of the app
  coming to block its window, or its current window changing, after a step whose `expect` is not
  `screen_change`. Nothing runs while the app's window is minimized, on another desktop space or
  blocked by one of its dialogs.
- Typing or a key with no `element` goes to whatever has the focus in `window`, the number of the app's
  current window in the tree (`Window 0`): since the last step with a
  `tree_text` or `screen_change` check, no click, Return, Space, Escape or shortcut may have run with
  `expect` `none`. After a
  `screen_change` that opened a dialog, it is asked about.
- An `at` step's place is checked on no label, and `none` reads nothing after a step: where a button may
  turn into another as you click (a stock running out turns "add one" into a paid rush), give each click
  a `tree_text` or `screen_change` check, which reads the app again before the next step.
- Mark a step `risky` when it sends, submits, deletes, pays or is otherwise hard to undo: the user is
  asked before it runs, and a "no" ends the plan. When a step types into a terminal or a box that runs
  commands, always write `risky`: `true` if the command changes or deletes something that is hard to undo,
  or you cannot tell, `false` if it only shows something or is easy to undo. Typing where a password field is shown, and every
  shortcut other than cmd's copy, cut, paste, undo, redo, select all and find, and moving the cursor,
  are asked about without the mark.
- When the last step's `tree_text` check proves the task is complete, always set `done: true` and a
  `summary`: once the check holds the task ends there, with no further call. Leave `done` out only
  when something is left to do after the plan. A check whose text the plan typed or pressed itself (a
  sum shown back) does not end the task: you get the app to look at instead.
- `app` may be the app_id of one of two running apps with the same name, as digits. An app_id holds only
  in the task that listed it: in a new task, or after the driver was reset, list the windows again.
- A step that failed with `target process exited or changed` did not run: the app quit or restarted,
  and run_plan listed the apps once. Read the app before you do it again.
"""


class InvalidStep(ValueError):
    """A step that cannot run as written; the message says what to change."""


@dataclass(frozen=True)
class Expect:
    kind: str = "none"
    text: str | None = None

    def describe(self) -> str:
        return f"tree shows {self.text!r}" if self.kind == "tree_text" else self.kind


@dataclass(frozen=True)
class Step:
    kind: str
    title: str
    expect: Expect
    element: int | None = None
    label: str | None = None
    at: tuple[float, float] | None = None
    text: str | None = None
    direction: str | None = None
    pages: float = 1.0
    seconds: float = 0.0
    risky: bool = False
    harmless: bool = False  # the model wrote ``risky: false``; left out, nothing is known
    window: int | None = None  # where typing or a key with no element goes, as the tree numbers it
    corrected: str = ""  # what the report says when the step presses another key than the model wrote (_digit_key)

    def risk(self) -> str | None:
        """Why this step needs the user's yes before it runs, or None."""
        if self.risky:
            return "marked risky"
        if self.kind == "key" and self.text:
            return risky_chord(self.text)
        return None


@dataclass(frozen=True)
class Plan:
    app: Selector  # a name, or the driver's app id of one running app (app_selector)
    steps: tuple[Step, ...]
    cut: str  # why the steps after these were dropped, or ""
    done: bool
    summary: str
    unchecked: bool = False  # a step whose check was left out runs with none: what it did is not known at the end


# ---- the tree ------------------------------------------------------------------------------------

# A password field as the driver writes it: its role (Chinese or English), or the driver's own attribute,
# which does not depend on the language. Not the word "password": a label says it too.
_SECRET = re.compile(r"Protected: true|安全文本栏|secure text", re.IGNORECASE)
# Marks the driver writes around values to fix their direction (the display's "4 text \u200e84"); a
# text the model writes is compared without them.
_INVISIBLE = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_FOCUS = re.compile(r"(?m)^Reported AX focus in window \S+ at capture: element (\d+)\.")
_TOGGLE = re.compile(
    r"(?:^|\s)\[[ xX✓-]?\](?:\s|$)|开关按钮|复选框|单选按钮|切换|\b(?:check ?box|switch|toggle|radio)\b", re.IGNORECASE
)


def _element(tree: str, number: int) -> tuple[str, str]:
    """The line an element is on and its own words. A number inside an element's text ("Total: 5 items") is not
    an element."""
    for line in tree.splitlines():
        if alike := alike_on(line):
            if number in alike:
                return line.strip(), alike.words
            continue
        for element in elements_on(line):
            if element.number == number:
                return line.strip(), element.words
    return "", ""


def caption_fields(tree: str) -> dict[int, int]:
    """macOS can put a numbered caption and its identically named input on one row."""
    pairs = re.finditer(r"(?m)^[ \t]*(\d{1,8}) ([^|\n]{1,100}?) +\| (\d{1,8}) text field "
                        r"(?:\([^\n)]*\) )?\2(?=,|$)", tree)
    return {int(m[1]): int(m[3]) for m in pairs}


def button_of_icon(tree: str, icon: int, label: str | None) -> int:
    """The button whose own icon or caption ``icon`` is, when ``label`` is the button's; else ``icon`` itself.

    On Windows a button's line ends in the number of the text inside it ("56 button Plus, Visual label: 57"), and a
    model may take that number for the button's. Only the button that says so itself, alone, and has the label."""
    owners = [int(m[1]) for m in re.finditer(rf"(?m)^[ \t+~]*(\d{{1,8}}) [^\n]*, Visual label: {icon}(?=,|[ \t]*$)", tree)]
    if not label or len(owners) != 1 or labels_match(label, element_label(tree, icon), str(icon)):
        return icon
    return owners[0] if labels_match(label, element_label(tree, owners[0]), str(owners[0])) else icon


def element_line(tree: str, number: int) -> str:
    return _element(tree, number)[0]


def element_label(tree: str, number: int) -> str:
    """The words the tree shows after an element's number, up to the next element on that line."""
    return _element(tree, number)[1]


_REFERENCE = re.compile(r"\belements? \d+(?:\s*[–-]\s*\d+)?|(?<=Item \[)entry \d+(?=\]:)")


def words_of(tree: str) -> str:
    """The tree without element numbers and references to them ("element 31", "elements 98–109"):
    the driver renumbers an element it rebuilds, so a number proves nothing about what the app shows."""
    return _REFERENCE.sub("", "\n".join(map(_without_numbers, tree.splitlines())))


def _without_numbers(line: str) -> str:
    for element in reversed(by_themselves_on(line)):
        if element.at is not None:
            line = line[:element.at] + line[element.at:].lstrip("0123456789")
    return line


# Where the keyboard focus is, as the driver writes it among an element's states, in the parentheses right after its
# role: "check box (on, reports focus) Lights". The same words in a name or a value are the app's.
_FOCUS_MARK = "reports focus"
_ROLE_STATES = re.compile(
    rf"^(\s*(?:\[[ xX✓-]?\] )?(?:(?:{'|'.join(_ROLES)}|[^\s()]+) )?)\(([^()]*)\)", re.IGNORECASE)
_ROLE = re.compile(rf"^\s*(?:\[[ xX✓-]?\] )?(?:{'|'.join(sorted(_ROLES, key=len, reverse=True))}|\S+)(?: |$)",
                   re.IGNORECASE)


def without_focus(words: str) -> str:
    """An element's words, or a part of them that begins at its role or states, without the driver's focus mark: a
    click gives a control the focus, which says nothing about what it shows."""
    states = _ROLE_STATES.match(words) if _FOCUS_MARK in words else None
    if states is None:
        return words
    kept = ", ".join(state for state in states[2].split(", ") if state != _FOCUS_MARK)
    if kept:
        return f"{states[1]}({kept}){words[states.end():]}"
    return (states[1].rstrip() + words[states.end():]).lstrip()


def _tree_without_focus(tree: str) -> str:
    return "\n".join(_line_without_focus(line) if _FOCUS_MARK in line else line for line in tree.splitlines())


def _line_without_focus(line: str) -> str:
    for element in reversed(by_themselves_on(line)):
        if element.at is not None:
            start = element.at + len(f"{element.number} ")
            line = line[:start] + without_focus(element.words) + line[start + len(element.words):]
    return line


# A control's value that is a number and nothing else. The driver writes the same one as ``Value: 84`` or as
# ``Value: "84 "``; ASCII digits and spaces only, and the value must end where the number does.
_NUMBER = r"[-−]?[0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?"
_NUMBER_VALUE = re.compile(
    rf'(?m)\bValue: (?:" *({_NUMBER}) *"|({_NUMBER})(?= *$| +\| |, [^\W\d][^,:|"\n]*: | \[[0-9]|\]))')
_UNCLOSED_NUMBER = re.compile(rf'\bValue: " *{_NUMBER} *\Z')  # a check whose closing quote was left out


def _one_form(words: str) -> str:
    """The words with each numeric value in quotes: they mark its end, so 84 is not found in 84.5."""
    return _NUMBER_VALUE.sub(lambda m: f'Value: "{m[1] or m[2]}"', words)


# Digits in groups of three, all parted by the same mark: a comma, or the no-break, narrow no-break or thin space of
# other region formats. An ordinary space also parts two numbers, and a point is a decimal mark: neither counts.
# With such a space beside another digit, or a decimal part after the spaces, the text stays as it is. A comma or a point
# is part of the number only with a digit on its other side: "Total 39,483, tax 5" has 39483. The driver's wait for a
# text (scripts/computer-use-patches/0017) finds these numbers too.
_GAPS = "\u00a0\u202f\u2009"
_GROUPED = re.compile(
    rf"(?<!\d)(?<!\d[.,{_GAPS}])\d{{1,3}}(?:(?:,\d{{3}})+|([{_GAPS}])\d{{3}}(?:\1\d{{3}})*(?!\.\d))(?![,{_GAPS}]?\d)")


def ungrouped(text: str) -> str:
    """The text with each number written without the marks between its groups of three digits."""
    return _GROUPED.sub(lambda m: m[0].replace(m[1] or ",", ""), text)


_QUOTED_WHOLE_NUMBER = re.compile(r'"([-−]?\d{4,})(?:"|\Z)')  # a check may leave the last quote out


def _plain_numbers(text: str) -> str:
    """``ungrouped``, and without the quotes around a whole number: the driver quotes a text that has a comma,
    so the same number is ``text "1,368"`` in one app and ``text 1368`` in another."""
    return _QUOTED_WHOLE_NUMBER.sub(r"\1", ungrouped(text))


def count_shown(text: str, tree: str, entered: tuple[list[str], list[str]] | None = None) -> int:
    """How often the tree's words show this text, as a whole token where it starts or ends with a letter
    or a digit: "5" is not in "59". A number given as a control's value is the whole value, in either form
    the driver writes it; a number of four digits or more counts with its groups parted (``_GROUPED``) or not, as apps
    write 1368 both ways, except where the text names a ``Value:``; where the comma is the decimal mark, 1,368 counts
    as 1368 too. The driver's focus mark counts only for a text that has it. With ``entered`` (typed texts, runs of
    pressed keys), only outside what those put on screen."""
    if _FOCUS_MARK not in text:
        tree = _tree_without_focus(tree)
    text, words = visible(text), visible(words_of(tree))
    if re.search(r"\d{4}", ungrouped(text)) and "Value:" not in text:
        text, words = _plain_numbers(text), _plain_numbers(words)
        entered = entered and tuple([ungrouped(t) for t in part] for part in entered)
    if entered is not None:
        words = _hide_input(words, *entered)
    if _UNCLOSED_NUMBER.search(text):
        text += '"'
    if _NUMBER_VALUE.search(text):
        text, words = _one_form(text), _one_form(words)
    if not text:
        return 0
    head = r"(?<![0-9A-Za-z])" if text[0].isascii() and text[0].isalnum() else ""
    tail = r"(?![0-9A-Za-z])" if text[-1].isascii() and text[-1].isalnum() else ""
    return len(re.findall(head + re.escape(text) + tail, words))


_NUMBERED_CHECK = re.compile(r"\s*(\d{1,8}) (?=\S)")


def without_own_number(text: str, number: int | None, words: str) -> str | None:
    """A check copied from the tree with its element's number in front ("1 check box (on) Apples"), without that number;
    None when the number is not the step's own element's, or ``words``, what the tree shows on that element, do not
    begin with the rest. Any other number is content ("7 items") and stays in the check."""
    lead = _NUMBERED_CHECK.match(visible(text))
    if lead is None or number is None or int(lead[1]) != number:
        return None
    rest, words = visible(text)[lead.end():].rstrip(), visible(words)
    tail = r"(?![0-9A-Za-z])" if rest[-1].isascii() and rest[-1].isalnum() else ""
    # The focus may have moved since the line was copied; it is not what the element shows.
    return rest if re.match(re.escape(without_focus(rest)) + tail, without_focus(words)) else None


SEEN_LINES, SEEN_CHARS = 3, 80


def seen_instead(expected: str, tree: str) -> str | None:
    """What the tree shows where the expected text was looked for, for a failed tree_text check.

    The tree's segments whose role word is the expected text's first word ("text" in "text 7"),
    the first SEEN_LINES of them, each scrubbed (redact.py, with the keys this process holds, and key
    shapes) and then cut to SEEN_CHARS. A secret field's segment is never quoted. It is screen
    content: the caller quotes it as data. It stops at SEEN_LINES, so a huge tree costs one pass.
    """
    from .redact import Redactor

    head = visible(expected).split(" ", 1)[0]
    if not head:
        return None
    scrub = Redactor.from_env(os.environ).scrub
    found: list[str] = []
    for line in words_of(tree).splitlines():
        for segment in line.split(" | "):
            words = visible(segment).strip()
            if _SECRET.search(segment) or not words.startswith(head + " "):
                continue
            words = scrub(words)
            words = words[:SEEN_CHARS] + ("…" if len(words) > SEEN_CHARS else "")
            if words not in found:
                found.append(words)
            if len(found) == SEEN_LINES:
                break
        if len(found) == SEEN_LINES:
            break
    if not found:
        return None
    return "; ".join(json.dumps(words, ensure_ascii=False) for words in found)


def visible(text: str) -> str:
    """The text without the direction marks the driver writes around values."""
    return _INVISIBLE.sub("", text)


# ---- whether a check shows the plan's own input (done-not-input.md) ------------------------------------
#
# A check that finds what the plan itself put on screen (text it typed, the keys it pressed) proves that the
# input landed, not that the task is done: GNOME Calculator showed "134÷12" while a plan for 144 ÷ 12 checked
# "12" and ended the task (desktop 12-22). Such a check still holds as a check; it only cannot end the task.

_HIDDEN = "\x00"  # stands in for a character of the plan's input: no letter, no digit, so it bounds a token


def _pressed(step) -> str:
    """The one character a key or button puts in, or "": the last word of a click's label ("button 7" is 7),
    a key's text when it is one character."""
    if step.kind in ("click", "double_click") and step.label:
        words = visible(step.label).split()
        return words[-1] if words and len(words[-1]) == 1 else ""
    if step.kind == "key" and step.text:
        text = visible(step.text).strip()
        return text if len(text) == 1 else ""
    return ""


def entered(steps) -> tuple[list[str], list[str]]:
    """What the steps entered themselves: each type step's text, and each run of one-character keys and
    buttons pressed one after another, as one string (1, 3, 4, ÷, 1, 2, = is "134÷12=")."""
    typed: list[str] = []
    runs: list[str] = []
    run = ""
    for step in steps:
        char = _pressed(step)
        if char:
            run += char
            continue
        if run:
            runs.append(run)
            run = ""
        if step.kind == "type" and step.text and visible(step.text).strip():
            typed += _as_shown(visible(step.text).strip())
    if run:
        runs.append(run)
    return typed, runs


def _as_shown(text: str) -> list[str]:
    """A typed text as a tree may show it: several lines each alone, or together with any sign for the line break."""
    if not breaks_a_line(text):
        return [text]
    written = re.split(r"\r\n?|\n", text)
    lines = [line.strip() for line in written]
    signs = ("\r\n", "\n", "\r", "\\r\\n", "\\n", "\\r", " ")
    return [*filter(None, lines), *(sign.join(each) for sign in signs for each in (written, lines))]


def _hide_input(words: str, typed: list[str], runs: list[str]) -> str:
    """The tree's words with what the plan entered blotted out, whole entries only: each typed text, and each
    run of pressed keys, also without a last "=" (a display shows "134÷12" after 1, 3, 4, ÷, 1, 2, =). A part
    of an entry is not hidden: "00" of 100+200 in the result 300 is the app's."""
    whole = {text for text in typed} | {run for run in runs} | {run[:-1] for run in runs if run.endswith("=")}
    for text in sorted((text for text in whole if len(text) >= 2), key=len, reverse=True):
        words = words.replace(text, _HIDDEN * len(text))
    return words


def _joined(text: str) -> str:
    """The text without any space, comma or point before a group of three digits. Only to know typed input again: an app
    may group a typed "1 368" or "1.368" its own way. It can take a result for input, which only costs another look."""
    return re.sub(r"(?<=\d)[\s,.](?=\d{3}(?!\d))", "", text)


def check_is_input(text: str, steps, before: str | None, after: str) -> bool:
    """Whether a tree_text check could have found only what the steps entered themselves, so that it does not
    prove the task done: its text, with or without its first word (a role such as "text"), is part of a typed
    text or of a run of pressed keys, however either groups its digits; or, with those entries (whole) blotted
    out of both trees, the text no longer shows more often after the steps than before them."""
    typed, runs = entered(steps)
    for form in (ungrouped, _joined):
        sources = [form(source) for source in (*typed, *runs)]
        value = form(visible(text)).strip().strip("\"'").strip()
        parts = value.split(None, 1)
        for candidate in {value, parts[1].strip("\"'") if len(parts) == 2 else ""}:
            if candidate and any(candidate in source for source in sources):
                return True
    number = re.fullmatch(r"\D*(\d{4,})", value)  # joined; the role may have more words ("text field 1368")
    if number and any(number[1] in source for source in sources):
        return True
    typed, runs = [*typed, *map(_joined, typed)], [*runs, *map(_joined, runs)]  # the app may add a unit: "1 368 €"
    hidden_after = count_shown(text, after, (typed, runs))
    return hidden_after <= (0 if before is None else count_shown(text, before, (typed, runs)))


# ---- whether a step's input arrived --------------------------------------------------------------------
#
# The check of a step that enters input often only repeats that input, in words the app does not use: a calculator
# shows 123*456 as "123 ×" and 456. Such a check says nothing the app itself does not say better, so what the app
# shows where the input went decides. A check that says more than that is a real check, and stays one.


@dataclass(frozen=True)
class Arrival:
    """What the app shows where a step's input went.

    ``held``: all of it is there. ``other``: the text field holds something else, this. ``filling``: what shows is the
    first part of the input, or a part of what was there before it, so the rest may still come. Neither held nor
    other: the app took the input, and it cannot be told from what it shows whether it took all of it (1+2+3, of which
    a calculator shows 3). ``signs``: it is all there, but with another sign than the one typed: "×" for "*" is right,
    "+" for "-" is not, and only the result can tell (``result_of_entry``). ``wrong_sign``: one of those signs is not
    known to mean the typed one."""

    held: bool = False
    other: str | None = None
    filling: bool = False
    signs: bool = False
    wrong_sign: bool = False


T = TypeVar("T")


def _when_too_much(answer: T) -> Callable[[Callable[..., T]], Callable[..., T]]:
    """What a check answers when a tree names too many elements to look at each (``_each_element``)."""
    def checked(check: Callable[..., T]) -> Callable[..., T]:
        @wraps(check)
        def checks(*given) -> T:
            try:
                return check(*given)
            except TooMuch:
                return answer
        return checks
    return checked


@_when_too_much(None)
def input_arrived(step: Step, steps, first: str, before: str, after: str, fresh: bool, interpreted: bool) -> Arrival | None:
    """Whether a step's input arrived where it had to, or None: it did not, it cannot be told, or the check says more
    than the input. ``steps`` ran so far, this one last; ``first`` is the tree from before the entry it belongs to
    (``begins_entry``), ``before`` the last read before it, and ``fresh`` says that no other step ran since that read.

    A click on a text field: that field has the focus. On anything else: the check's text shows in elements
    that follow each other (``_shown_across``). Tab: the text field its check names got it. Typing, or a key of one
    character: ``_in_field`` when it went to a text field, else ``_in_window``. Any other step does something else than
    enter input, and only its check says whether it did."""
    text = step.expect.text if step.expect.kind == "tree_text" else None
    if step.kind in ("click", "double_click") and step.element is not None:
        there = step.element in focused(after) and _is_text_field(element_label(after, step.element))
        if there:
            return Arrival(True) if text is None or _says_only(text, "", step.element, after, True) else None
        return Arrival(True) if text is not None and _shown_across(text, before, after) else None
    if text is None:
        return None
    if moves_the_focus(step):
        field = _focused_field(after)
        there = field is not None and field not in focused(before) and _says_only(text, "", field, after, False)
        return Arrival(True) if there and _names(text, "") & _field_name(element_label(after, field)) else None
    if not _entered(step):
        return None
    field = step.element if step.element is not None else _focused_field(after)
    if field is not None and _is_text_field(element_label(after, field)):
        return _in_field(step, steps, field, before, after, fresh)
    if step.element is not None or _focused_fields(before) or _focused_fields(after):
        return None
    return _in_window(step, steps, first, before, after, fresh, interpreted)


def _in_field(step: Step, steps, field: int, before: str, after: str, fresh: bool) -> Arrival | None:
    """The field holds what the plan entered into it, but for case and spaces, or something else."""
    typed = _typed_into(steps, field, fresh)
    was, now = _field_value(before, field), _field_value(after, field)
    if (typed is None or now is None or now == was or is_secret_field(after, field)
            or step.element is None and fresh and _focused_field(before) not in (None, field)
            or not _says_only(step.expect.text, typed, field, after, step.element is not None)):
        return None
    if _same_text(now, typed):
        return Arrival(True)
    return Arrival(other=now, filling=_plain_text(typed).startswith(_plain_text(now))
                   or _on_its_way(_plain_text(_entered(step)), _plain_text(was or ""), _plain_text(now)))


def _on_its_way(typed: str, before: str, now: str) -> bool:
    """Whether a field may still be taking a text in: it holds the first part of that text, or none of it yet, between
    a beginning and an end of what it held before, all of which may be going or staying."""
    end = _same_start(before[::-1], now[::-1])
    return any(at + _same_start(typed, now[at:]) >= len(now) - end for at in range(_same_start(before, now) + 1))


@_when_too_much(None)
def went_to_field(step: Step, tree: str) -> tuple[int, str] | None:
    """Where a step's input went, the element it names or the text field with the focus, and what that shows now: its
    value, or its words when the tree gives none."""
    field = step.element if step.element is not None else _focused_field(tree)
    if field is None or not _entered(step) or not element_label(tree, field) or is_secret_field(tree, field):
        return None
    value = _field_value(tree, field)
    return field, visible(_spoken(element_label(tree, field))) if value is None else value


def _in_window(step: Step, steps, first: str, before: str, after: str, fresh: bool, interpreted: bool) -> Arrival | None:
    """A window without a text field, whose app interprets the input itself, as a calculator does.

    Only the element with the focus is known to show the input, so a clock that ticks proves nothing. All of the entry
    is there when that element ends in it, or in its last part while one other element ends in the part before
    ("123 ×" and 456), or in all of it after a sign ("12 +"): the same words (runs of letters or digits) in the same
    order, and a sign, whichever the app writes, for each sign. When the element with the focus changed and shows
    something else, the app took something, and nobody can tell what."""
    shows = _innermost_focus(after)
    if shows is None or shows != _innermost_focus(before) or (step.kind == "type" and not interpreted):
        return None
    entry = _entry(steps)
    base, old, new = (
        {number: _tokens(_spoken(words)) for number, words in tree_words(tree).items()} for tree in (first, before, after))
    names, typed = _names(step.expect.text, entry, step.text or ""), _tokens(entry)

    def ends_in(number: int, part: list[str]) -> bool:
        return not part or _ends_in(base.get(number, []), new[number], part)

    def held(number: int, cut: int) -> Arrival:
        shown = [*(new[number][-cut:] if cut else []), *(new[shows][cut - len(typed):] if cut < len(typed) else [])]
        return Arrival(True, signs=shown != typed, wrong_sign=[_SAME_SIGN.get(token, token) for token in shown]
                       != [_SAME_SIGN.get(token, token) for token in typed])

    def named(*numbers: int) -> bool:
        return names <= {token for number in numbers for token in new[number]}

    if old.get(shows) != new[shows] and ends_in(shows, typed) and named(shows):
        return held(shows, 0)
    for other in while_wanted(new):
        if other == shows or other not in base or base[other] == new[other] or (
                old.get(other) == new[other] and old.get(shows) == new[shows]):
            continue
        for cut in range(1, len(typed) + 1):
            if (not typed[cut - 1].isalnum() and named(shows, other)
                    and ends_in(other, typed[:cut]) and ends_in(shows, typed[cut:])):
                return held(other, cut)
    if old.get(shows) == new[shows] or not fresh or _entered(step).isalpha() or not named(shows):
        return None
    part = "".join(new[shows][_same_start(base.get(shows, []), new[shows]):])
    worked_out = any(  # "3 +" after 1+2+1: the app has gone past what was typed, so the 1 beside it is the last one
        base[n] != new[n] and new[n] and not new[n][-1].isalnum()
        and not any(ends_in(n, typed[:cut]) for cut in range(1, len(typed) + 1))
        for n in while_wanted(new) if n != shows and n in base)
    return Arrival(filling=not worked_out and _plain_text(entry).startswith(part))


# How apps write the signs of a sum that is typed with the keyboard's.
_SAME_SIGN = {"×": "*", "∗": "*", "÷": "/", "∕": "/", "−": "-", "＋": "+", "＝": "="}
_DOCUMENT_TEXT = re.compile(r'(?:[^"]|"(?:[^"\\]|\\.)*")*?, Document text: ("(?:[^"\\]|\\.)*"|[^",\n]*)(?=,|$)')


def _document_text(tree: str, number: int) -> str | None:
    """The whole text of an editor such as Notepad, or None when the tree does not say: also when it gives only a
    preview of a long one, or when the field has a ``Value``, as a search field does, whose results may still come."""
    label = visible(element_label(tree, number))
    found = _DOCUMENT_TEXT.match(label)
    if found is None or _VALUE.search(label):
        return None
    try:
        return json.loads(found[1]) if found[1].startswith('"') else found[1]
    except ValueError:
        return None


@_when_too_much(False)
def shows_all_typed(step: Step, unread, before: str, after: str, interpreted: bool) -> bool:
    """Whether the window shows all of the text a step typed, exactly, and did not before: then a check whose text
    is not there named something else than the app shows. ``unread``: the steps that ran since ``before`` was read,
    without this one. Unlike ``input_arrived`` it asks nothing of the check, so it never makes one hold.

    In an editor (``_document_text``) the text stands in what was there before, or in place of all of it. In a window
    without a text field: ``_in_window``, for numbers and signs only, as a terminal or a game does more with letters."""
    typed = _entered(step) if step.kind == "type" else ""
    if not typed.strip() or has_secret_field(before) or has_secret_field(after):
        return False
    field = step.element if step.element is not None else _focused_field(after)
    if field is not None and _is_text_field(element_label(after, field)):
        if not all(earlier.kind == "wait" or selects_all(earlier) or earlier.kind == "click" and earlier.element == field
                   for earlier in unread):
            return False
        was, now = _document_text(before, field), _document_text(after, field)
        return was is not None and now is not None and now != was and _typed_in(visible(typed), was, now)
    if (step.element is not None or _focused_fields(before) or _focused_fields(after)
            or any(earlier.kind != "wait" for earlier in unread) or typed.lower() != typed.upper()):
        return False
    check = replace(step, expect=replace(step.expect, text=typed))
    arrival = _in_window(check, [step], before, before, after, True, interpreted)
    return arrival is not None and arrival.held and not arrival.wrong_sign


def checks_only_typed(step: Step) -> bool:
    """Whether a step's check names just the text that it types, as an app may write it: "135 × 565=" for 135*565=, 1,000
    for 1000. A plan that leaves the check out gets such a one (``_unsaid_check``)."""
    checked, typed = ([_SAME_SIGN.get(token, token) for token in _tokens(text or "")]
                      for text in (step.expect.text, step.text))
    return bool(typed) and checked == typed


def presses_again(typed: Step, step: Step) -> bool:
    """Whether a key enters once more the sign that the input before it ended in: "=" after 135*565=."""
    again = _entered(step) if step.kind == "key" else ""
    return bool(again) and not again.isalnum() and _entered(typed).endswith(again)


def _typed_in(typed: str, was: str, now: str) -> bool:
    """Whether a text is now what it was with all of ``typed`` in it at one place, or is ``typed`` alone. Not alone when
    it may as well be what was there with only the first part of ``typed`` in it: 44 typed beside a 4 may show 44."""
    def holds(part: str) -> bool:
        at = _same_start(was, now)
        return len(now) == len(was) + len(part) and any(
            now[n:n + len(part)] == part and now[n + len(part):] == was[n:] for n in range(at + 1))
    return holds(typed) or now == typed and not holds(typed[:max(0, len(now) - len(was))])


def _shown_across(text: str, before: str, after: str) -> bool:
    """Whether a check's text shows in elements that follow each other in the tree, and did not before: read in that
    order, spaces aside, the end of the first and the whole text of each next one ("Quantity" and 2 for "Quantity 2").
    Buttons between them, and the icons in those, are passed over: they say what can be done, not what the app shows.

    Of the element that kept the focus, which is known to show the input, the end is enough: "1 +" and "Display is 2"
    show "1+2", also when the check begins as that element does ("Display is 1+2"). Any other element that says more is
    about something else: "Name:" and "Email: Bob" do not show "Name: Bob"."""
    wanted, shows = _tokens(text), _innermost_focus(after)
    if shows is None or shows != _innermost_focus(before):
        return _across(wanted, after) and not _across(wanted, before)
    name = _same_start(wanted, _own_words(element_label(after, shows))[0])
    return any(_across(wanted[skip:], after, shows, skip) and not _across(wanted[skip:], before, shows, skip)
               for skip in {0, name})


def _across(wanted: list[str], tree: str, shows: int | None = None, name: int = 0) -> bool:
    """``_shown_across`` for one tree, whose element ``shows`` may say more, and must end the text after the first
    ``name`` words of its own when there are any."""
    elements = tree_words(tree)
    icons = {text_inside(words) for words in while_wanted(elements.values())}
    parts: set[int] = set()  # how much of the text the elements up to this one may show
    for number, words in while_wanted(elements.items()):
        shown, starts = _own_words(words)
        if not shown or number in icons or _plain(words).startswith(tuple(f"{role} " for role in _ROLES[1])):
            continue
        ends = [n for n, word in enumerate(wanted, 1) if word == shown[-1]]
        now = set()
        for end in ends:
            for start in (0, *parts):
                at = len(shown) - (end - start)
                if start < end and at in starts and shown[at:] == wanted[start:end] and (
                        not start or not at or number == shows):
                    if end < len(wanted):
                        now.add(end)
                    elif not name or number == shows and at >= name:
                        return True
        parts = now
    return False


_WHOLE_NUMBER = re.compile(r"\d+(?:[.,:]\d+)*")


@_when_too_much(False)
def guessed_wrong(text: str, step: Step, was_shown: dict[int, set[str]], before: str, after: str, fresh: bool) -> bool:
    """Whether a click entered its input and its check only guessed wrong how the app would show it: "1+2+1" where a
    calculator has made 3 of 1+2. The element with the focus, the same as before, shows what came in:

    - A check that ends in a word or a number names what the click enters, so that is what the element must end in.
      One that ends in a sign ("1+2+") does not say what shows then: the element must have changed, and by this click
      (``fresh``: no other step ran since the tree before). It must name several numbers, which the app may have made
      one of, and a sign that this element has not shown: "100%" is a value, and another one is not what was asked.
    - Only the element's last word changed. In "Page 4 of 5" that is not what the click changed.
    - Every other word and number of the check stood in that element after an earlier step (``was_shown``). One that has
      not ("Saved") asks for something else than the input, and stays a check.
    - No new word shows anywhere, as an error would; numbers and signs may change."""
    shows = _innermost_focus(after)
    if shows is None or shows == step.element or shows != _innermost_focus(before):
        return False
    wanted, (now, starts) = _tokens(text), _own_words(element_label(after, shows))
    was, began = _own_words(element_label(before, shows))
    if not now or now == was or now[:max(starts)] != was[:max(began, default=0)]:
        return False
    if wanted and wanted[-1][0].isalnum():
        last = now[max(starts):]
        if wanted[-len(last):] != last:
            return False
        wanted = wanted[:-len(last)]
    elif not fresh or len(_WHOLE_NUMBER.findall(text)) < 2 or wanted and wanted[-1] in was_shown.get(shows, set()):
        return False
    said = {word for word in wanted if word[0].isalnum()}
    return bool(said) and said <= was_shown.get(shows, set()) and _said(after) <= _said(before)


@_when_too_much(None)
def focus_shows(tree: str) -> tuple[int, set[str]] | None:
    """The element with the focus, and the words, numbers and signs it shows."""
    shows = _innermost_focus(tree)
    return None if shows is None else (shows, set(_own_words(element_label(tree, shows))[0]))


def _said(tree: str) -> set[str]:
    """Every word a tree shows, numbers aside, but for what its buttons are called."""
    return {word for words in while_wanted(tree_words(tree).values())
            if not _plain(words).startswith(tuple(f"{role} " for role in _ROLES[1]))
            for word in _own_words(words)[0] if word[0].isalpha()}


def _own_words(words: str) -> tuple[list[str], set[int]]:
    """The tokens of an element's text, without its role, and where a word begins among them: 0.2 and -2 are one each,
    so neither ends in 2."""
    shown: list[str] = []
    starts = set()
    for word in ungrouped(visible(_ROLE.sub("", _spoken(words)))).split():
        starts.add(len(shown))
        shown += _tokens(word)
    return shown, starts


def _tokens(text: str) -> list[str]:
    """Runs of letters or digits, and each sign, without the quotes the driver puts around a text."""
    return re.findall(r"[^\W_]+|[^\w\s\"]|_", ungrouped(visible(text)).casefold())


def _same_start(before, shown) -> int:
    """How many items (words and signs, or characters) two lists or texts have in common at their beginning."""
    return next((n for n, (a, b) in enumerate(zip(before, shown)) if a != b), min(len(before), len(shown)))


def _ends_in(before: list[str], shown: list[str], typed: list[str]) -> bool:
    """Whether an element's text ends in what was typed. Another sign than the typed one ("×" for "*") counts only where
    the element's text is new, so that the colon of "Display: 5" is not taken for a minus."""
    same = _same_start(before, shown)
    if same == len(shown):
        same = 0  # a longer text before: it was written anew
    start = len(shown) - len(typed)
    return start >= 0 and all(
        a == b or not a[0].isalnum() and not b[0].isalnum() and start + n >= same
        for n, (a, b) in enumerate(zip(typed, shown[start:])))


@_when_too_much(False)
def result_of_entry(text: str, steps, before: str, after: str) -> bool:
    """Whether a check names the whole result that now stands where the entry before the last step stood: the element
    with the focus ended in the last part of that entry, and ends in the result, with the rest of it as before."""
    shows = _innermost_focus(after)
    if shows is None or shows != _innermost_focus(before):
        return False
    typed = _tokens(_entry(steps[:-1]))
    old, new = (_tokens(_spoken(element_label(tree, shows))) for tree in (before, after))
    size = next((n for n in range(min(len(typed), len(old)), 0, -1) if old[-n:] == typed[-n:]), 0)
    frame = old[:len(old) - size]
    result = new[len(frame):]
    return bool(size and result) and new[:len(frame)] == frame and set(result) <= set(_tokens(text))


def begins_entry(steps) -> bool:
    """Whether the last of these steps begins an entry: what it and the ones after it put in is read as one."""
    return bool(steps) and len(_entry_steps(steps)) <= 1


def is_entry(step: Step) -> bool:
    """Whether a step only puts characters in: typing, or a key of one character. Return and a button may submit."""
    return step.kind == "wait" or bool(_entered(step))


def _entered(step: Step) -> str:
    if breaks_a_line(step.text):
        return ""  # no tree shows it as it was entered, and a terminal runs it
    return (step.text or "") if step.kind == "type" else _pressed(step) if step.kind == "key" else ""


def _entry_steps(steps) -> list[Step]:
    """The last steps that entered characters one after another. "=" pressed ends an entry: what shows then is a
    result."""
    entry: list[Step] = []
    for step in reversed(steps):
        if step.kind == "wait":
            continue
        if not _entered(step) or step.kind == "key" and _entered(step) == "=" and entry:
            break
        entry.insert(0, step)
    return entry


def _entry(steps) -> str:
    return "".join(map(_entered, _entry_steps(steps)))


def _typed_into(steps, field: int, fresh: bool) -> str | None:
    """What the plan entered into this field, or None when its steps do not say. Typing without an element goes where
    the last click put the focus; with no such click, or after a Tab, to the field the app gives the focus to."""
    typed: str | None = ""
    at: int | None = None  # where the focus is, as far as the steps say
    left: int | None = None  # the field the last Tab left
    for step in steps:
        if step.kind in ("click", "double_click"):
            if step.element == field and typed:
                typed = None  # an address bar selects what it holds, another field does not
            at, left = step.element, None
            if at is None:
                typed = None
        elif moves_the_focus(step):
            typed, at, left = (typed if at is not None or not typed else None), None, at
        elif selects_all(step):
            typed = "" if (step.element or at or field) == field else typed
        elif _entered(step):
            at = step.element if step.element is not None else at
            if at in (None, field):
                typed = None if typed is None else typed + _entered(step)
        elif step.kind == "key":
            typed = None  # Return may empty the field, Backspace shortens it
    if steps[-1].element is None and (at not in (None, field) or left == field):
        return None  # the click or the Tab did not put the focus where it was to go
    if typed is None and fresh:
        return _entered(steps[-1])  # compared with what the field held just before
    return typed


def _says_only(text: str, typed: str, field: int, tree: str, named: bool) -> bool:
    """Whether a check says nothing but the input and which field it is in, and that is this field. ``named``: the step
    names the field itself, so a name that fits two fields ("Name" beside "Last name") may be this one's."""
    names, label = _names(text, typed), element_label(tree, field)
    if not names <= set(_words(_VALUE.sub("Value", label))):
        return False
    fields = {n: _field_name(words) for n, words in tree_words(tree).items() if _is_text_field(words)}
    names &= frozenset().union(*fields.values())
    if not names:
        return True
    others = {n: words for n, words in tree_words(tree).items() if n != field}
    if names == fields[field]:
        return named or not any(names == (fields[n] if n in fields else _name_after_states(words))
                                for n, words in others.items())
    # Its name says more than the check ("City of birth" for "City"), so another element may be meant. Nothing marks
    # where a role ends and a name begins ("drop down list City"), so what another one is called is not asked: for a
    # step that names its own element no other may end in these words, and otherwise none may have them at all.
    said = [_words(_spoken(words)) for words in others.values()]
    return not any(names == set(words[-len(names):]) if named else names <= set(words) for words in said)


def _names(text: str, *typed: str) -> frozenset[str]:
    """The words of a check besides what was entered and the word for the focus; what is no word at all counts too."""
    whole = visible(text).casefold().strip()
    rest = whole.replace(_FOCUS_MARK, " ")
    for entry in typed:
        rest = rest.replace(visible(entry).strip().casefold() or " ", " ")
    names = {w for w in _words(rest) if not w.startswith("focus")} - {w for entry in typed for w in _words(entry)}
    if not _words(text) and not any(whole in visible(entry).casefold() for entry in typed):
        names.add(whole)
    return frozenset(names)


def _field_name(words: str) -> frozenset[str]:
    name = _name(words)
    role = max((role for role in _ROLES[0] if name.startswith(role)), key=len, default=name.split(" ", 1)[0])
    return _name_after_states(words) or frozenset(_words(name[len(role):]))


_STATED = re.compile(r'^[^("]*\((?=[^()]*\))[^()]*\b(?:focusable|text-input)\b[^()]*\)')


def _name_after_states(words: str) -> frozenset[str]:
    """The name of an element that can have the focus: the driver writes its states between its role and its name."""
    states = _STATED.match(words)
    return frozenset(_words(_name(words[states.end():]))) if states else frozenset()


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", ungrouped(visible(text)).casefold())


def tree_words(tree: str) -> dict[int, str]:
    """Every element's number and words, in the tree's order."""
    return {element.number: element.words for element in _each_element(tree)}


def _each_element(tree: str) -> Iterator[Element]:
    """Every element on every line. A short line can name thousands together, and a page can write many such lines: past
    MAX_ELEMENTS named so, which no window comes near, nothing is said of the tree (``TooMuch``)."""
    together = 0
    for line in while_wanted(tree.splitlines()):
        elements = elements_on(line)
        if elements and alike_on(line):
            together += len(elements)
            if together > MAX_ELEMENTS:
                raise TooMuch
        yield from elements


def _spoken(words: str) -> str:
    """What an element says itself: without the driver's states and attributes."""
    states = _ROLE_STATES.match(words)
    if states is not None:
        words = states[1] + words[states.end():]
    return re.split(r", (?=[A-Z][A-Za-z ]*: )", words, maxsplit=1)[0]


def focused(tree: str) -> frozenset[int]:
    """The elements a tree says have the keyboard focus: a window and the field in it may both say so."""
    marked = {number for number, words in tree_words(tree).items() if without_focus(words) != words}
    said = reported_focus(tree)
    return frozenset(marked if said is None else marked | {said})


def _innermost_focus(tree: str) -> int | None:
    having = focused(tree)
    return next((number for number in reversed(tree_words(tree)) if number in having), None)


def _focused_field(tree: str) -> int | None:
    fields = _focused_fields(tree)
    return fields[0] if len(fields) == 1 else None


def _focused_fields(tree: str) -> list[int]:
    having = focused(tree)
    labels: dict[int, str] = {}
    for element in _each_element(tree):
        if element.number in having:
            labels.setdefault(element.number, element.words)  # as ``element_label``
    return [number for number, words in labels.items() if _is_text_field(words)]


def _is_text_field(words: str) -> bool:
    states = _ROLE_STATES.match(words)
    return (states is not None and "text-input" in states[2].split(", ")
            or any(_plain(words).startswith(role) for role in _ROLES[0]))


_VALUE = re.compile(r'\bValue: ("(?:[^"\\]|\\.)*"|[^,\n]*)')


def _field_value(tree: str, number: int) -> str | None:
    """What a field holds, or None when the tree does not say."""
    value = _VALUE.search(visible(element_label(tree, number)))
    if value is None:
        return None
    try:
        return json.loads(value[1]) if value[1].startswith('"') else value[1]
    except ValueError:
        return None


def _plain_text(text: str) -> str:
    """Without case and spaces, which many fields change themselves."""
    return "".join(visible(text).split()).casefold()


def _same_text(one: str, other: str) -> bool:
    return _plain_text(one) == _plain_text(other)


def may_do_harm(step: Step, tree: str) -> bool:
    """Whether a step may do something hard to take back, as far as the step and the tree say: what it is marked or
    named, what its element is called, a point nobody can name, any shortcut (Ctrl+S overwrites), a key that deletes.
    What the app does with a plain Return, a terminal say, only the bridge knows (``Desktop.asks``)."""
    if step.kind == "wait":
        return False
    shown = tree_labels(tree) if step.element is not None else {}
    if shown is NOT_READ:
        return True
    labels = [step.label or "", *shown.get(step.element, [])]
    if step.at is not None or step.risk() or risky_words(step.title) or risky_element("\n".join(labels)):
        return True
    name = _key_name(step) if step.kind == "key" else ""
    return step.kind == "key" and (not name or name in _DELETES or ("+" in name and not is_typing(name)))


def has_secret_field(tree: str | None) -> bool:
    """Whether the tree shows a password field anywhere."""
    return tree is not None and any(
        _SECRET.search(words) for line in tree.splitlines() if _SECRET.search(line) for words in words_on(line))


def is_secret_field(tree: str, number: int | None) -> bool:
    """Whether this element is a password field, by its own words only: a field beside one is not."""
    return number is not None and bool(_SECRET.search(element_label(tree, number)))


def reported_focus(tree: str | None) -> int | None:
    """The element the driver reported the focus in at capture, or None when it did not say."""
    match = _FOCUS.search(tree or "")
    return int(match.group(1)) if match else None


def focus_may_be_secret(tree: str | None, since: list) -> bool:
    """Whether typing to the focus may type into a password field.

    The focus is the one the driver reported in the tree, then moved by the steps run since that
    read: a click on, or typing into, an element puts it there; a click at a point, Tab, or a key
    that may open a window leaves it unknown. Known, it counts only if that element is a password
    field; unknown, any password field in the tree counts.
    """
    if tree is None:
        return False
    focus: int | None = reported_focus(tree)
    for step in since:
        if step.kind == "type" and breaks_a_line(step.text):
            focus = None
        elif step.kind in ("click", "double_click", "type") and step.element is not None:
            focus = step.element
        elif step.kind in ("click", "double_click") or (
                step.kind == "key" and (may_open_a_window(step) or _key_name(step) in ("tab", "shift+tab"))):
            focus = None
    return has_secret_field(tree) if focus is None else is_secret_field(tree, focus)


def _key_name(step) -> str:
    try:
        return normalize_chord(step.text or "")
    except ValueError:
        return ""


def is_toggle(tree: str, number: int | None) -> bool:
    """Whether the tree shows this element as a control that flips on each click (checkbox, switch, radio)."""
    if number is None:
        return False
    after = (element_line(tree, number).split(f"{number} ", 1)[-1], element_label(tree, number))
    return any(_TOGGLE.search(words.split(",", 1)[0]) for words in after)


def has_toggle_role(words: str) -> bool:
    """Whether an element's words begin with a toggle's role: "Switch" in a list's name does not make it one."""
    return _TOGGLE.match(words) is not None


# ---- the app's window ----------------------------------------------------------------------------
#
# What `computer.app(X).read(view="tree")` says about the app's windows, as the driver at 8f79c0b
# wrote it on a real desktop (macOS, 2026-12-16; read/presentation/headers.py, views/window_delivery.py):
#
#   one window read:    Window 0: "Title", App: "X"; computer.app('...').read(window=0).
#                       Window 0, App: "X"; ...         (the title is left out when the tree names it)
#   a sheet opened:     App: "X".
#                       Window 0: "Title" (not expanded); window=0
#                       Tree: full
#                       Window 1: "" (current, reports input, modal, parent=0); window=1
#   minimized:          App: "X".
#                       Reported input window: unknown          (no window line at all)
#
# and, from the source only (not seen on the desktop), "Blocked by: N" in a window's part when one
# of its modal children is not the window read. This is text written for the model, not an
# interface: what is not recognised is unknown and the plan runs as before. Whether the window is on
# screen is not in the tree; that comes from `computer.list_windows` (see on_screen_code).

_SINGLE = re.compile(r"^Window (\S+?)(?::.*)?, App: ")
_DETAILED = re.compile(r"(?m)^Detailed observation: Window (\S+?);")
# A window line, with its title or without one (`Window 0: (main, current, reports input); window=0`):
# a title is quoted, and may hold ";" or "(": unquoted words never start with "(", so the flags are not
# taken for a title.
_MEMBER = re.compile(r'^Window (\S+?):(?: (?:"(?:[^"\\]|\\.)*"|(?!\()[^;]*?))?(?: \(([^()]*)\))?; window=\S+')
_BLOCKED = re.compile(r"^Blocked by: (.+)$")


@dataclass(frozen=True)
class WindowState:
    """What a tree says about the window steps go to; ``target`` None means it could not be told."""

    target: str | None
    blocked_by: str | None = None  # the modal windows of the same app that block it
    modal_for: str | None = None  # when the target is itself a dialog or sheet: the window it is modal for


def window_state(tree: str) -> WindowState:
    lines = tree.splitlines()
    if not lines:
        return WindowState(None)
    single = _SINGLE.match(lines[0])
    section = single.group(1) if single else None
    current = None
    blocked: dict[str, str] = {}
    modal_for: dict[str, str] = {}
    for line in lines[1:]:
        if line.startswith("Tree:") and single:
            # With one window read, the windows named above are outside the read; the parts are its own.
            section = single.group(1)
            continue
        member = _MEMBER.match(line)
        if member:
            section = member.group(1)
            flags = [flag.strip() for flag in (member.group(2) or "").split(",")]
            if "current" in flags:
                current = section
            parent = next((flag[len("parent="):] for flag in flags if flag.startswith("parent=")), None)
            if "modal" in flags and parent is not None:
                modal_for[section] = parent
            continue
        by = _BLOCKED.match(line)
        if by and section is not None:
            blocked[section] = by.group(1).strip()
    detailed = _DETAILED.search(tree)
    if single:
        target = detailed.group(1) if detailed else single.group(1)
    else:
        target = current
    if target is None:
        return WindowState(None)
    return WindowState(target, blocked.get(target), modal_for.get(target))


_APP_NAME = re.compile(r'(?m)(?:^|, )App: "([^"\n]+)"')


def app_name(tree: str | None) -> str | None:
    """The app's display name, from the tree's header ('App: "计算器"')."""
    match = _APP_NAME.search(tree or "")
    return match.group(1) if match else None


def on_screen_code(app: str) -> str:
    """The app's windows that are on screen now (macOS lists only those; elsewhere the call fails).

    ``app`` is the app's display name: list_windows matches that or a name of its bundle, never a
    selector such as instance:A:107 or a bundle id, for which it lists no windows (computer-use 8f79c0b,
    interaction/agent/pipeline.py _window_catalogue, ApplicationCatalog.swift).

    Printed: the driver runs code as statements and shows no expression's value (interface_adapter/mcp/
    runtime.py compiles it "exec"); only reads and actions report on their own. Unprinted, the listing
    came back empty, and a minimized window was taken as listed (desktop 12-16).
    """
    return f"print(computer.list_windows(app_name={json.dumps(app, ensure_ascii=False)}))"


def none_on_screen(listing: str, app_id: int | None = None) -> bool:
    """Whether a window listing says, with nothing held back, that none of the app's windows is on screen.

    The driver (client/computer.py list_windows, interaction/agent/pipeline.py) lists only windows
    on screen: a minimized one, or one on another desktop space, is not in it. Only an empty list
    with no stop reason is taken as certain; anything else is not.
    """
    rows = [line.strip() for line in listing.splitlines() if line.strip()]
    if len(rows) == 1 and rows[0].startswith("No visible windows observed for "):
        return True
    if app_id is None or not rows:
        return False
    # One app of several with that name (an app id): none of the windows listed is its own, and every
    # line is a window row (anything else may be a stop reason, and then nothing is certain).
    windows = candidates(listing)
    return (len(rows) <= MAX_CANDIDATES and len(windows) == len(rows)
            and all(listed != app_id for listed, _ in windows))


def unusable(state: WindowState) -> str | None:
    """Why steps cannot go to the app's window as the tree shows it, or None (also when unknown)."""
    if state.blocked_by is None:
        return None
    return (f"is blocked by window {state.blocked_by} of the same app, a dialog or sheet that waits for an "
            "answer")


def clicked_field(steps) -> Step | None:
    """The click that put the focus where typing goes now, when it was on an element: the last step but for waits and
    for text typed into that same element since."""
    typed: set[int | None] = set()
    for step in reversed(steps):
        if step.kind in ("click", "double_click"):
            return step if step.element is not None and typed <= {step.element} else None
        if step.kind == "type" and not breaks_a_line(step.text):
            typed.add(step.element)
        elif step.kind != "wait":
            return None
    return None


@_when_too_much("the app shows too many elements to tell which one has the focus")
def why_not_into(field: int, window: int | None, tree: str) -> str | None:
    """Why text for this text field is not sent to it, or None: the tree, read since the click on it, says that it has
    the focus, alone among the text fields, and that no dialog is there. ``window`` is the one the step names; that
    the driver cannot tell which window is current is no reason, as the text goes to the field and nowhere else."""
    if not _is_text_field(element_label(tree, field)) or _focused_field(tree) != field:
        return f"element {field}, the field clicked just before, does not have the focus now"
    state = window_state(tree)
    if window is not None and state.target not in (None, str(window)):
        return other_window(window, tree)
    for line in tree.splitlines():
        member = _MEMBER.match(line)
        if _BLOCKED.match(line) or member and "modal" in [flag.strip() for flag in (member.group(2) or "").split(",")]:
            return "a dialog or sheet of the app is open"
    return None


def other_window(window: int, tree: str) -> str | None:
    """Why input meant for this window is not sent, or None when it is the app's current window in the tree.

    Nothing is guessed: with another window current, or none told, the input goes nowhere."""
    target = window_state(tree).target
    if target == str(window):
        return None
    if target is None:
        return f"which window of the app is current cannot be told from its tree, so nothing goes to window {window}"
    return f"window {window} is not the app's current window, which is window {target}; read the app again"


def surprise(before: WindowState, after: WindowState) -> str | None:
    """A change between two reads that a step expecting no new window does not explain, or None.

    Only the target window counts: which window it is (a sheet that opens becomes the current window),
    and whether a dialog of the app now blocks it.
    Titles are not compared (they change in ordinary use), nor other windows of the app.
    """
    if before.target is not None and after.target is not None and before.target != after.target:
        if after.modal_for is not None:
            return f"a dialog or sheet (window {after.target}) opened and is now the app's current window"
        return f"the app's current window changed (window {before.target} -> {after.target})"
    if after.blocked_by is not None and before.blocked_by != after.blocked_by:
        return f"a dialog or sheet (window {after.blocked_by}) now blocks the app's window"
    return None


# ---- labels (PR #6, fixes/keepers 5108172) --------------------------------------------------------

# What the tree writes after an element's name and inside its role: not part of the name.
_STATE = re.compile(r"\([^()]*\)|\[[^\[\]]*\]")
_TAIL = re.compile(
    r",\s*(?:Secondary )?Actions?:.*$|,\s*(?:Value|Placeholder|Help|Description|Minimum|Maximum|"
    r"Protected|URL|Labels for|Position)\b.*$",
    re.IGNORECASE,
)
# Role words written for a role the tree names in the app's language or another way.
_ROLES = (
    {"text field", "textfield", "text box", "text-input", "text input", "文本栏", "文本框", "安全文本栏", "search field"},
    {"button", "按钮", "push button"},
    {"checkbox", "check box", "复选框", "toggle", "toggle button", "开关按钮", "switch"},
    {"link", "链接"},
)


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("‎", "")).strip().casefold()


def _name(text: str, number: str | None = None) -> str:
    """A label with the tree's states, attributes and (inside a longer label) the element's own number taken out."""
    text = _TAIL.sub("", _STATE.sub(" ", text.replace("‎", "")))
    words = _plain(text).split(" ")
    if number is not None and len(words) > 2 and number in words[:-1]:
        words.remove(number)  # "button 30 Submit" for element 30; never the last word ("button 9" is the key 9)
    return " ".join(w for w in words if w)


def _role_group(words: str) -> int | None:
    return next((i for i, group in enumerate(_ROLES) if words in group), None)


def _within(part: str, whole: str) -> bool:
    """``part`` inside ``whole``: as whole words where digits are involved ("1" is not in "button 12")."""
    if not any(c.isdigit() for c in part):
        return part in whole
    p, w = part.split(" "), whole.split(" ")
    return any(w[i : i + len(p)] == p for i in range(len(w) - len(p) + 1))


def labels_match(label: str, shown: str, number: str | None = None) -> bool:
    """Whether the label the model gave and the one the tree shows name the same element.

    The check exists for one mistake: a label's digits taken for an element number ("7" for the key
    7, which is element 9). So names must agree; what may differ is the tree's states in brackets,
    its attributes after a comma, the element's own number written into the label, and the role
    word (translated, or given alone: "text field" for "文本栏 (text-input) Name")."""
    want, have = _name(label, number), _name(shown)
    if not want or not have:
        return True
    # The tree quotes some button names, e.g. button "+". Compare the whole
    # name before the substring rules so "+" cannot match a quoted "++".
    def unquote(name):
        return re.sub(r'^((?:button|按钮) )"([^"]+)"$', r'\1\2', name)

    if unquote(want) == unquote(have):
        return True
    if _within(want, have) or _within(have, want):
        return True
    if " " in want and " " in have and want.split(" ", 1)[1] == have.split(" ", 1)[1]:
        return True  # same name, role word translated
    group = _role_group(want)
    if group is not None:  # only a role: it must be this element's role
        roles = {have.split(" ", 1)[0]} | {_plain(x) for m in _STATE.findall(shown) for x in m.strip("()[]").split(",")}
        return any(_role_group(r) == group for r in roles)
    return False


# ---- reading a plan ------------------------------------------------------------------------------


def _text(data: dict, name: str, *, strip: bool = True) -> str | None:
    value = data.get(name)
    if value is None:
        return None
    if not isinstance(value, str):
        raise InvalidStep(f"{name} must be a string")
    return (value.strip() if strip else value) or None


def _number(data: dict, name: str) -> float | None:
    value = data.get(name)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise InvalidStep(f"{name} must be a number")
    return float(value)


def read_step(data: object, tree: str | None) -> Step:
    """One step of the tool input, checked against the app's tree when steps name elements."""
    if not isinstance(data, dict):
        raise InvalidStep("a step must be an object")
    unknown = set(data) - set(STEP_SCHEMA["properties"])
    if unknown:
        raise InvalidStep(f"unknown fields {sorted(unknown)}")
    kind = data.get("kind")
    if kind not in KINDS:
        raise InvalidStep(f"kind must be one of {list(KINDS)}")
    title = _text(data, "title") or kind
    element = data.get("element")
    if isinstance(element, str) and re.fullmatch(r"0|[1-9][0-9]{0,7}", element):
        element = int(element)
    if element is not None and (isinstance(element, bool) or not isinstance(element, int) or element < 0):
        raise InvalidStep("element must be a whole number from the tree")
    # Typed text is typed as given, spaces included; a key name is read as written around them.
    label, direction = _text(data, "label"), _text(data, "direction")
    text = _text(data, "text", strip=kind != "type")
    at = data.get("at")
    if at is not None:
        if not isinstance(at, (list, tuple)) or len(at) != 2:
            raise InvalidStep("at must be [x, y]")
        at = (_number({"x": at[0]}, "x"), _number({"y": at[1]}, "y"))
        if at[0] < 0 or at[1] < 0:
            raise InvalidStep("at must be a point inside the screenshot")
    window = data.get("window")
    if isinstance(window, str) and re.fullmatch(r"0|[1-9][0-9]{0,7}", window):
        window = int(window)
    if window is not None and (isinstance(window, bool) or not isinstance(window, int) or window < 0):
        raise InvalidStep("window must be a whole number from the tree")
    risky = data.get("risky", False)
    if not isinstance(risky, bool):
        raise InvalidStep("risky must be true or false")
    asked = data.get("expect")
    if kind in ("click", "double_click") and text and asked in ("tree_text", {"kind": "tree_text"}):
        # The check's text written beside `expect`, not in it. A click has no text of its own, so it can be nothing else.
        asked, text = {"kind": "tree_text", "text": text}, None
    expect = _expect(asked)
    if kind in ("click", "double_click") and (element is None) == (at is None):
        raise InvalidStep(f"{kind} needs exactly one of element or at")
    if kind == "scroll" and (element is None) == (at is None):
        raise InvalidStep("scroll needs exactly one of element or at")
    if kind in ("key", "wait") and at is not None:
        raise InvalidStep(f"{kind} takes no at")
    if kind == "type" and at is not None:
        raise InvalidStep("type goes to an element or to the app's focused field, not to a point")
    if expect.kind == "region_change" and (at is None or kind not in ("click", "double_click", "scroll")):
        raise InvalidStep("region_change checks the pixels around `at`: only a click, double_click or scroll at a "
                          "point has one; use tree_text or screen_change")
    if kind in ("type", "key") and not text:
        raise InvalidStep(f"{kind} needs text")
    if kind == "type" and breaks_a_line(text) and sys.platform != "win32":
        raise InvalidStep("type text must be one line; press Return with a key step")
    if kind == "type" and any(ord(c) < 32 for c in _BREAKS.sub("", data["text"])):
        raise InvalidStep("type text takes no control characters; press Tab or Escape with a key step")
    if kind == "type" and has_lone_surrogate(data["text"]):
        raise InvalidStep(LONE_SURROGATE + ": send the whole character")
    if kind == "type" and type_length(data["text"]) > _most_chars(data["text"]):
        raise InvalidStep(f"type text is {type_length(data['text'])} characters, more than one step may type "
                          f"({_most_chars(data['text'])}): split it into several type steps, in order")
    if kind == "scroll" and direction not in DIRECTIONS:
        raise InvalidStep(f"scroll needs direction, one of {list(DIRECTIONS)}")
    pages = _number(data, "pages") or 1.0
    if kind == "scroll" and not 0 < pages <= MAX_PAGES:
        raise InvalidStep(f"pages must be in (0, {MAX_PAGES:g}]")
    seconds = _number(data, "seconds") or 0.0
    if kind == "wait" and (element is not None or not 0 < seconds <= MAX_WAIT):
        raise InvalidStep(f"wait takes no element and needs seconds in (0, {MAX_WAIT:g}]")
    if window is not None:
        if kind not in ("type", "key") or element is not None:
            raise InvalidStep("window is for type or key without an element")
        if tree is not None and (why := other_window(window, tree)) is not None:
            raise InvalidStep(why)
    corrected = ""
    if element is not None:
        if tree is not None:
            element = button_of_icon(tree, element, label)
        _check_element(element, label, tree)
        if kind in ("click", "double_click") and tree is not None:
            written = element
            element, label = _digit_key(title, element, label, tree)
            if element != written:
                corrected = f"; pressed element {element}, the key its title names, not element {written}"
        if kind == "type" and tree is not None:
            if (field := caption_fields(tree).get(element)) is not None:
                raise InvalidStep(f"type needs the text field (element {field}), not its caption")
    if kind in ("click", "double_click") and tree is not None and is_toggle(tree, element) and expect.kind != "tree_text":
        raise InvalidStep("a click on a checkbox, switch or radio button flips it each time: check it with tree_text "
                          "showing its new state")
    if kind in ("type", "key") and tree is not None and is_secret_field(tree, element):
        risky = True  # the user's policy: a password is typed only after the user said yes (gate.py)
    return Step(kind, title, expect, element, label, at, text, direction, pages, seconds, risky,
                data.get("risky") is False and not risky, window, corrected)


def _unsaid_check(typed: str) -> dict[str, str]:
    """The check of a step written without one: a text of several lines stands in no tree as it was typed."""
    if not typed.strip():
        return {"kind": "none"}
    return {"kind": "screen_change"} if breaks_a_line(typed) else {"kind": "tree_text", "text": typed}


def _expect(data: object) -> Expect:
    if isinstance(data, str):
        data = {"kind": data}
    if not isinstance(data, dict) or data.get("kind") not in EXPECT_KINDS:
        raise InvalidStep(f"expect.kind must be one of {list(EXPECT_KINDS)}"
                          ' (example: "expect":{"kind":"tree_text","text":"text 42"})')
    text = data.get("text")
    if data["kind"] == "tree_text":
        if not isinstance(text, str) or not text.strip():
            raise InvalidStep("tree_text needs text")
        return Expect("tree_text", text.strip())
    return Expect(data["kind"])


def _check_element(element: int, label: str | None, tree: str | None) -> None:
    if not label:
        raise InvalidStep("give `label` with `element`: the words after its number in the tree")
    if tree is None:
        return
    if not element_line(tree, element):
        raise InvalidStep(f"element {element} is not in the app's tree now; read the app again")
    shown = element_label(tree, element)
    if shown and not labels_match(label, shown, str(element)):
        raise InvalidStep(f"element {element} is {shown!r} in the tree, not {label!r}; find {label!r} in the tree and "
                          "use the number written in front of it")


def numbered(step: Step) -> bool:
    """Whether the step names an element or a window by a number the driver gave it, which a reset ends."""
    return step.element is not None or step.window is not None


_DIGITS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
_PRESS_DIGIT = re.compile(r"(?:press|click|tap|enter)(?: the)?(?: (key|digit|number|button))? ([0-9])", re.I)


def _digit(labels: list[str]) -> int | None:
    """The digit that is a button's whole name, in figures or in words ("button Seven, Visual label: 76"), or None."""
    for shown in labels:
        role, _, name = _name(shown.split(",")[0]).partition(" ")
        if role == "button" and (name in _DIGITS or re.fullmatch("[0-9]", name)):
            return _DIGITS.index(name) if name in _DIGITS else int(name)
    return None


def _digit_key(title: str, element: int, label: str | None, tree: str) -> tuple[int, str | None]:
    """The key a step titled "Press 1" presses, and its label. A model often takes the first row of a keypad's tree
    (7, 8, 9) for 1, 2, 3. The title is what the user is shown, so a step on another digit's key goes to the one
    button with the title's digit; with none or several of them it is refused. A title that is only a number changes
    nothing: it may count the plan's steps. "Enter digit 1" can mean the first digit of a code, so it is refused too."""
    wanted = _PRESS_DIGIT.fullmatch(title.strip())
    if wanted is None:
        return element, label
    digit, shown = int(wanted[2]), tree_labels(tree)  # with the role a heading gives a key
    if _digit(shown.get(element, [])) in (None, digit):
        return element, label
    if (wanted[1] or "key").lower() != "key":
        raise InvalidStep(f"the step is titled {title!r}, which can mean a place in a code, and its element is the key "
                          f"{element_label(tree, element)!r}; title the step with the key it presses, such as "
                          "'Press 7', and use the number written in front of that key in the tree")
    keys = [*islice(numbers_with(shown, lambda labels: _digit(labels) == digit), 2)]
    if len(keys) == 1:
        return keys[0], element_label(tree, keys[0])
    raise InvalidStep(f"the step is titled {title!r} and its element is the key {element_label(tree, element)!r}; "
                      f"find the key {_DIGITS[digit]} ({digit}) in the tree and use the number written in front of it")


def names_elements(data: object) -> bool:
    """Whether a tool input has steps that name elements, which are checked against a fresh tree."""
    steps = data.get("steps") if isinstance(data, dict) else None
    return isinstance(steps, list) and any(isinstance(s, dict) and s.get("element") is not None for s in steps)


def goes_to_focus(step: Step) -> bool:
    """Typing and keys with no element go to whatever has the focus, a dialog that just opened included."""
    return step.kind in ("type", "key") and step.element is None


_PRESSES = frozenset({"return", "space", "escape"})  # press the focused or default button, or close a dialog


def may_open_a_window(step: Step) -> bool:
    """A step that can open a dialog or move the focus out of the window: a click; Return, Space or
    Escape; a chord not known to only edit or move (cmd+o); text of several lines, which a terminal runs. A letter,
    a digit, Tab or an arrow stays where it is, and so does typing one line."""
    if step.kind == "type":
        return breaks_a_line(step.text)
    if step.kind in ("click", "double_click"):
        return True
    if step.kind != "key":
        return False
    try:
        name = normalize_chord(step.text or "")
    except ValueError:
        return True
    return name in _PRESSES or name in MAY_OPEN or ("+" in name and name not in SAFE_CHORDS and not is_typing(name))


_SELECT_ALL = frozenset({"super+a", "ctrl+a"})
_DELETES = frozenset({"delete", "backspace", "forwarddelete", "forward_delete"})


def selects_all(step: Step) -> bool:
    return step.kind == "key" and _key_name(step) in _SELECT_ALL


def deletes(step: Step) -> bool:
    return step.kind == "key" and step.element is None and _key_name(step) in _DELETES


def moves_the_focus(step: Step) -> bool:
    return step.kind == "key" and _key_name(step) in ("tab", "shift+tab")


def presses_the_focus(step: Step) -> bool:
    """Return, Space or Escape with no element: it presses the focused or default button, or closes a dialog."""
    return step.kind == "key" and step.element is None and _key_name(step) in _PRESSES


def unchecked_then_focus(before: list[Step], step: Step) -> bool:
    """A focus step while nothing has read the app since a step that may have opened a dialog.

    An element number keeps naming the one element it was read as (the driver's numbers are session
    identities, never reused), so a numbered step cannot land on a dialog; a focus step can. A
    tree_text or screen_change check reads the app (a dialog a screen_change opens is the runner's
    to catch); a wait, a scroll or typing in between reads nothing.
    """
    if not goes_to_focus(step):
        return False
    for earlier in reversed(before):
        if earlier.expect.kind != "none":
            return False
        if may_open_a_window(earlier):
            return True
    return False


_PLAN_ENDS = frozenset({"done", "summary"})


def read_plan(data: object, tree: str | None) -> Plan:
    """The plan in a tool input: every step is checked; the valid ones before the first invalid one run, except that a
    type step with more text than one may have, anywhere in the plan, stops all of it."""
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            raise InvalidStep("the arguments must be one JSON object") from None
    if not isinstance(data, dict):
        raise InvalidStep("the arguments must be one object")
    app = selector(data.get("app"))
    if app is None:
        raise InvalidStep("app must be the selector you passed to computer.app(...): its name, or an app_id number")
    raw = data.get("steps")
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_STEPS:
        raise InvalidStep(f"steps must be a list of 1 to {MAX_STEPS} steps")
    if isinstance(raw[-1], dict) and _PLAN_ENDS & set(raw[-1]):
        # A model often writes the plan's `done` and `summary` in its last step, which has no such fields.
        data = {name: raw[-1][name] for name in _PLAN_ENDS & set(raw[-1])} | data
        raw = [*raw[:-1], {name: value for name, value in raw[-1].items() if name not in _PLAN_ENDS}]
    done = data.get("done") is True
    summary = data.get("summary") if isinstance(data.get("summary"), str) else ""
    # The length of a type step's text does not depend on the screen, so it is checked for every step before any runs:
    # a plan with one step too long types nothing, rather than its first steps and then not the rest.
    for number, item in enumerate(raw, 1):
        if not (isinstance(item, dict) and item.get("kind") == "type" and isinstance(item.get("text"), str)):
            continue
        if has_lone_surrogate(item["text"]):
            raise InvalidStep(f"step {number}: {LONE_SURROGATE}: send the whole character; nothing was run")
        if type_length(item["text"]) > _most_chars(item["text"]):
            raise InvalidStep(f"{too_long(number, item['text'])}; nothing was run")
    steps, cut = [], ""
    unsaid: list[tuple[int, InvalidStep]] = []  # the steps with no `expect` at all
    for number, item in enumerate(raw, 1):
        try:
            if isinstance(item, dict) and "expect" not in item:
                try:
                    _expect(None)
                except InvalidStep as error:
                    unsaid.append((number, error))
                own = item.get("text") if item.get("kind") == "type" else None
                item = item | {"expect": _unsaid_check(own if isinstance(own, str) else "")}
            step = read_step(item, tree)
            if unchecked_then_focus(steps, step):
                raise InvalidStep(
                    f"it {step.kind}s into whatever has the focus, and since the last check a click or key may have "
                    "opened a dialog: give that step an expect")
            steps.append(step)
        except InvalidStep as error:
            cut = f"step {number} was invalid ({error}); it and the steps after it were not run"
            break
    for number, error in unsaid:
        # Typing is checked for its own text then, and any other step not at all, as the model may write itself; but
        # not where it or a step after it may do harm.
        if number <= len(steps) and any(may_do_harm(step, tree or "") for step in steps[number - 1:]):
            cut = f"step {number} was invalid ({error}); it and the steps after it were not run"
            del steps[number - 1:]
            break
    if not steps:
        raise InvalidStep(cut.replace(" it and the steps after it were not run", " nothing was run"))
    unchecked = any(steps[number - 1].expect.kind == "none" and steps[number - 1].kind != "wait" for number, _ in unsaid)
    return Plan(app, tuple(steps), cut, done and not cut, summary.strip(), unchecked)


# ---- the code each step runs ---------------------------------------------------------------------


def app_handle(app: str | int) -> str:
    """``computer.app("<app>")``, the one form Private mode lets through; an app reference (digits) as an integer.

    The driver binds ``computer.app(293)`` to the one running app list_apps or list_windows numbered 293,
    and reads ``computer.app("293")`` as a name that matches nothing (see app_selector).
    """
    from .app_selector import literal

    return f"computer.app({literal(app)})"


def _place(app: Selector, step: Step) -> str:
    return f"{app_handle(app)}.element({step.element})" if step.element is not None else app_handle(app)


def _at(step: Step) -> str:
    x, y = step.at
    return f"at=({x:g}, {y:g})"


def step_code(app: Selector, step: Step, *, quick: str = "") -> str | None:
    """The SDK code that carries out this step through the app's object input; None for a wait.

    ``quick`` supplies a bridge-only observation option for a click or a checked final key.
    PlanRun decides when the plan itself checks the result."""
    target = _place(app, step)
    window = "" if step.window is None else f", window={step.window}"
    match step.kind:
        case "click":
            if quick and step.element is not None:
                return f"{target}.click({quick})"
            return f"{target}.click()" if step.element is not None else f"{target}.click({_at(step)})"
        case "double_click":
            option = "ClickOption(count=2)"
            return f"{target}.click({option})" if step.element is not None else f"{target}.click({option}, {_at(step)})"
        case "type":
            enter = "paste" if breaks_a_line(step.text) else "type_text"
            return f"{target}.{enter}({json.dumps(step.text, ensure_ascii=False)}{window})"
        case "key":
            observation = f", {quick}" if quick else ""
            return f"{target}.press_key({json.dumps(step.text, ensure_ascii=False)}{window}{observation})"
        case "scroll":
            where = "" if step.element is not None else f", {_at(step)}"
            return f"{target}.scroll({json.dumps(step.direction)}{where}, pages={step.pages:g})"
    return None


def element_read_code(app: Selector, element: int) -> str:
    """A read of one element as the app shows it now: its own line (role, name, states, attributes), whole.

    The driver binds a number to the element it was first given for and reads that element live; the reply is
    "Element N:", "Tree: full" and the element's line, every time (computer-use 8f79c0b on Linux, 12-22: about
    25 ms, where a read of the whole window took 0.4-0.6 s).
    """
    return f"{app_handle(app)}.element({element}).read()"


_ELEMENT_READ_CODE = re.compile(r"\s*computer\.app\([^\n]*\)\.element\(\d+\)\.read\(\)\s*")


def is_element_read(code: str) -> bool:
    """Whether this code is a read of one element, as ``element_read_code`` writes it."""
    return bool(_ELEMENT_READ_CODE.fullmatch(code))


# A line by which the driver says that a read of the whole tree leaves something out.
LEFT_OUT = re.compile(r"^[+~]?[\t ]*(?:(?:Element \d+: )?Children\b(?![^:\n]*: 0/)[^\n]*(?:partial|offsets? [1-9])|"
                      r"(?:Window|Captured|Application)[^:\n]* tree partial:)", re.M)
# What the driver's error says of a read of a window that is no more.
WINDOW_GONE = ("Window identity no longer exists", "working window lifetime ended")


def read_code(app: Selector, window: int | None = None) -> str:
    """A read of the whole tree, of this window or of the one in front.

    On one connection the driver delivers a later read only as what changed since it last gave that
    scope ("Tree: diff") or "Tree: unchanged", and every action's reply carries an observation that
    moves that base. ``full=True`` asks for the whole tree, and changes nothing else about the read:
    it is the same capture, delivered whole (computer-use 8f79c0b, views/pipeline.py; its contract
    test test_mcp_default_diff_delivery.py).
    """
    of_window = "" if window is None else f", window={window}"
    return f"{app_handle(app)}.read(view=\"tree\", full=True{of_window})"
