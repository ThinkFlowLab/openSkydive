"""A step's code and title without the text it only types, for the gate to read.

"Please send it" typed into a note sends nothing, while ``element("Send").click()`` may. So the gate reads a step's
code for what it acts on, and the text that goes nowhere but into ``type_text`` or ``paste`` is left out: written in
the call, kept in a variable, put together from parts, taken from a list or handed to a function of the code's own.

A text that also goes anywhere else (a button's name, a key, a comparison that may pick a button, a call not known
here) stays, and so does all of a code that does not parse. The title of a step that does nothing but type is read
without the text it repeats ("Name the folder Payments"); the words around it still say what the step does. A step that
also clicks or presses a key may be running the text (a search, a command palette): its title is read whole. What a
typed text does where it runs as a command is not judged here but in runs_commands.py.
"""

import ast
import re
from collections import Counter, defaultdict
from collections.abc import Iterator

TYPED = ("type_text", "paste")
_LOOKS = frozenset({"print", "len", "repr"})
# Calls that give back the text they are given, or a list of it.
_SAME_TEXT = frozenset({"str", "list", "tuple", "sorted", "reversed", "dedent"})
_TEXT_METHODS = frozenset({"join", "format", "strip", "lstrip", "rstrip", "upper", "lower", "title", "capitalize",
                           "replace", "split", "splitlines", "values", "copy"})


def without_typed_text(title: str, code: str, acts: frozenset[str] = frozenset()) -> tuple[str, str]:
    """The title and the code, the code with blanks in place of every text that it only types. ``acts``: the names of the
    methods that send input."""
    try:
        tree = ast.parse(code)
        typed = _Typed(tree).texts
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return title, code
    if not typed:
        return title, code
    values = {text.value for text in typed}
    used = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    if not (acts - set(TYPED)) & used and not any(value.rstrip(" ").endswith(("\n", "\r")) for value in values):
        title = _title_without(title, {line for value in values for line in (value, *value.splitlines())})
    # The same text printed or asserted says what was typed.
    said = {node for shown in ast.walk(tree) if _only_shows(shown) for node in _inside(shown)
            if isinstance(node, ast.Constant) and node.value in values}
    return title, _blanked(code, typed | said)


def _title_without(title: str, texts: set[str]) -> str:
    for text in sorted(map(str.strip, texts), key=len, reverse=True):
        if not text:
            continue
        # Whole words, or beside a letter of a script that puts no space between words.
        said = re.compile(rf"(?:(?<!\w)|(?<=[^\W\x00-\x7f])){re.escape(text)}(?:(?!\w)|(?=[^\W\x00-\x7f]))")
        if first := re.search(r"\w", title):  # what the title begins with may name what the step does
            title = title[:first.end()] + said.sub("", title[first.end():])
    return title


def _blanked(code: str, texts: set[ast.Constant]) -> str:
    lines = [line.encode() for line in code.splitlines(keepends=True)]
    if len(lines) != len(code.split("\n")) - code.endswith("\n"):
        return code  # a line break that Python's own count of lines leaves out: the places would be wrong
    for text in texts:
        for at in range(text.lineno - 1, text.end_lineno):
            line = lines[at]
            start = text.col_offset if at == text.lineno - 1 else 0
            end = text.end_col_offset if at == text.end_lineno - 1 else len(line.rstrip(b"\r\n"))
            lines[at] = line[:start] + b" " * (end - start) + line[end:]
    return b"".join(lines).decode()


_Way = tuple  # from a loop's or a table's value to the part meant: places and keys, ``ITEM`` for each item of a list
ITEM = object()


