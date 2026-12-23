"""The driver's methods that send input, and where code takes one: in the code itself, or by a name an earlier call kept.

The driver's worker keeps the code's names between calls, so ``press = app.element(5).click`` in one call lets ``press()``
in the next one click. ``KEPT`` remembers the names that can reach an input method, from every call that was allowed.
Best effort on the code's text, as the gate is, and in doubt a name counts.
"""

import ast
import builtins
import re
from collections.abc import Iterator

INPUT_METHODS = (
    "click", "double_click", "right_click", "drag", "begin_drag", "drag_point", "release", "move_to", "move_and_observe",
    "scroll", "paste", "type_text", "press_key", "perform_action", "invoke", "open_menu", "close", "close_window", "focus",
    "reopen", "create",
)
_NAMED = re.compile(r"\b(?:getattr|" + "|".join(INPUT_METHODS) + r")\b")
_DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_RUN_LATER = (*_DEFINITIONS, ast.Lambda, ast.GeneratorExp)


def takes_input_method(code: str) -> bool:
    """Whether the code takes an input method from an object, as an attribute or through ``getattr``."""
    tree = parsed(code)
    if tree is None:
        return bool(_NAMED.search(code))  # the driver's Python may read what this one cannot
    return any(_methods(tree))


def parsed(code: str) -> ast.Module | None:
    try:
        return ast.parse(code)
    except (SyntaxError, ValueError):
        return None


def _methods(tree: ast.AST) -> Iterator[ast.AST]:
    """Each place under ``tree`` that takes an input method: an attribute, or a ``getattr`` that may give one."""
    looks = {id(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call) and _looks_up_no_input(node)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in INPUT_METHODS:
            yield node
        elif isinstance(node, ast.Name) and node.id == "getattr" and id(node) not in looks:
            yield node


def _looks_up_no_input(call: ast.Call) -> bool:
    """Whether a ``getattr`` call written like this one names its attribute, and it is not an input method."""
    match call.args:
        case [ast.Starred(), *_]:
            return False
        case [_, ast.Constant(value=str(name)), *_]:
            return name not in INPUT_METHODS
    return False


def _loaded(tree: ast.AST) -> set[str]:
    return {node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}


def _callees(tree: ast.AST) -> set[int]:
    """The expressions under ``tree`` that are called where they stand: ``press`` and ``steps[0]`` in ``steps[0](press())``."""
    called = {id(node.func): node.func for node in ast.walk(tree) if isinstance(node, ast.Call)}
    return set(called) | {id(node.value) for node in called.values() if isinstance(node, ast.Subscript)}


def _root(node: ast.AST) -> str | None:
    """The name an expression starts from: ``steps`` for ``steps[0].x``."""
    while isinstance(node, (ast.Attribute, ast.Subscript, ast.Call)):
        node = node.func if isinstance(node, ast.Call) else node.value
    return node.id if isinstance(node, ast.Name) else None


def _bindings(tree: ast.AST) -> Iterator[tuple[ast.AST, ast.AST]]:
    """Each target the code binds, in any scope, and what it is bound to."""
    for node in ast.walk(tree):
        match node:
            case ast.Assign(targets=targets, value=value):
                yield from ((target, value) for target in targets)
            case ast.AugAssign(target=target, value=value) | ast.NamedExpr(target=target, value=value):
                yield target, value
            case ast.AnnAssign(target=target, value=ast.AST() as value):
                yield target, value
            case ast.For(target=target, iter=value) | ast.AsyncFor(target=target, iter=value):
                yield target, value
            case ast.comprehension(target=target, iter=value):
                yield target, value
            case ast.withitem(context_expr=value, optional_vars=ast.AST() as target):
                yield target, value


Binding = tuple[str, ast.AST]  # a name, and what it is bound to or given


def _bound(tree: ast.AST) -> tuple[list[Binding], list[Binding]]:
    """The names the code binds, and the ones whose value it changes (``acts["go"] = x``)."""
    bound: list[Binding] = [(node.name, node) for node in ast.walk(tree) if isinstance(node, _DEFINITIONS)]
    changed: list[Binding] = []
    for target, value in _bindings(tree):
        for part in ast.walk(target):
            if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Store):
                bound.append((part.id, value))
            elif isinstance(part, (ast.Attribute, ast.Subscript)) and (root := _root(part)):
                changed.append((root, value))
    return bound, changed


