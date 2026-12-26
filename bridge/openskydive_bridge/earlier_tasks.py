"""What the model still has of the tasks before the one it was just given.

A follow-up goes on in the same conversation, so each task brought along every window that the tasks before it had read, up
to 150,000 characters and 8 pictures: nine tasks in a row took a request from 16,000 to 137,000 tokens (12-26). By then the
windows show something else, and the driver gives a window whole again to the next task anyway (its patch 0057).

So when a new task begins, before its first model call, the earlier ones are cut down to what was asked, the calls that were
made, and their results, errors and notes (an outcome that is not confirmed, too). Window text and screenshots are left out,
and the new request says so (``EARLIER_NOTE``), once, instead of each result. A pause, a new instruction for a running task
and an instruction read right after its last model call are no new task: nothing is left out then.

A provider's cache holds a conversation up to its first change. What an earlier task was cut down to is never changed again,
so a new task changes only what the last one added, once, and the cache still holds everything before that.
"""

import re

from computer_use_agent.history import _HISTORY, _digest

from .live_brain import STEERING
from .preamble import request_in
from .protocol import MODES

EARLIER_NOTE = ("Of the earlier tasks in this conversation you have what was asked, your calls, and their results and errors. The "
                "window text and the screenshots of then are left out, because the screen may have changed since. If this "
                "request needs something they showed, read that window again. Use no window or element number from before "
                "this message.\n\n")
LEFT_OUT = "[window text left out]"
# What stays of one result beside its window text: what the code printed, mostly. Longer, it is window text that was printed.
# Its beginning and its end stay, since a result is often printed last.
KEEP_CHARS = 1_500
KEEP_NOTES = 4_000  # and of its errors, receipts and notes, which count apart
_CUT_DOWN = "openskydive_earlier_task"  # in a result's metadata: it is never cut down a second time
CUT = "[{size} characters left out]"

_HEADER = re.compile(r'(?:App: "|Window \d+[:,]|Element \d+:$)')
_TREE = "Tree: "
# A line that is surely the driver's: what it says before and after a window's elements, and an element under another one,
# which has a tab.
_WINDOW_LINE = re.compile(r"Tree: |AX: |Reported AX focus |[+~]? ?\t|Application menu:$|\d+ menu bar$|Menus unexpanded: |"
                          r"Native notes \(")
_ELEMENT = re.compile(r"[+~ ]?\d+ ")
# The driver's and the bridge's own lines: what a call did or did not do. A window's text is indented or begins with a number.
_SAID = re.compile(r"\(|(?:\w*Error|Effect|OUTCOME|SCOPE|Launch|Related observation|Original window)\b.*?:|Action\b|NOT SENT|Not run|"
                   r"Stopped|Traceback|Still frame|Discard all")


def leave_out(messages: list, plan_tool: str) -> bool:
    """Cuts the tasks before the newest request down, in place. Whether anything was."""
    now = _newest_request(messages)
    if now is None:
        return False
    plans = {call.id for m in messages[:now] if m.role == "assistant" for call in m.tool_calls or () if call.name == plan_tool}
    kept, changed = [], False
    for i, message in enumerate(messages[:now]):
        if message.role == "tool":
            if not (message.metadata or {}).get(_CUT_DOWN):
                text = _result(message, message.tool_call_id in plans)
                metadata = {**{k: v for k, v in (message.metadata or {}).items() if k != _HISTORY}, _CUT_DOWN: True}
                changed |= text != message.content
                message = message.model_copy(update={"content": text, "metadata": metadata})
        elif message.role == "user" and _is_picture(messages, i):
            changed = True
            continue
        elif message.role == "user" and isinstance(message.content, str):
            words = _words(message.content)
            if words != message.content:
                message, changed = message.model_copy(update={"content": words}), True
        kept.append(message)
    if not changed:
        return False
    request = messages[now]
    if isinstance(request.content, str):
        request = request.model_copy(update={"content": EARLIER_NOTE + request.content})
    messages[:] = [*kept, request, *messages[now + 1:]]
    return True