class _Typed:
    """Follows typed text back to where it is written. A name counts once every use of it is typed, or only looks; a row
    of a table (``row["text"]``) by each of its keys."""

    def __init__(self, tree: ast.AST) -> None:
        self.texts: set[ast.Constant] = set()
        self._sources: dict[str, list[tuple[ast.expr, _Way]]] = defaultdict(list)
        self._typed_uses: dict[object, set[ast.AST]] = defaultdict(set)
        self._followed: set[object] = set()
        nodes = list(ast.walk(tree))
        looked_at = {id(name) for node in nodes for name in _looked_at(node)}
        used = [node for node in nodes if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Store)
                and id(node) not in looked_at]
        self._uses: Counter = Counter(node.id for node in used)
        by_key = [node for node in nodes if _key(node) is not None and id(node.value) not in looked_at]
        self._keys: Counter = Counter(_key(node) for node in by_key)
        keyed = Counter(node.value.id for node in by_key)
        self._rows = {name for name, count in keyed.items() if count == self._uses[name]}  # used by a written key only
        calls = [node for node in nodes if isinstance(node, ast.Call)]
        self._bindings(nodes, calls)
        for call in calls:
            if isinstance(call.func, ast.Attribute) and call.func.attr in TYPED:
                self._follow(next(iter(call.args), None) or next(
                    (keyword.value for keyword in call.keywords if keyword.arg == "text"), None))

    def _bindings(self, nodes: list[ast.AST], calls: list[ast.Call]) -> None:
        functions = {}
        for node in nodes:
            if isinstance(node, ast.Assign) and len(node.targets) == 1:  # of two names, the other may be acted on
                self._bind(node.targets[0], node.value, ())
            elif isinstance(node, (ast.AnnAssign, ast.AugAssign)) and node.value is not None:
                self._bind(node.target, node.value, ())
            elif isinstance(node, (ast.For, ast.comprehension)):
                self._bind(node.target, node.iter, (ITEM,))
            elif isinstance(node, ast.FunctionDef):
                functions[node.name] = node
                given = node.args.args
                for name, value in zip(given[len(given) - len(node.args.defaults):], node.args.defaults):
                    self._sources[name.arg].append((value, ()))
        for call in calls:
            function = functions.get(call.func.id) if isinstance(call.func, ast.Name) else None
            if function is not None:
                for name, value in zip([a.arg for a in function.args.args], call.args):
                    self._sources[name].append((value, ()))
                for keyword in call.keywords:
                    if keyword.arg:
                        self._sources[keyword.arg].append((keyword.value, ()))
            elif (added := _added_to(call)) is not None:
                self._sources[added.id].append((ast.List([call.args[0]], ast.Load()), ()))

    def _bind(self, target: ast.expr, value: ast.expr, way: _Way) -> None:
        if isinstance(target, ast.Name):
            self._sources[target.id].append((value, way))
        elif isinstance(target, (ast.Tuple, ast.List)) and not any(isinstance(one, ast.Starred) for one in target.elts):
            for place, one in enumerate(target.elts):
                self._bind(one, value, (*way, place))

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
        elif _key(node) is not None and node.value.id in self._rows:
            self._used(_key(node), node, self._keys[_key(node)], node.value.id, (node.slice.value,))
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
            self._used(node.id, node, self._uses[node.id], node.id, ())

    def _used(self, what: object, node: ast.AST, uses: int, name: str, way: _Way) -> None:
        self._typed_uses[what].add(node)
        if len(self._typed_uses[what]) < uses or what in self._followed:
            return
        self._followed.add(what)
        for value, before in self._sources[name]:
            for part in self._parts(value, (*before, *way)):
                self._follow(part)

    def _parts(self, node: ast.expr, way: _Way) -> Iterator[ast.expr]:
        """What is found that way in this expression, where the code writes it out."""
        if not way or way == (ITEM,) and isinstance(node, (ast.Name, ast.Call)):  # all of it
            yield node
        elif isinstance(node, (ast.List, ast.Tuple)) and not any(isinstance(one, ast.Starred) for one in node.elts):
            if way[0] is ITEM:
                for one in node.elts:
                    yield from self._parts(one, way[1:])
            elif isinstance(way[0], int) and -len(node.elts) <= way[0] < len(node.elts):
                yield from self._parts(node.elts[way[0]], way[1:])
        elif isinstance(node, ast.Dict) and way[0] is not ITEM:
            for key, value in zip(node.keys, node.values):
                if isinstance(key, ast.Constant) and key.value == way[0]:
                    yield from self._parts(value, way[1:])
        elif isinstance(node, ast.Name) and self._uses[node.id] == 1:
            for value, before in self._sources[node.id]:
                yield from self._parts(value, (*before, *way))
        elif isinstance(node, ast.Call) and way[0] is ITEM and len(way) > 1:
            called, (place, *rest) = node.func, way[1:]
            if isinstance(called, ast.Attribute) and called.attr == "items" and place in (0, 1):
                for table in self._tables(called.value):
                    for one in table.values if place else filter(None, table.keys):
                        yield from self._parts(one, tuple(rest))
            elif any(isinstance(one, ast.Starred) for one in node.args):
                return
            elif isinstance(called, ast.Name) and called.id == "zip" and isinstance(place, int) and place < len(node.args):
                yield from self._parts(node.args[place], (ITEM, *rest))
            elif isinstance(called, ast.Name) and called.id == "enumerate" and place == 1 and node.args:
                yield from self._parts(node.args[0], (ITEM, *rest))

    def _tables(self, node: ast.expr) -> list[ast.Dict]:
        if isinstance(node, ast.Name) and self._uses[node.id] == 1:
            return [value for value, way in self._sources[node.id] if not way and isinstance(value, ast.Dict)]
        return [node] if isinstance(node, ast.Dict) else []


