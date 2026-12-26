"""The code of a step without the text it only types, for the gate to read.

"Please send it" typed into a note sends nothing, while ``element("Send").click()`` may. So the gate reads a step's
code for what it acts on, and the text that goes nowhere but into ``type_text`` or ``paste`` is left out: written in
the call, kept in a variable, put together from parts, taken from a list or handed to a function of the code's own.

A text that also goes anywhere else (a button's name, a key, a call not known here) stays, and so does all of a code
that does not parse. What a typed text does where it runs as a command is not judged here but in runs_commands.py.
"""

import ast
from collections import Counter, defaultdict
from collections.abc import Iterator

TYPED = ("type_text", "paste")
# Calls that give back the text they are given, or a list of it.
_LOOKS = frozenset({"print", "len", "repr"})
_SAME_TEXT = frozenset({"str", "list", "tuple", "sorted", "reversed"})
_TEXT_METHODS = frozenset({"join", "format", "strip", "lstrip", "rstrip", "upper", "lower", "title", "capitalize",
                           "replace", "split", "splitlines", "values", "copy"})


def without_typed_text(code: str) -> str:
    """This code with blanks in place of every text that it only types."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return code
    if not any(isinstance(node, ast.Attribute) and node.attr in TYPED for node in ast.walk(tree)):
        return code
    lines = [line.encode() for line in code.splitlines(keepends=True)]
    if len(lines) != len(code.split("\n")) - code.endswith("\n"):
        return code  # a line break that Python's own count of lines leaves out: the places would be wrong
    try:
        texts = _Typed(tree).texts
    except RecursionError:
        return code
    for text in texts:
        for at in range(text.lineno - 1, text.end_lineno):
            line = lines[at]
            start = text.col_offset if at == text.lineno - 1 else 0
            end = text.end_col_offset if at == text.end_lineno - 1 else len(line.rstrip(b"\r\n"))
            lines[at] = line[:start] + b" " * (end - start) + line[end:]
    return b"".join(lines).decode()


class _Typed:
    """Follows typed text back to where it is written. A name counts once every use of it is typed, or only looks."""

    def __init__(self, tree: ast.AST) -> None:
        self.texts: set[ast.Constant] = set()
        self._sources: dict[str, list[tuple[ast.expr, int | None]]] = defaultdict(list)
        self._typed_uses: dict[str, set[ast.Name]] = defaultdict(set)
        self._followed: set[str] = set()
        self._uses = Counter(node.id for node in ast.walk(tree)
                             if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Store))
        for node in ast.walk(tree):
            self._uses.subtract(name.id for name in _looked_at(node))
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
        self._bindings(tree, calls)
        for call in calls:
            if isinstance(call.func, ast.Attribute) and call.func.attr in TYPED:
                self._follow(next(iter(call.args), None) or next(
                    (keyword.value for keyword in call.keywords if keyword.arg == "text"), None))

    def _bindings(self, tree: ast.AST, calls: list[ast.Call]) -> None:
        functions = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    self._bind(target, node.value)
            elif isinstance(node, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) and node.value is not None:
                self._bind(node.target, node.value)
            elif isinstance(node, (ast.For, ast.comprehension)):
                if isinstance(node.target, ast.Name):
                    self._sources[node.target.id].append((node.iter, None))
                elif isinstance(node.target, ast.Tuple):
                    for place, target in enumerate(node.target.elts):
                        if isinstance(target, ast.Name):
                            self._sources[target.id].append((node.iter, place))
            elif isinstance(node, ast.FunctionDef):
                functions[node.name] = node
        for call in calls:
            function = functions.get(call.func.id) if isinstance(call.func, ast.Name) else None
            if function is None:
                continue
            for name, value in zip([a.arg for a in function.args.args], call.args):
                self._sources[name].append((value, None))
            for keyword in call.keywords:
                if keyword.arg:
                    self._sources[keyword.arg].append((keyword.value, None))

    def _bind(self, target: ast.expr, value: ast.expr) -> None:
        if isinstance(target, ast.Name):
            self._sources[target.id].append((value, None))
        elif isinstance(target, ast.Tuple) and isinstance(value, ast.Tuple) and len(target.elts) == len(value.elts):
            for one, its in zip(target.elts, value.elts):
                self._bind(one, its)

    def _follow(self, node: ast.expr | None) -> None:
        """All the text this expression gives is typed."""
        if isinstance(node, ast.Constant):
            if isinstance(node.value, str):
                self.texts.add(node)
        elif isinstance(node, ast.JoinedStr):
            calls = any(isinstance(inside, ast.Call) for inside in ast.walk(node))
            for part in node.values:
                # Before Python 3.12 a part's place is that of the whole text, a call in it included.
                if not (calls and _place(part) == _place(node)):
                    self._follow(part)
        elif isinstance(node, (ast.FormattedValue, ast.Starred, ast.Subscript)):
            self._follow(node.value)
        elif isinstance(node, ast.BinOp):
            self._follow(node.left)
            self._follow(node.right)
        elif isinstance(node, ast.IfExp):
            self._follow(node.body)
            self._follow(node.orelse)
        elif isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            for part in node.elts:
                self._follow(part)
        elif isinstance(node, ast.Dict):
            for part in node.values:
                self._follow(part)
        elif isinstance(node, (ast.ListComp, ast.GeneratorExp)):
            self._follow(node.elt)
        elif isinstance(node, ast.Call):
            for part in _passed_on(node):
                self._follow(part)
        elif isinstance(node, ast.Name):
            self._name(node)

    def _name(self, node: ast.Name) -> None:
        self._typed_uses[node.id].add(node)
        if len(self._typed_uses[node.id]) < self._uses[node.id] or node.id in self._followed:
            return
        self._followed.add(node.id)
        for value, place in self._sources[node.id]:
            if place is None:
                self._follow(value)
            else:
                for part in self._parts(value, place):
                    self._follow(part)

    def _parts(self, node: ast.expr, place: int) -> Iterator[ast.expr]:
        """What a loop over this expression gives to the ``place``th of its names."""
        if isinstance(node, (ast.List, ast.Tuple)):
            yield from (row.elts[place] for row in node.elts
                        if isinstance(row, (ast.List, ast.Tuple)) and place < len(row.elts))
        elif isinstance(node, ast.Name) and self._uses[node.id] == 1:
            for value, inner in self._sources[node.id]:
                if inner is None:
                    yield from self._parts(value, place)
        elif isinstance(node, ast.Call):
            called = node.func
            if isinstance(called, ast.Attribute) and called.attr == "items":
                for table in self._tables(called.value):
                    yield from (table.values if place else filter(None, table.keys))
            elif isinstance(called, ast.Name) and called.id == "zip" and place < len(node.args):
                yield node.args[place]
            elif isinstance(called, ast.Name) and called.id == "enumerate" and place == 1:
                yield from node.args[:1]

    def _tables(self, node: ast.expr) -> list[ast.Dict]:
        if isinstance(node, ast.Name) and self._uses[node.id] == 1:
            return [value for value, place in self._sources[node.id] if place is None and isinstance(value, ast.Dict)]
        return [node] if isinstance(node, ast.Dict) else []


def _looked_at(node: ast.AST) -> list[ast.Name]:
    """The names this only looks at: printed, compared, or added to under the same name (``text = text + "."``)."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _LOOKS:
        parts = [part.value if isinstance(part, ast.FormattedValue) else part for given in node.args
                 for part in (given.values if isinstance(given, ast.JoinedStr) else [given])]
    elif isinstance(node, ast.Compare):
        parts = [node.left, *node.comparators]
    elif isinstance(node, ast.Assign) and isinstance(node.value, ast.BinOp) and len(node.targets) == 1:
        first = node.value.left
        while isinstance(first, ast.BinOp):
            first = first.left
        target = node.targets[0]
        parts = [first] if isinstance(first, ast.Name) and isinstance(target, ast.Name) and first.id == target.id else []
    else:
        parts = []
    return [part for part in parts if isinstance(part, ast.Name)]


def _place(node: ast.expr) -> tuple:
    return node.lineno, node.col_offset, node.end_lineno, node.end_col_offset


def _passed_on(call: ast.Call) -> list[ast.expr]:
    if isinstance(call.func, ast.Name) and call.func.id in _SAME_TEXT:
        return call.args
    if isinstance(call.func, ast.Attribute) and call.func.attr in _TEXT_METHODS:
        return [call.func.value, *call.args, *(keyword.value for keyword in call.keywords)]
    return []
