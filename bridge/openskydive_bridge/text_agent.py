"""Copy, paste, undo, save and the like in an app that is no browser: only where they are about text, else for the model."""

import re
import sys
from dataclasses import replace

from .aimed_agent import AimedAgent, look, window_read
from .authorizer import Authorizer
from .instant import InstantStep, supports_press_key_observe_none
from .instant_agent import InstantAgent, LeftToTheAgent, WindowNotFound
from .password_fields import _around, _lines
from .plan_steps import TooMuch, _innermost_focus, tree_words
from .runs_commands import role_of
from .secret_fields import _WHOLE, shows_a_secret

_MODAL = re.compile(r"(?m)^Window \S+: .*\((?:[^()]*, )?modal\b[^()]*\); window=")  # a sheet or a dialog of the app that waits for an answer
_ROLE = re.compile(r"([^(]+) \(([^()]*)\)")  # and its states
_DIALOGS = ("dialog", "file chooser", "alert")  # Enter there presses the button that is already chosen
_WITH_LINES = frozenset({"text area", "text entry area", "文本区域", "文本输入区", "document", "文档", "text"})


def keeps_text(tree: str, begins_lines: bool) -> bool:
    """Whether this window shows no field for a password and no dialog and, for a new line, has the keyboard in a text with lines."""
    if not _WHOLE.search(tree) or _MODAL.search(tree) or shows_a_secret(tree):
        return False
    return not begins_lines or _in_lines(tree)


def _in_lines(tree: str) -> bool:
    try:
        words, at = tree_words(tree), _innermost_focus(tree)
    except TooMuch:
        return False
    if at is None or role_of(next(iter(words.values())), _DIALOGS):
        return False
    shown = _ROLE.match(words[at])
    if shown is None or "text-input" not in shown[2].split(", "):
        return False
    role = shown[1].strip().casefold()
    return role in _WITH_LINES or role == "text field" and _scrolls(tree, at)


def _scrolls(tree: str, element: int) -> bool:
    """Linux calls a text of many lines a field too; it is one that scrolls."""
    lines = _lines(tree)
    around = _around(lines, element) or []
    return len(around) > 1 and any(role_of(words, ("scroll area", "scroll pane")) for words in tree_words(lines[around[-2][1]]).values())


def _press(app: str, chord: str, window: str, observe: bool) -> str:
    """One literal call: the Authorizer reads the shortcut and its window from it, and asks on Windows."""
    unseen = "" if observe else ', observe="none"'
    return f"computer.app({app!r}).press_key({chord!r}, window={window}{unseen})"


class TextAgent(InstantAgent):
    """Looks at the window first, and again right before the keys go, also after a question."""

    async def _ready(self, step: InstantStep, authorize: Authorizer) -> InstantStep | str:
        self._authorize, self._lookup = authorize, step
        if (place := await self._place()) is None:
            raise WindowNotFound("unsure")
        self._found = place
        self._still_in_front, self._recheck_target = self._recheck_target, self._still_there
        app, window, _ = place
        observe = sys.platform == "win32" or not supports_press_key_observe_none()  # what openSkydive adds is not asked about
        return replace(step, code=_press(app, step.text[1], window, observe), skip_postwrite_observe=not observe)

    async def _still_there(self) -> str | None:
        if (why := await self._still_in_front()) is not None:
            return why
        if await self._place() != self._found:
            return LeftToTheAgent("done.unsure")
        return await self._still_in_front()

    async def _place(self) -> tuple[str, str, str] | None:
        """The driver's name of the app, its number of the window, and the line that says both; None where it is not for text."""
        step, target = self._lookup, self._lookup.target
        begins_lines = step.text[0].begins_lines
        if not await self._authorize.takes_text(target.app, target.program or target.app, begins_lines=begins_lines):
            return None
        seen, read_from = window_read(await look(self._desktop, self._worker, self._authorize, step.code), step)
        if read_from is None or not keeps_text(seen, begins_lines):
            return None
        self._authorize.saw(seen)
        return read_from[1], read_from[2], read_from[0]


def agent_for(step: InstantStep) -> type[InstantAgent]:
    if step.text is not None:
        return TextAgent
    return InstantAgent if step.aim is None else AimedAgent
