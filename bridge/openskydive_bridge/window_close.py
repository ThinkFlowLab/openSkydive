import ast
import re
from dataclasses import dataclass
from enum import Enum, auto

from .confirmation import instruction
from .gate import input_taken, takes_over_input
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


# All that code may be made of to be known to only close windows. What is not listed is not known.
_PLAIN = (ast.Module, ast.Assign, ast.Expr, ast.For, ast.If, ast.Constant, ast.Name, ast.Attribute, ast.Call, ast.keyword,
          ast.List, ast.Tuple, ast.Subscript, ast.JoinedStr, ast.FormattedValue, ast.Compare, ast.BoolOp, ast.UnaryOp,
          ast.expr_context, ast.cmpop, ast.boolop, ast.unaryop)
_CLOSES = frozenset({"close_window", "focus"})  # bringing a window to the front changes nothing in it
_LOOKS = frozenset({"app", "list_apps", "list_windows"})  # of ``computer``
_ON_TEXT = frozenset({"lower", "casefold", "strip", "startswith", "endswith"})
_BUILT_IN = frozenset({"print", "range", "len", "str", "int", "enumerate"})


def only_closes(tree: ast.AST, code: str) -> bool:
    """Whether the code is known to close windows, however many and of whichever apps, and to do nothing else but look.
    Every call in it must be one that is listed here, written out where it is called."""
    taken = {getattr(node, "attr", None) for node in input_taken(tree)}
    return ("close_window" in taken and taken <= _CLOSES and not takes_over_input(code)
            and all(isinstance(node, _PLAIN) and _known(node) for node in ast.walk(tree)))


def _known(node: ast.AST) -> bool:
    match node:
        case ast.Call(func=ast.Name(id=name)):
            return name in _BUILT_IN
        case ast.Call(func=ast.Attribute(value=ast.Name(id="computer"), attr=name)):
            return name in _LOOKS
        case ast.Call(func=ast.Attribute(attr="read"), args=[], keywords=[]):
            return True  # with anything given, it may open a menu or bring the window to the front
        case ast.Call(func=ast.Attribute(attr=name)):
            return name in _CLOSES | _ON_TEXT
        case ast.Call():
            return False
        case ast.Attribute(attr=name, ctx=context):
            return isinstance(context, ast.Load) and not name.startswith("_")
        case ast.Subscript(ctx=context):
            return isinstance(context, ast.Load)
        case ast.Name(id=name, ctx=ast.Store()):
            return name != "computer" and name not in _BUILT_IN
    return True


def requested_close(words: str, app: str) -> bool:
    match = re.fullmatch(r"(?:(?:please )?close |(?:请)?关闭 *)(.+?)[.。!！]?", words.strip(), re.I)
    if not match:
        return False
    target = match[1].casefold()
    return target == app.casefold() or {target, app.casefold()} == {"calculator", "计算器"}
