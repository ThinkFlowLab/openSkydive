"""Acting while the person still speaks: their words so far, and which steps wait until they have finished.

A task can start on the first words of a sentence. Until the sentence ends the agent may do anything it can correct
later. A final step (one the gate would ask about, or a press of Return) waits. This rule only refuses: every call it
lets through is still asked about by the bridge's Authorizer like any other.
"""

import ast
import asyncio
import re
import time
from typing import Mapping

from .gate import needs_confirmation

EARLY_VARIABLE = "OPENSKYDIVE_EARLY_START"
NEW_WORDS = 5  # this many new words are passed on at once,
PAUSE_S = 0.6  # and fewer once the person has said nothing more for this long
SPEAKING = ("The person is still speaking. Their words so far: \"{words}\". Decide on these words alone, whatever you did "
            "before. If they tell this computer to open or select something that you can see (the last word may be cut off) "
            "and it is not done, do it now, and do not wait for the rest. If they speak to somebody else, tell of the past, "
            "say not to, or name no step yet, call listen.")
FINISHED = ("The person has finished speaking. The whole request: \"{words}\". Do all that it asks for and nothing else, then "
            "answer. If it only says not to do something, or is meant for another person, open and change nothing: answer in "
            "one short sentence.")
NOT_YET = ("Not run: the person is still speaking, and a step that sends, submits, deletes, pays or presses Return "
           "waits until they finish. Do another useful step, or call listen.")
STARTED = ("[STARTED EARLY] The person is still speaking, and you get their words as they come. If they ask you for "
           "something that needs an app or a page, open it now, even though the sentence is cut off: that is all you "
           "need to know for the first step. If their words say not to, tell of the past, or are meant for another "
           "person, do nothing and call listen. Take each later step as soon as its words have come; until then call listen. Answer "
           "only after listen says that they have finished.\n\n")
NUMBER_NOT_YET = ("Not run: the person is still speaking, and a number they are saying may go on. Enter no digits until they "
                  "finish. Do another useful step, or call listen.")
_ENTERS = re.compile(r"(?:^|; *)(?:(?:type|press|enter|click|tap|key|input|calculate|add|键入|输入|按)[^;]*?)?\d", re.I)
_TYPES_DIGIT = re.compile(r"type_text\([^\n]*\d")
_KEYS = ("press_key", "perform_action")
_TYPES = (*_KEYS, "type_text")
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
_RETURN = re.compile(r"(?:^|[+_\- ])(?:return|enter)$|^AXConfirm$", re.I)


def early_start(env: Mapping[str, str]) -> bool:
    """Whether a spoken task starts on its first words; off unless the variable says 1."""
    return (env.get(EARLY_VARIABLE) or "").strip() == "1"


def is_final(title: str, code: str) -> bool:
    """Whether this step waits for the end of the sentence. Return counts: in many apps it sends what was typed."""
    return needs_confirmation(title, code) or _presses_return(code)


def enters_number(title: str, code: str) -> bool:
    """Whether this step enters digits, by its title (a keypad's keys are clicked by element number) or its typed text."""
    return _ENTERS.search(title) is not None or _TYPES_DIGIT.search(code) is not None


def _presses_return(code: str) -> bool:
    try:
        nodes = list(ast.walk(ast.parse(code)))
    except SyntaxError:
        return True
    everywhere = [node for node in nodes if isinstance(node, ast.Constant)]
    if _hidden_typing(nodes):
        return True
    for node in nodes:
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        given = [*node.args, *(keyword.value for keyword in node.keywords)]
        # A value the call does not spell out may be any string of the code.
        values = given if all(isinstance(value, ast.Constant) for value in given) else everywhere
        texts = [value.value for value in values if isinstance(value, ast.Constant) and isinstance(value.value, str)]
        if node.func.attr in _KEYS and any(_RETURN.search(text.strip()) for text in texts):
            return True
        if node.func.attr == "type_text" and any("\n" in text or "\r" in text for text in texts):
            return True
    return False


def _hidden_typing(nodes: list[ast.AST]) -> bool:
    """Whether a typing method is reached or given its text in a way the code does not show."""
    direct = {id(node.func) for node in nodes if isinstance(node, ast.Call)}
    for node in nodes:
        if isinstance(node, ast.Constant) and node.value in _TYPES:
            return True
        if isinstance(node, ast.Attribute) and node.attr in _TYPES and id(node) not in direct:
            return True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in _TYPES:
            given = [*node.args, *(keyword.value for keyword in node.keywords)]
            if any(isinstance(part, ast.Call) for value in given for part in ast.walk(value)):
                return True
    return False


def _plain(text: str) -> str:
    return " ".join(text.casefold().split())


def _length(text: str) -> int:
    """Words, with each Chinese, Japanese or Korean character counted as one."""
    return len(_CJK.findall(text)) + len(_CJK.sub(" ", text).split())


# What takes back or limits what was said just before it. Without one, the rest of a sentence only adds to it.
_TAKES_BACK = re.compile(r"\b(?:no|not|don'?t|wait|actually|instead|rather|sorry|scratch|cancel|stop|never|correction|mean|keep|"
                         r"except|but|only|leave|without|skip|unless)\b|不|别|除了|等等|算了|取消", re.I)


class SpokenSoFar:
    """One sentence that started a task: words are added until ``finish`` closes it."""

    def __init__(self, words: str) -> None:
        self.words = words
        self.open = True
        self._told = _plain(words)
        self._heard_at = time.monotonic()
        self._changed, self._over = asyncio.Event(), asyncio.Event()
        self._listeners = 0
        self._first = True  # nobody has listened yet: a pause after the first words alone is worth a decision too

    def hear(self, words: str) -> None:
        if self.open and _plain(words) != _plain(self.words):
            self.words, self._heard_at = words, time.monotonic()
            self._changed.set()

    def finish(self, words: str) -> bool:
        """The whole sentence; whether a listener takes it. If none does, the caller has to pass it on."""
        self.words, self.open = words, False
        self._changed.set()
        self._over.set()
        return self._listeners > 0

    async def over(self) -> str:
        """The whole sentence, once the person has finished it."""
        await self._over.wait()
        return self.words

    def only_adds(self, words: str) -> bool:
        """Whether the whole sentence takes back nothing the agent was told of it."""
        return len(_TAKES_BACK.findall(words)) <= len(_TAKES_BACK.findall(self._told))

    def _wait_s(self) -> float | None:
        """How much longer the listener waits for more words; None: until some come."""
        words = _plain(self.words)
        if words == self._told and not self._first:
            return None
        if _length(words) - _length(self._told) >= NEW_WORDS:
            return 0.0
        return max(0.0, self._heard_at + PAUSE_S - time.monotonic())

    async def more(self) -> str:
        """Waits for a few words the agent has not been told, a pause after fewer, or the end of the sentence."""
        self._listeners += 1
        try:
            while self.open and (wait := self._wait_s()) != 0.0:
                self._changed.clear()
                try:
                    await asyncio.wait_for(self._changed.wait(), wait)
                except TimeoutError:
                    break
        finally:
            self._listeners -= 1
        self._told, self._first = _plain(self.words), False
        return (SPEAKING if self.open else FINISHED).format(words=self.words)