def _key(node: ast.AST) -> tuple[str, object] | None:
    """``row["text"]``: the name and the key, both written."""
    if (isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and isinstance(node.slice, ast.Constant)
            and isinstance(node.ctx, ast.Load)):
        return node.value.id, node.slice.value
    return None


def _added_to(node: ast.AST) -> ast.Name | None:
    """The list that ``lines.append(text)`` adds to."""
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "append"
            and isinstance(node.func.value, ast.Name) and len(node.args) == 1):
        return node.func.value
    return None


def _only_shows(node: ast.AST) -> bool:
    return isinstance(node, ast.Assert) or (
        isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _LOOKS)


def _inside(node: ast.AST) -> Iterator[ast.AST]:
    """What is in it, not in another call."""
    for part in ast.iter_child_nodes(node):
        if not isinstance(part, ast.Call):
            yield part
            yield from _inside(part)


def _looked_at(node: ast.AST) -> list[ast.Name]:
    """The names this only looks at: printed or asserted, looked for in a new read, tried for being empty, or added to
    under the same name (``text = text + "."``). Any other comparison may choose what to click."""
    if _only_shows(node):
        parts = list(_inside(node))
    elif isinstance(node, (ast.If, ast.While, ast.IfExp)):
        parts = [node.test.operand if isinstance(node.test, ast.UnaryOp) else node.test]
    elif isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], (ast.In, ast.NotIn)):
        reads = any(isinstance(one, ast.Attribute) and one.attr == "read" for one in ast.walk(node.comparators[0]))
        parts = [node.left] if reads else []
    elif isinstance(node, ast.Assign) and isinstance(node.value, ast.BinOp) and len(node.targets) == 1:
        first = node.value.left
        while isinstance(first, ast.BinOp):
            first = first.left
        target = node.targets[0]
        same = isinstance(first, ast.Name) and isinstance(target, ast.Name) and first.id == target.id
        parts = [first] if same else []
    else:
        parts = [_added_to(node)]
    return [part for part in parts if isinstance(part, ast.Name)]


def _place(node: ast.expr) -> tuple:
    return node.lineno, node.col_offset, node.end_lineno, node.end_col_offset


def _passed_on(call: ast.Call) -> list[ast.expr]:
    called = call.func
    if isinstance(called, (ast.Name, ast.Attribute)) and (
            called.id if isinstance(called, ast.Name) else called.attr) in _SAME_TEXT:
        return call.args
    if isinstance(called, ast.Attribute) and called.attr in _TEXT_METHODS:
        return [called.value, *call.args, *(keyword.value for keyword in call.keywords)]
    return []
