"""A task that ends on a window just closed, with nothing looked at since: its answer rests on nothing seen.

Seen in Notepad, asked to write three lines: the model closed the window it had just opened, and said it had written them.
The driver says that the window of a step is gone and that it shows no other. When that is the last thing the brain was given,
it is told so, once, and answers again: it does what is missing or says what is not done. No question to the user.

Gone is one rule for every app: the driver saw the window end, or after the action finds it no longer among the app's
windows. The second is all there is for an app that hides its window when it is closed, as Windows' Store apps do
(Calculator); how far the hiding is by then decides which of two ways the driver says it. It may say
so too when Windows failed to list the windows, so the note claims no more than that the window cannot be found.

A task that only closes a window ends the same way and is done. Those are left alone: the user's words are an order to close
(``close_app.asked``) an app that this task met, or in the whole task no window was opened and nothing was typed. By the words
alone "打开记事本写三行字再关掉" is such an order too, for an app called "打开记事本写三行字再": the apps tell.
"""

import re
from typing import Any

from . import close_app
from .element_labels import result_text

# For the model that runs the task, in English as its other notes. It names no app: nothing new leaves the computer.
CLOSED_LAST = (
    "Before you finish: the window of your last action has closed or can no longer be found, and you have looked at "
    "nothing since. Your answer cannot rest on what that window showed before. Compare what the user asked for with what "
    "your actions really did. If something is missing, do it now, or say plainly that it is not done. If the user only wanted a window "
    "closed or hidden, or everything was done before that, open nothing again: just give your answer.")

# Whole lines of the driver's: an element's text stands behind its number and in quotes.
_GONE = re.compile(
    # It ended:
    r"^(?:After action: .* )?Original window(?: lifetime)?: closed\.(?:$| Other windows are listed without expansion\.$)"
    # or the app has no window in the complete list after the action, or has others and not this one.
    r"|^(?:Observable working window: unavailable\.|Current catalogue: no observable windows\.)\n"
    r"(?:(?!(?:Window .*, )?App: |After action: ).*\n)*After action: .*; catalogue complete\."
    r"|^After action: .*; catalogue complete\. Original window: absent from this catalogue; lifetime unconfirmed\. "
    # or it was refused the look after the action, as the app has no window left. This line stands without a receipt.
    r"|^(?P<refused>Related observation \[unavailable\] for .*: the observed running application no longer has an available "
    r"window)$", re.M)
_LAUNCHED = re.compile(r"^Launch: ", re.M)
_SHOWN = re.compile(r"^Tree: (?!not expanded)", re.M)
_APP = re.compile(r'^(?:Window [^\n"]*, )?App: "([^"\n]+)"', re.M)  # where each receipt or read begins
_WINDOW = re.compile(r"^\d+ \S+ (?:\([^)\n]*\) )?(.+?)(?:, Secondary Actions: .*)?$", re.M)  # a tree's first line, not indented
_TYPES = re.compile(r"\.(?:type_text|paste)\s*\(")
_USES = re.compile(r"""\.app\(\s*(["'])([^"'\n]+)\1""")


class ClosedLast:
    """What one task's results say of it, in their order."""

    def __init__(self) -> None:
        self._gone = False  # the last result left its window gone and showed no other
        self._worked = False  # a window was opened for the task, or something typed
        self._told = False
        self._apps: set[str] = set()  # the names of the apps it met: the steps', the driver's, and those in window titles

    def ran(self, code: str) -> None:
        """This code ended in the driver, whether or not it went through."""
        self._worked = self._worked or _TYPES.search(code) is not None
        self._apps.update(close_app.plain(name) for _quote, name in _USES.findall(code))

    def saw(self, result: Any) -> None:
        """A result the brain is given: a step's as the driver gave it, or the text of a read of run_plan's."""
        text = result_text(result)
        self._worked = self._worked or _LAUNCHED.search(text) is not None
        self._apps.update(map(close_app.plain, _APP.findall(text)))
        for title in _WINDOW.findall(text):  # "Untitled - Notepad": the app's name in the user's language stands last
            self._apps.update(map(close_app.plain, (title, re.split(r" [-–—] ", title)[-1])))
        if gone := list(_GONE.finditer(text)):
            receipt = gone[-1].start()
            if gone[-1]["refused"] is None:  # the app's other window may be shown before the line, in the same receipt
                receipt = max((match.start() for match in _APP.finditer(text, 0, receipt)), default=receipt)
            self._gone = _SHOWN.search(text, receipt) is None
        elif text and not (isinstance(result, dict) and result.get("isError")):
            self._gone = False

    def note(self, words: str) -> str | None:
        """What to tell the brain that gave its answer now; once in a task. ``words``: the user's last."""
        if self._told or not (self._gone and self._worked) or (
                not self._apps.isdisjoint(close_app.asked(words))):
            return None
        self._told = True
        return CLOSED_LAST
