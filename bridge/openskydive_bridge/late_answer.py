"""Whether an app has answered a click, from the list of its controls that the driver gives after it.

An app may answer after a second or two. Told before that that its click changed nothing, a model clicks again.
"""

import re
from collections.abc import Iterable

ANSWER_S = 3.0  # how long a window that shows nothing new after a click is read again

# A numbered line of a tree (its number, the rest), and one of a read that lists only what changed.
_NUMBERED = re.compile(r"^[+~ ]?\t*(?:[A-Za-z ]+: )?(\d+) (.*)", re.M)
_CHANGED = re.compile(r"^[+~]\t*(?:[A-Za-z ]+: )?(\d+) (.*)", re.M)
_FOCUS = re.compile(r"\(reports focus\) |, reports focus\b|\breports focus, ")
_GONE = "<unavailable>"  # the driver's word for a control that went away while the window was read


def lists_news(text: str, known: Iterable[str]) -> bool:
    """Whether a read lists a change of the app, not only which control has the focus or one that went away meanwhile.
    ``known``: the app's lists so far, newest first."""
    before = [dict(_NUMBERED.findall(_FOCUS.sub("", tree))) for tree in known]
    return any(next((tree[number] for tree in before if number in tree), None) != words
               for number, words in _CHANGED.findall(_FOCUS.sub("", text)) if _GONE not in words)
