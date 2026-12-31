"""Whether an app has answered a click, from the window's picture and the list of its controls before and after it.

An app may answer after a second or two. Told before that that its click changed nothing, a model clicks again.
"""

import base64
import re
from collections.abc import Iterator, Mapping, Sequence

from .pixels import Unreadable, compare, decode
from .tree_lines import elements_on
from .window_frames import RULERS

# When a window that shows no answer yet is read again: seconds after the click, at the earliest.
READ_AGAIN_AT = (1.5, 3.0)
# The largest part of a window that a control's own new look, under the pointer or with the focus, takes up.
OWN_LOOK = 0.12

# What the driver writes of a control that says nothing of what the app did: the focus, and the memory of a tab in Chrome.
_ASIDE = re.compile(r"\(reports focus\) |, reports focus\b|\breports focus, | - Memory usage - [\d.]+ [KMG]B")
_GONE = "<unavailable>"  # a control that went away while the window was read


def changed_part(before: str, after: str) -> float:
    """How much of a window's picture (base64) the box around all that changed takes up. 0: nothing, or a caret."""
    if before == after:
        return 0.0
    try:
        old, new = decode(base64.b64decode(before)), decode(base64.b64decode(after))
        change = compare(old, new)
    except Unreadable:
        return 1.0
    if not change.comparable:
        return 1.0
    if not change.changed or change.bbox is None:
        return 0.0
    left, top, right, bottom = change.bbox
    # Windows can recolour just the one-pixel focus border inside the driver's rulers.
    if (change.bbox == (0, 0, new.width - RULERS[0], new.height - RULERS[1])
            and change.pixels == 2 * (right + bottom) - 4
            and not compare(old, new, (1, 1, right - 1, bottom - 1)).pixels):
        return 0.0
    return (right - left) * (bottom - top) / (new.width * new.height)


def worth_showing(before: str, taken: Sequence[str]) -> list[int]:
    """Which of a window's pictures, taken one after another, to show to someone who has seen ``before``: each look that is
    new, once, or the last picture when none is."""
    news = [n for n, picture in enumerate(taken) if changed_part(before, picture)]
    return [n for n in news if n + 1 not in news or changed_part(taken[n], taken[n + 1])] or list(range(len(taken)))[-1:]


def _on(line: str) -> Iterator[tuple[str, str]]:
    return ((str(e.number), _ASIDE.sub("", e.words)) for e in elements_on(line) if e.at is not None and _GONE not in e.words)


def controls(text: str) -> dict[str, str]:
    """What a list says of each control in it."""
    return {number: words for line in text.splitlines() for number, words in _on(line)}


def lists_news(text: str, known: Mapping[str, str]) -> bool:
    """Whether a read lists a control that is not ``known`` or says something else than was."""
    whole = "\nTree: full" in f"\n{text}"
    for line in text.splitlines():
        for number, words in _on(line) if whole or line.startswith(("+", "~")) else ():
            # A whole list after the driver numbered the window anew has no number in common with the one before.
            if known.get(number) != words and (number in known or not whole):
                return True
    return False
