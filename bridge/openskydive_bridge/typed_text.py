"""A step's title and code without the text the code only types, for the gate to read.

"Please send it" typed into a note sends nothing, while ``element("Send").click()`` may. A text is left out only where
the code plainly shows that it goes into ``type_text`` or ``paste`` and nowhere else: written there, put together there,
or kept in a name that is set once and only typed, also as an item of a list that is gone through. Any other use of the
name, and any other way to write it, and the text counts like the rest of the code.

It also gives each whole text, as far as the code shows it, for the title that quotes it (gate.py).
"""

import ast
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from functools import lru_cache
from itertools import product
from math import prod
from typing import NamedTuple

TYPED = ("type_text", "paste")
_ENDS = re.compile(r"\A(?:\\\s)+|(?:\\\s)+\Z")  # escaped spaces and line ends around a text
MAX_WHOLE, MAX_DEEP = 50, 20  # texts, and names or sums within one another, that are looked through for the title
_LINE = re.compile(rb"[^\r\n]*(?:\r\n|\r|\n|$)")
# What names a thing other than ``name = ...`` and ``for name in ...``.
_BINDS = (ast.arg, ast.alias, ast.FunctionDef, ast.ClassDef, ast.ExceptHandler, ast.MatchAs, ast.MatchStar, ast.MatchMapping)


class Typed(NamedTuple):
    code: str  # with "" for each text that is only typed; it parses like the whole
    whole: tuple[str, ...]  # a pattern for each text typed as a whole, where the code shows it but for its numbers
    ends: bool  # whether nothing but typing and keys comes after the last of the typing


@lru_cache(maxsize=16)
def typed_text(code: str) -> Typed:
    try:
        tree = ast.parse(code)
        nodes = list(ast.walk(tree))
        found, whole = _only_typed(nodes)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return Typed(code, (), False)
    if not found:
        return Typed(code, (), False)
    last = max((node.end_lineno, node.end_col_offset) for node in _typing(nodes))
    clicks = any(isinstance(node, ast.Attribute) and ("click" in node.attr or node.attr in ("perform_action", "drag"))
                 and (node.end_lineno, node.end_col_offset) > last for node in nodes)
    return Typed(_without(code, found), whole, not clicks)


def _typing(nodes: list[ast.AST]) -> list[ast.Call]:
    return [node for node in nodes if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in TYPED]


