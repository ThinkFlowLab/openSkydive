"""Which elements a step's code presses by number, for press_check.py: every one it may press, or "cannot tell".

code_apps.py says which apps input goes to. A question about one button needs more: its number, for certain. So only the
forms read below count (a number written in the code, a name, a loop or a table that holds nothing else); whatever else
gives a number or an element, such as one worked out from a read, is None, and the user is asked. A wrong number would
have the wrong button judged, which is worse than a question too many.

A name may hold what any assignment that can reach the place gave it, also one of an earlier step (``Held``).
"""

import ast
import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from functools import partial

from .code_apps import MOVES, Site

# What an expression may give, besides ("number", 3) and ("element", 3).
APP = "computer or an app"
NAMED = "an element by its name"
POINT = "a place"
TEXT = "a text"
PICKS = "the method that gives an element"
OTHER = "a value that is none of these"

Values = frozenset | None  # None: it cannot be told
MOST = 200  # numbers or items of one loop or table
_NO_ELEMENT = frozenset({"center", "position", "rect"})  # attributes that give a place
_READS = frozenset({"items", "values", "keys"})
# Of an app or of the computer, these press where their arguments say.
_AIMED = frozenset({"click", "double_click", "right_click", "drag", "drag_point", "begin_drag"}) | MOVES
_BLOCKS = ("body", "orelse", "finalbody")

Path = tuple[tuple[int, float], ...]  # the blocks around a place, with its statement's index in each


@dataclass(frozen=True)
class _Given:
    """One place that gives a name its value."""

    options: Callable[[], list[ast.expr] | None]  # what it may give; None when that is not read here
    order: tuple[int, int]
    block: int
    index: float
    new: bool = False  # each option is an expression of its own, so no other name has a hand on the list it makes


class Held:
    """What the names of earlier steps hold; one that is not here is not known."""

    def __init__(self) -> None:
        self._names: dict[str, Values] = {}
        self._shared: frozenset[str] = frozenset()  # a function may give these another value whenever it is called
        self._ran: tuple[str, dict[str, Values]] | None = None

    @property
    def names(self) -> Mapping[str, Values]:
        return self._names

    @property
    def shared(self) -> frozenset[str]:
        return self._shared

    def left_before(self, names: Iterable[str]) -> None:
        self._names = dict.fromkeys(names) | self._names

    def allowed(self, code: str) -> None:
        """The step may run now, and may stop anywhere."""
        targets = Targets(code, self._names, self._shared)
        self._shared = targets.shared
        self._ran = (code, targets.gives())
        for name, values in targets.gives(anywhere=True).items():
            before = self._names.get(name)
            self._names[name] = None if values is None or before is None else values | before

    def ran(self, code: str, whole: bool) -> None:
        if self._ran is not None and self._ran[0] == code:
            if whole:
                self._names |= self._ran[1]
            self._ran = None