def _newest_request(messages: list) -> int | None:
    """Where the newest request is: a change to a running task, given after it, is part of its task."""
    for i in range(len(messages) - 1, -1, -1):
        message = messages[i]
        if message.role == "user" and not _is_picture(messages, i) and not (
                isinstance(message.content, str) and message.content.startswith(STEERING)):
            return i
    return None


def _is_picture(messages: list, i: int) -> bool:
    """A result's screenshots, which come in a user message right after it; never a picture the person gave."""
    content = messages[i].content
    return (i > 0 and messages[i - 1].role == "tool" and isinstance(content, list)
            and any(isinstance(block, dict) and block.get("type") == "image_url" for block in content))


def _words(text: str) -> str:
    """A request without what was put before it: the list of apps running then and the mode's instructions."""
    text = text.removeprefix(EARLIER_NOTE)
    return next((words for mode in MODES if (words := request_in(mode, text)) is not None), text)


def _result(message, plan: bool) -> str:
    content = message.content
    if not isinstance(content, str):
        content = "\n".join(b["text"] for b in content if isinstance(b, dict) and isinstance(b.get("text"), str))
        spans = None
    else:
        spans = _known_trees(message)
    shorter = (lambda text: text) if plan else _shorter  # a plan's report says what each step did
    out, rest, at = [], "", 0
    for start, end in _trees(content) if spans is None else spans:
        out += [shorter(rest + content[at:start]), LEFT_OUT]
        rest, at = _not_the_windows(content[start:end]), end
    return "".join([*out, shorter(rest + content[at:])])


def _not_the_windows(tree: str) -> str:
    """The lines among a window's that are not surely the driver's: what the code printed may stand right after the window's
    last line, and it can be the only word of what was sent."""
    kept, element = [], False
    for line in tree.split("\n")[1:]:  # after the header
        if not element and _ELEMENT.match(line):
            element = True  # the window itself, the one element without a tab
        elif line.strip() and not _WINDOW_LINE.match(line):
            kept.append(line)
    return "".join(f"\n{line}" for line in kept)


def _known_trees(message) -> list[tuple[int, int]] | None:
    """Where the window texts are, as computer-use noted when the result came (history.py)."""
    history = (message.metadata or {}).get(_HISTORY)
    if not history or not history["observations"] or history["digest"] != _digest(message.content):
        return None
    return [(start, end) for start, end, _ in history["observations"]]


def _trees(text: str) -> list[tuple[int, int]]:
    """The same for a result that has no such note (the first look, a plan's report, a result that the bridge put a note
    before): from a window's header, with a tree after it, to the next empty line. The driver ends a window with one; what
    comes after it may be printed by the code, so it stays."""
    spans, header, tree, at = [], None, False, 0
    for line in [*text.splitlines(keepends=True), ""]:
        if header is None:
            if _HEADER.match(line.rstrip("\n")):
                header = at
        elif not line.strip() or _SAID.match(line):
            if tree:
                spans.append((header, at))
            header, tree = None, False
        elif line.startswith(_TREE):
            tree = True
        at += len(line)
    return [(a, a + len(text[a:b].rstrip("\n"))) for a, b in spans]


def _shorter(text: str) -> str:
    """What a call said, with only the beginning and the end of what its code printed."""
    if len(text) <= KEEP_CHARS:
        return text
    lines = [(line, bool(_SAID.match(line))) for line in text.splitlines(keepends=True)]
    size = {kind: sum(len(line) for line, said in lines if said == kind) for kind in (True, False)}
    room, seen = {True: KEEP_NOTES // 2, False: KEEP_CHARS // 2}, {True: 0, False: 0}
    out, cut = [], 0
    for line, said in lines:
        start, half = seen[said], room[said]
        seen[said] += len(line)
        head = line[:max(0, half - start)]
        tail = line[max(len(head), size[said] - half - start):]
        gone = len(line) - len(head) - len(tail)
        if gone and not cut:
            out += [head, "" if not head or head.endswith("\n") else "\n", CUT, "\n"]
        else:
            out.append(head)
        out.append(tail)
        cut += gone
    return "".join(cut and part == CUT and CUT.format(size=cut) or part for part in out)