def _only_typed(nodes: list[ast.AST]) -> tuple[list[ast.expr], tuple[str, ...]]:
    """The texts that only ``type_text`` and ``paste`` get, and the whole ones."""
    own = {name for node in nodes if isinstance(node, _BINDS) for name in
           (getattr(node, "arg", None), getattr(node, "name", None), getattr(node, "asname", None))}
    if own & set(TYPED) or any(isinstance(node, ast.Attribute) and node.attr in TYPED
                               and not isinstance(node.ctx, ast.Load) for node in nodes):
        return [], ()
    uses = Counter((node.id, isinstance(node.ctx, ast.Load)) for node in nodes if isinstance(node, ast.Name))
    given: dict[str, list[ast.expr]] = defaultdict(list)  # what a name holds, where the code writes that out
    sets: Counter = Counter()  # the places that set it so
    grows = set()
    for node in nodes:
        match node:
            case ast.Assign(targets=[ast.Name(id=name)], value=value) | ast.AugAssign(
                    target=ast.Name(id=name), op=ast.Add(), value=value) | ast.For(
                    target=ast.Name(id=name), iter=ast.Name() | ast.List() | ast.Tuple() as value):
                given[name].append(value)
                sets[name] += 1
                if isinstance(node, ast.AugAssign):
                    grows.add(name)
            case ast.For(target=ast.Tuple(elts=parts), iter=ast.List(elts=rows) | ast.Tuple(elts=rows)) if all(
                    isinstance(row, (ast.Tuple, ast.List)) and len(row.elts) == len(parts)
                    and not any(isinstance(one, ast.Starred) for one in row.elts) for row in rows):
                for at, part in enumerate(parts):
                    if isinstance(part, ast.Name):
                        given[part.id] += [row.elts[at] for row in rows]
                        sets[part.id] += 1
    found: list[ast.expr] = []
    typed: Counter = Counter()
    texts = [text for node in _typing(nodes)
             for text in node.args[:1] or [option.value for option in node.keywords if option.arg == "text"]]
    todo = list(texts)
    while todo:
        match todo.pop():
            case ast.Constant(value=str()) as text:
                found.append(text)
            case ast.JoinedStr(values=parts) as text:
                values = [part.value for part in parts if isinstance(part, ast.FormattedValue)]
                if all(map(_only_counts, values)):
                    found.append(text)
                    todo += values
            case ast.BinOp(op=ast.Add(), left=left, right=right):
                todo += [left, right]
            case ast.List(elts=parts) | ast.Tuple(elts=parts):
                todo += parts
            case ast.Call(func=ast.Attribute(value=ast.Constant(), attr="join"), args=[lines], keywords=[]):
                todo.append(lines)
            case ast.Call(func=ast.Attribute(value=text), args=[], keywords=[]):  # .strip()
                todo.append(text)
            case ast.Name(id=name):
                typed[name] += 1
                # Every use but those that set it is typed.
                if typed[name] == uses[name, True] and sets[name] == uses[name, False] > 0 and name not in own:
                    todo += given[name]

    def whole(text: ast.expr, deep: int = 0) -> list[str]:
        """Patterns for what this may be: more than one for an item of a list, none where the code does not show it."""
        if deep > MAX_DEEP:
            return []
        match text:
            case ast.Constant(value=str(value)):
                return [re.escape(value)]
            case ast.JoinedStr(values=parts):
                return _joined(["[0-9]+"] if _is_number(part, given) else whole(part.value if isinstance(
                    part, ast.FormattedValue) else part, deep + 1) for part in parts)
            case ast.BinOp(op=ast.Add(), left=left, right=right):
                return _joined([whole(left, deep + 1), whole(right, deep + 1)])
            case ast.List(elts=parts) | ast.Tuple(elts=parts):  # gone through by a loop
                return [one for part in parts[:MAX_WHOLE] for one in whole(part, deep + 1)]
            case ast.Call(func=ast.Attribute(value=inner), args=[], keywords=[]):
                return whole(inner, deep + 1)
            case ast.Name(id=name) if name not in grows and sets[name] == uses[name, False] and name not in own:
                return [one for value in given.get(name, ())[:MAX_WHOLE] for one in whole(value, deep + 1)]
        return []

    return found, tuple(dict.fromkeys(_ENDS.sub("", one) for text in texts[:MAX_WHOLE] for one in whole(text)))


def _only_counts(value: ast.expr) -> bool:
    """Whether what stands in a format is a name or a sum of them: it presses nothing and holds no text."""
    return all(isinstance(node, (ast.Name, ast.BinOp, ast.UnaryOp, ast.operator, ast.unaryop, ast.expr_context))
               or isinstance(node, ast.Constant) and not isinstance(node.value, (str, bytes)) for node in ast.walk(value))


def _is_number(part: ast.expr, given: dict[str, list[ast.expr]]) -> bool:
    """Whether this part of a format may be a number: a sum, or a name whose text the code does not write."""
    return isinstance(part, ast.FormattedValue) and _only_counts(part.value) and not (
        isinstance(part.value, ast.Name) and not all(map(_only_counts, given.get(part.value.id, ()))))


def _joined(parts: Iterable[list[str]]) -> list[str]:
    """The parts one after another, each with each."""
    parts = list(parts)
    return ["".join(one) for one in product(*parts)] if 0 < prod(map(len, parts)) <= MAX_WHOLE else []


def _without(code: str, texts: list[ast.expr]) -> str:
    whole = code.encode()
    starts = [line.start() for line in _LINE.finditer(whole)]
    pieces, at = [], 0
    for first, last in sorted((starts[text.lineno - 1] + text.col_offset, starts[text.end_lineno - 1] + text.end_col_offset)
                              for text in texts):
        pieces += [whole[at:first], b'""']
        at = last
    return b"".join([*pieces, whole[at:]]).decode()