class Targets:
    """One step's code, with what earlier steps left in names."""

    def __init__(self, code: str, held: Mapping[str, Values], shared: frozenset[str] = frozenset()) -> None:
        self._held = held
        try:
            tree = ast.parse(code)
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            tree = ast.Module(body=[], type_ignores=[])
        self._end: Path = ((id(tree.body), math.inf),)
        self._paths: dict[int, Path] = {}
        self._given: dict[str, list[_Given]] = {}
        self._uses: dict[str, list[ast.Name]] = {}
        self._parents: dict[int, ast.AST] = {}
        self._place(tree, ())
        self._nodes = list(ast.walk(tree))
        self._open: set[int] = set()
        self.shared = shared.union(
            *(node.names for node in self._nodes if isinstance(node, (ast.Global, ast.Nonlocal))))
        # What a class gives a name is not what the functions and comprehensions in it see.
        self._unsure = self.shared.union(
            name.id for node in self._nodes if isinstance(node, ast.ClassDef) for name in ast.walk(node)
            if isinstance(name, ast.Name) and isinstance(name.ctx, ast.Store))
        for node in self._nodes:
            self._note(node)
        self._methods = {(*_end(node), node.attr): node for node in self._nodes if isinstance(node, ast.Attribute)}
        made = {node.name for node in self._nodes if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
        # A function of this code's own, not one of its name from an earlier step: its input is read where it stands.
        made -= {node.id for node in self._nodes if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load)}
        made -= {node.arg for node in self._nodes if isinstance(node, ast.arg)}
        self._made = made
        self._own = {_end(node.func) for node in self._nodes
                     if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in made
                     and not self._reaching(node.func.id, self._paths[id(node)])[1]}

    # --- a place that sends input -----------------------------------------------------------------------------------

    def hides_a_press(self, site: Site) -> bool:
        """code_apps notes a method kept in a name, or chosen as the code runs, as typing: it may be a click."""
        return (*site.place, "type_text") not in self._methods and site.place not in self._own

    def plain(self, site: Site) -> bool:
        """A left click, once: also run_plan's own, whose picture may be taken early (``settle=``)."""
        call = self._call(site)
        return site.plain or call is not None and not call.args and [k.arg for k in call.keywords] == ["settle"]

    def numbers(self, site: Site) -> set[int] | None:
        """The elements this may press; empty for a place or an element by name, None when it cannot be told."""
        method, call = self._methods.get((*site.place, site.method)), self._call(site)
        if method is None:
            return None
        # Only an app and the computer have these.
        aimed = site.method in MOVES or "drag" in site.method or call is not None and any(
            k.arg in ("at", "target") for k in call.keywords)
        on = frozenset({APP}) if aimed else self._value(method.value)
        if on is None or not all(value in (APP, NAMED, POINT) or value[0] == "element" for value in on):
            return None
        found = set(on - {APP})
        if APP in on:
            if site.method == "create":  # makes something new; presses nothing
                return _elements(found)
            aims = self._aims(site.method, call) if call is not None and site.method in _AIMED else None
            if not aims:
                return None
            for aim in aims:
                values = self._value(aim)
                if values is None or not all(value in (NAMED, POINT) or value[0] == "element" for value in values):
                    return None
                found |= values
        return _elements(found)

    def _call(self, site: Site) -> ast.Call | None:
        method = self._methods.get((*site.place, site.method))
        call = self._parents.get(id(method)) if method is not None else None
        return call if isinstance(call, ast.Call) and call.func is method else None

    @staticmethod
    def _aims(method: str, call: ast.Call) -> list[ast.expr] | None:
        """What a call through an app or the computer is aimed at: a click's first argument is its options."""
        if any(k.arg is None for k in call.keywords) or any(isinstance(a, ast.Starred) for a in call.args):
            return None
        named = [k.value for k in call.keywords if k.arg in ("at", "target", "start", "end", "to")]
        return [*(() if method.endswith("click") else call.args), *named]

    # --- names ------------------------------------------------------------------------------------------------------

    def gives(self, anywhere: bool = False) -> dict[str, Values]:
        """What each name this code gives a value holds once it ran to its end, or may hold ``anywhere`` in it."""
        return {name: self._all(given) if anywhere else self._name(name, self._end)
                for name, given in self._given.items()}

    def _place(self, node: ast.AST, path: Path) -> None:
        """Note for each node its parent and the blocks around it."""
        waiting = [(node, path)]
        while waiting:
            node, path = waiting.pop()
            self._paths[id(node)] = path
            blocks = {id(block) for name in _BLOCKS if isinstance(block := getattr(node, name, None), list)}
            inner = (*path, (id(node), 0)) if hasattr(node, "generators") else path
            loops = getattr(self._parents.get(id(node)), "generators", [None])
            for field, value in ast.iter_fields(node):
                for index, child in enumerate(value if isinstance(value, list) else [value]):
                    if isinstance(child, ast.AST):
                        self._parents[id(child)] = node
                        # What the first loop of a comprehension goes through is read outside it.
                        outside = field == "iter" and node is loops[0]
                        waiting.append((child, (*path, (id(value), index)) if id(value) in blocks
                                        else path[:-1] if outside else inner))

    def _note(self, node: ast.AST) -> None:
        """The names this node gives a value."""
        match node:
            case ast.Name(ctx=ast.Load()):
                self._uses.setdefault(node.id, []).append(node)
            case ast.Assign(targets=targets, value=value):
                for target in targets:
                    self._bind(target, lambda: [value], *self._statement(node), new=True)
            case ast.AnnAssign(target=target, value=value) if value is not None:
                self._bind(target, lambda: [value], *self._statement(node), new=True)
            case ast.AugAssign(target=target):
                self._bind(target, _unread, *self._statement(node))
            case ast.NamedExpr(target=target, value=value):
                self._bind(target, lambda: [value], 0, 0)
            case ast.For(target=target, iter=source, body=body) | ast.AsyncFor(target=target, iter=source, body=body):
                self._bind(target, partial(self._items, source), id(body), -1)
            case ast.comprehension(target=target, iter=source):
                self._bind(target, partial(self._items, source), id(self._parents[id(node)]), -1)
            case ast.withitem(optional_vars=target) if target is not None:
                self._bind(target, _unread, 0, 0)
            case ast.Delete(targets=targets):
                for target in targets:
                    self._bind(target, _unread, 0, 0)
            case ast.arg(arg=name):
                body = getattr(self._parents[id(self._parents[id(node)])], "body", None)
                self._give(name, partial(self._passed, node), _start(node), id(body), -1, new=True)
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
                self._give(name, _unread, _start(node), *self._statement(node))
            case ast.ExceptHandler(name=str(name)) | ast.MatchAs(name=str(name)) \
                    | ast.MatchStar(name=str(name)) | ast.MatchMapping(rest=str(name)):
                self._give(name, _unread, _start(node), 0, 0)
            case ast.alias(name=name, asname=other):
                self._give((other or name).split(".")[0], _unread, _start(node), 0, 0)
            case ast.Global(names=names) | ast.Nonlocal(names=names):
                for name in names:
                    self._give(name, _unread, _start(node), 0, 0)

    def _statement(self, node: ast.stmt) -> tuple[int, float]:
        path = self._paths[id(node)]
        return path[-1] if path else (0, 0)

    def _give(self, name: str, options: Callable[[], list[ast.expr] | None], order: tuple[int, int], block: int,
              index: float, new: bool = False) -> None:
        self._given.setdefault(name, []).append(_Given(options, order, block, index, new))

    def _bind(self, target: ast.expr, options: Callable[[], list[ast.expr] | None], block: int, index: float,
              new: bool = False) -> None:
        """``target`` is given one of ``options``."""
        if isinstance(target, ast.Name):
            self._give(target.id, options, _start(target), block, index, new)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for at, part in enumerate(target.elts):
                self._bind(part, partial(_part, options, at, target.elts), block, index)
        elif isinstance(target, ast.Starred):
            self._bind(target.value, _unread, block, index)

    def _passed(self, parameter: ast.arg) -> list[ast.expr] | None:
        """What the calls of a plain function of this code pass for one of its parameters."""
        arguments = self._parents[id(parameter)]
        function = self._parents[id(arguments)]
        if (not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)) or function.name not in self._made
                or function.decorator_list or isinstance(self._parents[id(function)], ast.ClassDef)
                or parameter not in arguments.args or arguments.defaults):
            return None
        passed = []
        for use in self._uses.get(function.name, ()):
            call = self._parents[id(use)]
            if not isinstance(call, ast.Call) or call.func is not use or any(
                    isinstance(a, ast.Starred) for a in call.args):
                return None
            given = [*call.args[len(arguments.posonlyargs) + arguments.args.index(parameter):][:1],
                     *(k.value for k in call.keywords if k.arg == parameter.arg)]
            if len(given) != 1:
                return None
            passed += given
        return passed

    def _reaching(self, name: str, path: Path) -> tuple[list[_Given], bool]:
        """The places whose value ``name`` may hold at ``path``, and whether one of an earlier step's may be left."""
        given, inside = self._given.get(name, []), dict(path)
        sure = [one.order for one in given if inside.get(one.block, -math.inf) > one.index]
        return [one for one in given if not sure or one.order >= max(sure)], not sure

    def _name(self, name: str, path: Path) -> Values:
        if name in self._unsure:
            return None
        given, earlier = self._reaching(name, path)
        if name == "computer" and not given and name not in self._held:
            return frozenset({APP})
        found = [self._all(given), *([self._held.get(name)] if earlier else [])]
        return None if None in found else frozenset().union(*found)

    def _builtin(self, name: str) -> bool:
        return name not in self._given and name not in self._held

    def _all(self, given: list[_Given]) -> Values:
        """Every value these places may give."""
        found = []
        for one in given:
            options = one.options()
            if options is None or id(one) in self._open:
                return None
            self._open.add(id(one))
            found += [self._value(option) for option in options]
            self._open.discard(id(one))
        return None if None in found else frozenset().union(*found)

    # --- expressions ------------------------------------------------------------------------------------------------

    def _value(self, node: ast.expr) -> Values:
        match node:
            case ast.Constant(value=value):
                if type(value) is int:
                    return frozenset({("number", value)})
                if isinstance(value, str) and value.isdecimal():  # read as a number, if as anything
                    return frozenset({("number", int(value))})
                return frozenset({TEXT if isinstance(value, str) else OTHER})
            case ast.Name(id=name):
                return self._name(name, self._paths[id(node)])
            case ast.IfExp(body=body, orelse=orelse):
                return self._any([body, orelse])
            case ast.BoolOp(values=values):
                return self._any(values)
            case ast.NamedExpr(value=value):
                return self._value(value)
            case ast.Tuple():
                return frozenset({POINT})
            case ast.Attribute(attr=attribute, value=inner):
                if attribute in _NO_ELEMENT:
                    return frozenset({POINT})
                if attribute == "element":
                    return frozenset({PICKS})
                return self._value(inner) if attribute == "target" else None
            case ast.Subscript(value=inner, slice=index) if not isinstance(index, ast.Slice):
                tables = self._tables(inner)
                return None if tables is None else self._any(
                    [one for table in tables for one in (table.values if isinstance(table, ast.Dict) else table.elts)])
            case ast.Call(func=ast.Name(id="int"), args=[inner], keywords=[]) if self._builtin("int"):
                values = self._value(inner)
                return values if values is not None and all(value[0] == "number" for value in values) else None
            case ast.Call(func=ast.Attribute(attr="app", value=inner)):
                return frozenset({APP}) if self._value(inner) == {APP} else None
            case ast.Call(func=ast.Attribute(attr="point" | "at")):
                return frozenset({POINT})
            case ast.Call(func=ast.Attribute(attr="element")):
                return self._element(node)
            case ast.Call(func=ast.Name() as kept) if self._value(kept) == {PICKS}:
                return self._element(node)
        return None

    def _any(self, nodes: list[ast.expr]) -> Values:
        found = [self._value(node) for node in nodes[:MOST + 1]]
        return None if not found or None in found or len(found) > MOST else frozenset().union(*found)

    def _element(self, call: ast.Call) -> Values:
        given = [*call.args, *(k.value for k in call.keywords if k.arg == "target")]
        if len(given) != 1 or any(k.arg is None for k in call.keywords):
            return None
        if isinstance(given[0], (ast.Dict, ast.List, ast.Tuple)):  # a role and a name, or a path of them
            return frozenset({NAMED})
        values = self._value(given[0])
        if values is None or not all(value == TEXT or value[0] == "number" for value in values):
            return None
        return frozenset(NAMED if value == TEXT else ("element", value[1]) for value in values)

    def _tables(self, node: ast.expr) -> list[ast.Dict | ast.List | ast.Tuple | ast.Set] | None:
        """The lists or tables written in the code that this may be, also under a name that is only ever read from."""
        if not isinstance(node, ast.Name):
            return [node] if _written(node) else None
        given, earlier = self._reaching(node.id, self._paths[id(node)])
        if node.id in self._unsure or earlier or len(given) != 1 or id(given[0]) in self._open or not all(
                map(self._only_read, self._uses.get(node.id, ()))):
            return None
        self._open.add(id(given[0]))
        options = given[0].options()
        self._open.discard(id(given[0]))
        if options is None or not all(
                _written(one) and (given[0].new or isinstance(one, ast.Tuple)) for one in options):
            return None
        return options

    def _only_read(self, use: ast.Name) -> bool:
        parent = self._parents[id(use)]
        if isinstance(parent, ast.Subscript):
            return parent.value is use and isinstance(parent.ctx, ast.Load)
        if isinstance(parent, ast.Attribute):
            return parent.attr in _READS
        return isinstance(parent, (ast.For, ast.AsyncFor, ast.comprehension)) and parent.iter is use

    def _items(self, source: ast.expr) -> list[ast.expr] | None:
        """What a loop over this goes through."""
        items = self._items_of(source)
        return items if items and len(items) <= MOST else None

    def _items_of(self, source: ast.expr) -> list[ast.expr] | None:
        match source:
            case ast.Constant(value=str(text)):
                return [ast.Constant(one) for one in text[:MOST + 1]]
            case ast.Call(func=ast.Name(id="range"), args=args, keywords=[]) if self._builtin("range") and all(
                    isinstance(arg, ast.Constant) and type(arg.value) is int for arg in args) and 0 < len(args) < 3:
                return [ast.Constant(one) for one in range(*(arg.value for arg in args))[:MOST + 1]]
            case ast.Call(func=ast.Attribute(attr="items" | "values" | "keys" as part, value=inner), args=[]):
                tables = self._tables(inner)
                if tables is None or not all(isinstance(table, ast.Dict) for table in tables):
                    return None
                return [one for table in tables for one in _part_of(table, part)]
        tables = self._tables(source)
        return None if tables is None else [
            one for table in tables for one in (table.keys if isinstance(table, ast.Dict) else table.elts)]