class KeptNames:
    """The names calls bound in the driver's worker that can reach an input method."""

    def __init__(self) -> None:
        self._kept: dict[str, bool] = {}  # each such name, and whether calling it may hand back a method or a drag
        self._uses: dict[str, set[str]] = {}  # every name bound, and the names its value may share or call

    def clear(self) -> None:
        self._kept.clear()
        self._uses.clear()

    def used_by(self, code: str) -> bool:
        """Whether the code uses a kept name, other than one it first binds to something else itself."""
        if not self._kept:
            return False
        tree = parsed(code)
        if tree is None:
            return any(re.search(rf"\b{re.escape(name)}\b", code) for name in self._kept)
        fresh: set[str] = set()
        for statement in tree.body:
            if any(name in self._kept and name not in fresh for name in _loaded(statement)):
                return True
            match statement:
                case ast.Assign(targets=targets):
                    fresh |= {target.id for target in targets if isinstance(target, ast.Name)}
                case ast.FunctionDef(name=name):
                    fresh.add(name)
        return False

    def note(self, code: str) -> None:
        """Remember what this call leaves behind in the worker. It is called for every call that may run."""
        tree = parsed(code)
        if tree is None:
            return
        bound, changed = _bound(tree)
        for name, value in bound:
            self._uses.setdefault(name, set()).update(_shared(value))
        changed += self._handed_over(tree)
        before = None
        while before != self._kept:  # a name bound late in the code may be used in a loop or a function before
            before = dict(self._kept)
            self._spread(bound, changed)

    def _handed_over(self, tree: ast.AST) -> list[Binding]:
        """What the code passes to a call that may keep it: ``steps.append(x)``, or a function of the code's own."""
        found: list[Binding] = []
        for call in (node for node in ast.walk(tree) if isinstance(node, ast.Call)):
            root = _root(call.func)
            if root and (root in self._uses or not hasattr(builtins, root)) and _name(call.func) not in INPUT_METHODS:
                found += [(root, argument) for argument in (*call.args, *(k.value for k in call.keywords))]
        return found

    def _spread(self, bound: list[Binding], changed: list[Binding]) -> None:
        given = [(shared, value) for name, value in changed for shared in self._shared_with(name)]
        for name, value in bound + given:
            if self._reaches(value):
                self._keep(name, self._hands_back(value))
        for name, uses in self._uses.items():
            for used in uses & self._kept.keys():
                self._keep(name, self._kept[used])

    def _keep(self, name: str, hands_back: bool) -> None:
        self._kept[name] = self._kept.get(name, False) or hands_back

    def _shared_with(self, name: str) -> set[str]:
        """The name (but ``computer``) and every name its value may share: ``b.append(...)`` changes ``a`` after ``b = a``."""
        found, open_names = set(), [name]
        while open_names:
            if (at := open_names.pop()) not in found:
                found.add(at)
                open_names += self._uses.get(at, ())
        return found - {"computer"}

    def _reaches(self, value: ast.AST) -> bool:
        """Whether what this value is can send input later: a method not called where it is taken, a drag, a kept name,
        or code that runs later and does any of it."""
        if any(isinstance(node, _RUN_LATER) and (any(_methods(node)) or _loaded(node) & self._kept.keys())
               for node in ast.walk(value)):
            return True
        return self._leaves_method(value)

    def _leaves_method(self, tree: ast.AST) -> bool:
        called = _callees(tree)
        if any(id(method) not in called or _name(method) in ("begin_drag", "getattr") for method in _methods(tree)):
            return True
        return any(isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in self._kept
                   and (id(node) not in called or self._kept[node.id]) for node in ast.walk(tree))

    def _hands_back(self, value: ast.AST) -> bool:
        """Whether calling this value, or an item of it, may give a method or a drag, and not only send input."""
        if any(_name(method) in ("begin_drag", "getattr") for method in _methods(value)):
            return True
        if any(self._kept.get(name) for name in _loaded(value)):
            return True
        return any(isinstance(node, _RUN_LATER) and self._leaves_method(node) for node in ast.walk(value))


def _name(node: ast.AST) -> str | None:
    return node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else None


def _shared(value: ast.AST) -> set[str]:
    """The names a value may share something with, or call when it runs later. What a call made at once gives is its own."""
    if isinstance(value, _DEFINITIONS):
        return _loaded(value) - {argument.arg for argument in ast.walk(value) if isinstance(argument, ast.arg)}
    called = _callees(value)
    now = {node.id for node in ast.walk(value)
           if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and id(node) not in called}
    return now.union(*(_loaded(node) for node in ast.walk(value) if isinstance(node, _RUN_LATER)))


# The names in the driver's worker now: noted before a call runs, cleared when the driver confirms that its worker was reset.
KEPT = KeptNames()
