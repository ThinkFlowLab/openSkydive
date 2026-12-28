import re

from computer_use_agent.history import _HISTORY, _digest, trim_screenshots, trim_tool_text
from computer_use_agent.rails import _context_watermark

from .earlier_tasks import _known_trees, _trees
from .plan_runner import TREE_CUT
from .window_frames import app_of

LONG = 90_000
LEAST = 0.5
PICTURES = 4
IN_USE = 2
_SHOWN = re.compile(r"^Window (\d+)[:,](?!.*(?:not expanded|outside read scope)\))", re.MULTILINE)
_DROPPED = "of this earlier observation were dropped"


def _header(tree: str) -> str:
    return tree.partition("\n")[0]


def _find_trees(message) -> None:
    text = message.content
    if _known_trees(message) is not None or _DROPPED in text:
        return
    if trees := [(start, end, None) for start, end in _trees(text) if app_of(_header(text[start:end]))]:
        message.metadata[_HISTORY] = {"digest": _digest(text), "observations": trees}


def _reads(message) -> list[tuple]:
    out = []
    for start, end in _known_trees(message) or ():
        tree = message.content[start:end]
        full = tree.partition("\nTree: ")[2].startswith("full\n") and TREE_CUT not in message.content
        out += [(app_of(_header(tree)), window, full) for window in _SHOWN.findall(tree)]
    return out


def _in_use(replies: list) -> set[int]:
    apps, whole, keep = [], set(), set()
    for index in range(len(replies) - 1, -1, -1):
        for app, window, full in reversed(_reads(replies[index])):
            if app not in apps and len(apps) < IN_USE:
                apps.append(app)
            if app in apps and (app, window) not in whole:
                keep.add(index)
                if full:
                    whole.add((app, window))
    return keep


def _size(messages: list) -> int:
    return _context_watermark(messages)["est_tokens"]


def shorten(messages: list) -> bool:
    replies = [i for i, m in enumerate(messages) if m.role == "tool" and isinstance(m.content, str)]
    if not replies:
        return False
    read = messages[:max(i for i, m in enumerate(messages) if m.role == "assistant")]
    before = _size(read)
    trim_screenshots(read, PICTURES)
    for i in replies:
        _find_trees(messages[i])
    keep = {replies[n] for n in _in_use([messages[i] for i in replies])}
    cut = [i for i in replies if i < len(read) and i not in keep and _reads(messages[i])]
    part = [messages[i] for i in cut] + [messages[replies[-1]]]
    trim_tool_text(part, 0)
    for i, message in zip(cut, part):
        read[i] = message
    if before - _size(read) < _size(messages) * LEAST:
        return False
    messages[:len(read)] = read
    return True
