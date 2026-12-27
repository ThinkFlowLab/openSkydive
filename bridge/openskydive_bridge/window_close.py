import ast
import re
from dataclasses import dataclass
from enum import Enum, auto

from .confirmation import instruction
from .kept_names import KeptNames
from .messages import Message


class Close(Enum):
    ABSENT = auto()
    UNCERTAIN = auto()


@dataclass(frozen=True)
class WindowClose:
    app: str
    risky: bool

    def question(self, step: str) -> str:
        if self is NO_CLOSE:
            return step
        if self.app:
            return Message("ask.closesWindow", step=instruction(step), app=self.app)
        return Message("ask.unknownWindow", step=instruction(step))


NO_CLOSE = WindowClose("", False)


def _takes_close(node: ast.AST) -> bool:
    match node:
        case ast.Attribute(attr="close_window"):
            return True
        case ast.Call(func=ast.Name(id="getattr"), args=[_, ast.Constant(value="close_window"), *_]):
            return True
    return False


def _direct(call: ast.Call) -> int | str | Close:
    match call:
        case ast.Call(args=[ast.Constant(value=int())], keywords=[]):
            pass
        case ast.Call(args=[], keywords=[ast.keyword(arg="window", value=ast.Constant(value=int()))]):
            pass
        case _:
            return Close.UNCERTAIN
    match call.func:
        case ast.Attribute(value=ast.Call(func=ast.Attribute(value=ast.Name(id="computer"), attr="app"),
                                          args=[ast.Constant(value=str() | int() as app)], keywords=[])):
            return app
    return Close.UNCERTAIN


def close_target(code: str, kept: KeptNames) -> int | str | Close:
    if kept.used_by(code) and any(_closes(step.code) is not Close.ABSENT for step in kept.stored):
        return Close.UNCERTAIN
    return _closes(code)


def _closes(code: str) -> int | str | Close:
    if code.isascii() and "close_window" not in code and "getattr" not in code:
        return Close.ABSENT
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError):
        return Close.UNCERTAIN
    closes = [node for node in ast.walk(tree) if _takes_close(node)]
    if not closes:
        return Close.ABSENT
    match tree.body:
        case [ast.Expr(value=ast.Call() as call), *_] if closes == [call.func]:
            return _direct(call)
    return Close.UNCERTAIN


def requested_close(words: str, app: str) -> bool:
    match = re.fullmatch(r"(?:(?:please )?close |(?:请)?关闭 *)(.+?)[.。!！]?", words.strip(), re.I)
    if not match:
        return False
    target = match[1].casefold()
    return target == app.casefold() or {target, app.casefold()} == {"calculator", "计算器"}