def _written(node: ast.expr) -> bool:
    """A list or a table with each of its items in the code."""
    if isinstance(node, ast.Dict):
        return None not in node.keys
    return isinstance(node, (ast.List, ast.Tuple, ast.Set)) and not any(
        isinstance(one, ast.Starred) for one in node.elts)


def _part_of(table: ast.Dict, part: str) -> list[ast.expr]:
    if part == "items":
        return [ast.Tuple([key, value], ast.Load()) for key, value in zip(table.keys, table.values, strict=True)]
    return table.values if part == "values" else table.keys


def _unread() -> None:
    """The options of a name whose value is not read here."""


def _part(options: Callable[[], list[ast.expr] | None], at: int, targets: list[ast.expr]) -> list[ast.expr] | None:
    """What the ``at``-th of ``targets`` is given when each option, which nothing can change, is taken apart."""
    values = options()
    if values is None or not all(
            isinstance(value, ast.Tuple) and len(value.elts) == len(targets)
            and not any(isinstance(part, ast.Starred) for part in (*value.elts, *targets)) for value in values):
        return None
    return [value.elts[at] for value in values]


def _elements(values: Iterable) -> set[int]:
    return {value[1] for value in values if value[0] == "element"}


def _start(node: ast.AST) -> tuple[int, int]:
    return getattr(node, "lineno", 0), getattr(node, "col_offset", 0)


def _end(node: ast.expr) -> tuple[int, int]:
    return node.end_lineno or 0, node.end_col_offset or 0
