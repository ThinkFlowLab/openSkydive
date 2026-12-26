"""A step's title and code without the text the code only types, for the gate to read.

"Please send it" typed into a note sends nothing, while ``element("Send").click()`` may. A text is left out only where
the code plainly shows that it goes into ``type_text`` or ``paste`` and nowhere else: written there, put together there,
or kept in a name that is set once and only typed, also as an item of a list that is gone through. Any other use of the
name, and any other way to write it, and the text counts like the rest of the code.
"""

import ast
import re
from collections import Counter
from functools import lru_cache
from typing import NamedTuple

TYPED = ("type_text", "paste")
_LINE = re.compile(rb"[^\r\n]*(?:\r\n|\r|\n|$)")
# What names a thing other than ``name = ...`` and ``for name in ...``.
_BINDS = (ast.arg, ast.alias, ast.FunctionDef, ast.ClassDef, ast.ExceptHandler, ast.MatchAs, ast.MatchStar, ast.MatchMapping)


class Typed(NamedTuple):
    code: str  # with "" for each text that is only typed; it parses like the whole
    texts: tuple[str, ...]
    ends: bool  # whether nothing but typing and keys comes after the first of it


@lru_cache(maxsize=16)
def typed_text(code: str) -> Typed:
    try:
        tree = ast.parse(code)
        nodes = list(ast.walk(tree))
        found = _only_typed(nodes)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return Typed(code, (), False)
    if not found:
        return Typed(code, (), False)
    texts = {part.value for text in found for part in ast.walk(text)
             if isinstance(part, ast.Constant) and isinstance(part.value, str)}
    last = max((node.lineno, node.col_offset) for node in found)
    clicks = any(isinstance(node, ast.Attribute) and ("click" in node.attr or node.attr in ("perform_action", "drag"))
                 and (node.end_lineno, node.end_col_offset) > last for node in nodes)
    return Typed(_without(code, found), tuple(texts), not clicks)


def title_without(title: str, typed: Typed) -> str:
    """The title without the typed text it repeats ("Name the folder Payments"); what is left still says what the step
    does. A title that begins with that very word, unquoted, may name the act ("Delete the note"), and one of a step
    that clicks after it typed may too: they stay."""
    if not typed.ends:
        return title
    lines = {line.strip() for text in typed.texts for line in (text, *text.splitlines())} - {""}
    for text in sorted(lines, key=len, reverse=True):
        # Whole words, or beside a letter of a script that puts no space between words.
        said = re.compile(rf"(?:(?<!\w)|(?<=[^\W\x00-\x7f])){re.escape(text)}(?:(?!\w)|(?=[^\W\x00-\x7f]))")
        first = 1 if title[:1].isalnum() else 0
        title = title[:first] + said.sub("", title[first:])
    return title


def _only_typed(nodes: list[ast.AST]) -> list[ast.expr]:
    """The texts that only ``type_text`` and ``paste`` get."""
    own = {name for node in nodes if isinstance(node, _BINDS) for name in
           (getattr(node, "arg", None), getattr(node, "name", None), getattr(node, "asname", None))}
    if own & set(TYPED) or any(isinstance(node, ast.Attribute) and node.attr in TYPED
                               and not isinstance(node.ctx, ast.Load) for node in nodes):
        return []
    uses = Counter(node.id for node in nodes if isinstance(node, ast.Name))
    given: dict[str, ast.expr | list[ast.expr]] = {}  # what a name holds, where the code writes that out
    for node in nodes:
        match node:
            case ast.Assign(targets=[ast.Name(id=name)], value=value):
                given[name] = value
            case ast.For(target=ast.Name(id=name), iter=ast.Name() | ast.List() | ast.Tuple() as value):
                given[name] = value
            case ast.For(target=ast.Tuple(elts=parts), iter=ast.List(elts=rows) | ast.Tuple(elts=rows)) if all(
                    isinstance(row, (ast.Tuple, ast.List)) and len(row.elts) == len(parts)
                    and not any(isinstance(one, ast.Starred) for one in row.elts) for row in rows):
                given |= {part.id: [row.elts[at] for row in rows] for at, part in enumerate(parts)
                          if isinstance(part, ast.Name)}
    found: list[ast.expr] = []
    typed: Counter = Counter()
    todo = [text for node in nodes if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr in TYPED
            for text in node.args[:1] or [option.value for option in node.keywords if option.arg == "text"]]
    while todo:
        match todo.pop():
            case ast.Constant(value=str()) as text:
                found.append(text)
            case ast.JoinedStr(values=parts) as text:
                values = [part.value for part in parts if isinstance(part, ast.FormattedValue)]
                if all(isinstance(value, ast.Name) for value in values):
                    found.append(text)
                    todo += values
            case ast.BinOp(op=ast.Add(), left=left, right=right):
                todo += [left, right]
            case ast.List(elts=parts) | ast.Tuple(elts=parts):
                todo += parts
            case ast.Call(func=ast.Attribute(value=ast.Constant(), attr="join"), args=[lines], keywords=[]):
                todo.append(lines)
            case ast.Name(id=name):
                typed[name] += 1
                # Every use but the one that sets it is typed.
                if typed[name] == uses[name] - 1 and name in given and name not in own:
                    value = given[name]
                    todo += value if isinstance(value, list) else [value]
    return found


def _without(code: str, texts: list[ast.expr]) -> str:
    whole = code.encode()
    starts = [line.start() for line in _LINE.finditer(whole)]
    pieces, at = [], 0
    for first, last in sorted((starts[text.lineno - 1] + text.col_offset, starts[text.end_lineno - 1] + text.end_col_offset)
                              for text in texts):
        pieces += [whole[at:first], b'""']
        at = last
    return b"".join([*pieces, whole[at:]]).decode()
