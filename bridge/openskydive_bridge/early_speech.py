"""Acting while the person still speaks: their words so far, and what may run before they have finished.

A task can start on the first words of a sentence. Until the sentence ends, the agent may open and switch apps, open a
page, read and scroll, and nothing else. This rule only refuses: every call it lets through is still asked about by the
bridge's Authorizer like any other.
"""

import ast
import asyncio
import re
from typing import Mapping

from .gate import risky_words

EARLY_VARIABLE = "OPENSKYDIVE_EARLY_START"
SPEAKING = ("The person is still speaking. Their words so far: \"{words}\". Do a first step now only if these words "
            "already make it certain; otherwise call listen again.")
FINISHED = "The person has finished speaking. The whole request: \"{words}\". Do all of it, then answer."
NOT_YET = ("Not run: the person is still speaking. Until they finish you may only open or switch apps, open a page "
           "(one click, titled \"Open ...\"), read and scroll. Call listen for the rest of the request.")
STARTED = ("[STARTED EARLY] The person is still speaking, and these are only their first words. If they already make a "
           "first step certain, such as opening an app or a page, do that step now. Otherwise call listen, which "
           "returns when more words come. Do nothing if they are not asking for something on this computer, or if "
           "they ask you not to do it. Never finish before listen says that the person has finished.\n\n")
_OPENS = re.compile(r"^\s*(?:(?:open|show|go to|switch to|view|browse|visit|bring up)\b|打开|显示|进入|切换到|查看|浏览)", re.I)
_LOOKS = frozenset({"read", "scroll"})
_PLAIN = (ast.Module, ast.Expr, ast.Assign, ast.Call, ast.Attribute, ast.Name, ast.Constant, ast.keyword, ast.UnaryOp,
          ast.USub, ast.List, ast.Tuple, ast.Load, ast.Store)


def _plain(text: str) -> str:
    return " ".join(text.casefold().split())


def early_start(env: Mapping[str, str]) -> bool:
    """Whether a spoken task starts on its first words; off unless the variable says 1."""
    return (env.get(EARLY_VARIABLE) or "").strip() == "1"


class SpokenSoFar:
    """One sentence that started a task: words are added until ``finish`` closes it."""

    def __init__(self, words: str) -> None:
        self.words = words
        self.open = True
        self._told = _plain(words)
        self._changed = asyncio.Event()
        self._listeners = 0

    def hear(self, words: str) -> None:
        if self.open and _plain(words) != _plain(self.words):
            self.words = words
            self._changed.set()

    def finish(self, words: str) -> bool:
        """The whole sentence; whether a listener takes it. If none does, the caller has to pass it on."""
        self.words, self.open = words, False
        self._changed.set()
        return self._listeners > 0

    async def more(self) -> str:
        """Waits for words the agent has not been told, or for the end of the sentence."""
        self._listeners += 1
        try:
            while self.open and _plain(self.words) == self._told:
                self._changed.clear()
                await self._changed.wait()
        finally:
            self._listeners -= 1
        self._told = _plain(self.words)
        return (SPEAKING if self.open else FINISHED).format(words=self.words)


def _is_app(node: ast.AST, apps: set[str]) -> bool:
    match node:
        case ast.Name(id=name):
            return name in apps
        case ast.Call(func=ast.Attribute(value=ast.Name(id="computer"), attr="app"), args=[ast.Constant()], keywords=[]):
            return True
    return False


def _clicks(call: ast.Call, apps: set[str]) -> int | None:
    """How many clicks this call makes, or None when it is not one of the calls allowed early."""
    match call.func:
        case ast.Name(id="print"):
            return 0
        case ast.Attribute(value=ast.Name(id="computer"), attr="list_apps"):
            return 0
        case ast.Attribute(attr=method, value=target) if _is_app(target, apps):
            return 0 if method in _LOOKS else 1 if method == "click" else None
    return 0 if _is_app(call, apps) else None


def runs_early(title: str, code: str) -> str | None:
    """Why this call has to wait until the person has finished, or None when it may run now."""
    try:
        nodes = list(ast.walk(ast.parse(code)))
    except SyntaxError:
        return NOT_YET
    if not all(isinstance(node, _PLAIN) for node in nodes):
        return NOT_YET
    apps = {target.id for node in nodes if isinstance(node, ast.Assign) and _is_app(node.value, set())
            for target in node.targets if isinstance(target, ast.Name)}
    calls = [node for node in nodes if isinstance(node, ast.Call)]
    called = {id(call.func) for call in calls}
    clicks = [_clicks(call, apps) for call in calls]
    if None in clicks or any(isinstance(node, ast.Attribute) and id(node) not in called for node in nodes):
        return NOT_YET
    clicked = sum(n for n in clicks if n is not None)
    if clicked and (clicked > 1 or not _OPENS.match(title) or risky_words(title)):
        return NOT_YET
    return None
