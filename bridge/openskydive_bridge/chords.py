"""Key chords: how they are written, and which of them do something hard to take back."""

import ast
from collections import Counter
from dataclasses import dataclass

from .messages import Message

_MODIFIERS = {
    "cmd": "super", "command": "super", "meta": "super", "super": "super", "win": "super", "windows": "super",
    "ctrl": "ctrl", "control": "ctrl", "alt": "alt", "option": "alt", "opt": "alt", "shift": "shift",
}
_KEY_NAMES = {"enter": "return", "esc": "escape", "del": "delete", "backspace": "backspace"}
RISKY_CHORDS = {chord: Message(f"shortcut.{does}") for chord, does in {
    "super+q": "quits",
    "super+w": "closes",
    "super+shift+w": "closesAllTabs",
    "super+alt+w": "closesAll",
    "super+return": "sends",
    "super+backspace": "deletes",
    "super+delete": "deletes",
    "super+shift+return": "sends",
    "super+shift+d": "sends",
    "super+alt+j": "erasesJunk",
    "super+alt+q": "quits",
    "super+shift+backspace": "emptiesTrash",
    "super+shift+delete": "emptiesTrash",
    "super+alt+shift+backspace": "emptiesTrashAtOnce",
    "super+alt+shift+delete": "emptiesTrashAtOnce",
    "super+shift+q": "logsOut",
    "super+alt+shift+q": "logsOutAtOnce",
    "super+ctrl+q": "locks",
    "super+alt+escape": "forceQuit",
    "super+alt+shift+escape": "forcesToQuit",
    "super+ctrl+f4": "closesDesktop",
    "alt+f4": "closesWindow",
    "alt+s": "sendsInOutlook",
    "ctrl+w": "closes",
    "ctrl+shift+w": "closesAllTabs",
    "ctrl+f4": "closesDocument",
    "ctrl+q": "quits",
    "ctrl+shift+q": "quits",
    "ctrl+return": "sends",
    "ctrl+shift+return": "sends",
    "ctrl+shift+d": "discards",
    "shift+delete": "deletesForGood",
    "shift+backspace": "deletesForGood",
}.items()}
# Those that delete for good, which are asked about in Normal mode too.
DELETE_FOR_GOOD = frozenset(chord for chord, does in RISKY_CHORDS.items()
                            if does.code in ("shortcut.deletesForGood", "shortcut.emptiesTrash", "shortcut.emptiesTrashAtOnce"))
# In the Finder this skips the Trash. In other apps it does something else, so the table above leaves it out.
IN_FINDER = frozenset({"super+alt+backspace", "super+alt+delete"})
_ORDER = ("super", "ctrl", "alt", "shift")
# Terminal shortcuts such as Ctrl+C have separate checks in runs_commands.py.
_NAVIGATION = ("left", "right", "up", "down", "home", "end", "pageup", "pagedown")
KEY_ALIASES = frozenset((*_MODIFIERS, *_NAVIGATION, *_KEY_NAMES, *_KEY_NAMES.values()))
# The driver's refusal (patch 0088) of a shortcut that the person did not approve. It names only the menu as another way.
_NOT_APPROVED = "cannot receive the shortcut as one unit"
SHORTCUT_ALONE = ("(openSkydive can ask the user to allow a shortcut only when it stands alone. Do not go through menus for it: "
                  "give the shortcut and the predictable steps around it as steps of one run_plan, or press it in a "
                  "computer_use call that does nothing else, with its window number written as a number. Lines before the shortcut may have run.)")
# Not asked about, but what follows needs a check first.
MAY_OPEN = frozenset({"ctrl+n", "ctrl+shift+n", "ctrl+t", "ctrl+s", "ctrl+l"})
SAFE_CHORDS = frozenset(
    [f"{m}+{k}" for m in ("super", "ctrl") for k in ("a", "x", "v", "y", "f", "g", *_NAVIGATION)]
    + [f"super+{k}" for k in ("c", "z")] + [f"ctrl+{k}" for k in ("c", "z")] + [*MAY_OPEN]
    + [f"{m}+shift+{k}" for m in ("super", "ctrl") for k in ("z", "g", *_NAVIGATION)]
    + [f"shift+{k}" for k in ("tab", *_NAVIGATION)]
    + [f"alt+{k}" for k in _NAVIGATION] + [f"alt+shift+{k}" for k in _NAVIGATION]
)


def normalize_chord(chord: str) -> str:
    """'Cmd+Shift+T' -> 'super+shift+t': modifiers in a fixed order, the key last, all lower case."""
    text = chord.strip()
    if text == "+":
        return "+"
    parts = [p.strip() for p in text.split("+")]
    if text.endswith("++"):
        parts = parts[:-2] + ["+"]
    *mods, key = parts
    if not key:
        raise ValueError(f"empty key in {chord!r}")
    try:
        names = {_MODIFIERS[m.lower()] for m in mods}
    except KeyError as error:
        raise ValueError(f"unknown modifier {error.args[0]!r} in {chord!r}") from None
    key = key.lower()
    return "+".join([m for m in _ORDER if m in names] + [_KEY_NAMES.get(key, key)])


# The driver's names of Windows keys, where it has several for one (``_WINDOWS_ALIASES`` in its protocol/validation.py).
_ON_WINDOWS = {
    "enter": "return", "esc": "escape", "del": "delete", "ins": "insert", "spacebar": "space", "contextmenu": "apps",
    "arrowup": "up", "arrowdown": "down", "arrowleft": "left", "arrowright": "right",
    "pageup": "page_up", "pgup": "page_up", "page up": "page_up",
    "pagedown": "page_down", "pgdn": "page_down", "pgdown": "page_down", "page down": "page_down",
    "minus": "-", "equal": "=", "equals": "=", "plus": "+", "win": "super", "windows": "super", "control": "ctrl",
}


def windows_key(chord: str) -> tuple[frozenset[str], str]:
    """The keys held and the key pressed, by the one name that the driver has for each on Windows, in lower case. It sends no
    key that it has no name for."""
    text = chord.strip().lower()
    if text == "+":
        return frozenset({"shift"}), "="
    *held, key = [*text[:-2].split("+"), "+"] if text.endswith("++") else text.split("+")
    names = [_ON_WINDOWS.get(part.strip(), part.strip()) for part in (*held, key)]
    more = {"+": "=", "?": "/"}.get(names[-1])
    return frozenset(names[:-1]) | ({"shift"} if more else frozenset()), more or names[-1]


def may_open_menu(chord: str) -> bool:
    """Whether this key opens a menu on Windows: the menu key, or Alt and a letter, which opens one of a menu bar."""
    held, key = windows_key(chord)
    if key in ("apps", "menu", "f10", "alt"):
        return True
    return "alt" in held and "ctrl" not in held and (key == "space" or len(key) == 1)  # Ctrl and Alt write a character


def is_typing(name: str) -> bool:
    """A printable character, alone or with Shift (`+`, `shift+8`): what typing it would send."""
    key = name.removeprefix("shift+")
    return len(key) == 1 and key.isprintable() and not key.isspace()


def types_a_character(chord: str) -> bool:
    """Whether this key puts a character into a field."""
    return not unreadable_chord(chord) and is_typing(normalize_chord(chord))


def deletes_in_finder(chord: str) -> bool:
    """Whether this key deletes past the Trash where the Finder gets it."""
    return not unreadable_chord(chord) and normalize_chord(chord) in IN_FINDER


def unreadable_chord(chord: str) -> bool:
    """Whether a key step's chord is one this cannot read: it is asked about, and sent as written."""
    try:
        normalize_chord(chord)
    except ValueError:
        return True
    return False


def risky_chord(chord: str) -> str | None:
    """Plain keys use the step's risk flag and the text checks."""
    try:
        name = normalize_chord(chord)
    except ValueError:
        return f"key {chord!r} is not a chord this can read"
    if "+" not in name or name in SAFE_CHORDS or is_typing(name):
        return None
    why = RISKY_CHORDS.get(name)
    return f"key {name} {why}" if why is not None else f"key {name} is a shortcut not known to be harmless"


def what_it_does(chord: str) -> Message | None:
    return None if unreadable_chord(chord) else RISKY_CHORDS.get(normalize_chord(chord))


@dataclass(frozen=True)
class Pressed:
    stored: bool
    known: tuple[str, ...]  # normalized
    again: frozenset[str]  # those that may be pressed more than once
    unread: bool  # it may press keys that its code does not show as plain text
    in_finder: bool = False  # it shows a key of ``IN_FINDER``, for whatever app


_AGAIN = (ast.For, ast.AsyncFor, ast.While, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.FunctionDef,
          ast.AsyncFunctionDef, ast.Lambda)


def read_keys(code: str) -> Pressed:
    """Find shortcuts for the prompt. The driver checks the final key at dispatch."""
    try:
        nodes = list(ast.walk(ast.parse(code)))
    except (SyntaxError, ValueError):
        return Pressed(False, (), frozenset(), True)
    match nodes[0]:
        case ast.Module(body=[ast.Assign(targets=[ast.Name()], value=ast.Attribute(attr="press_key", value=receiver))]):
            match receiver:
                case ast.Name() | ast.Call(func=ast.Attribute(value=ast.Name(id="computer"), attr="app"), args=[ast.Constant()], keywords=[]):
                    return Pressed(True, (), frozenset(), False)
    looped = {id(node) for loop in nodes if isinstance(loop, _AGAIN) for node in ast.walk(loop)}
    return _pressed_in(nodes, looped)


def _pressed_in(nodes: list[ast.AST], looped: set[int]) -> Pressed:
    calls = {id(node.func): node for node in nodes if isinstance(node, ast.Call)}
    names = _given(nodes)
    presses = [node for node in nodes if isinstance(node, ast.Attribute) and node.attr == "press_key"]
    keys = [_key_of(calls.get(id(node))) for node in presses]
    counts: Counter[str] = Counter()
    for node, key in zip(presses, keys):
        for chord in {normalize_chord(text) for text in _texts(key, names) if what_it_does(text) is not None}:
            counts[chord] += 2 if id(node) in looped else 1
    in_finder = any(deletes_in_finder(text) for key in keys for text in _texts(key, names))
    unread = _unresolved(nodes, keys)
    return Pressed(False, tuple(sorted(counts)), frozenset(chord for chord, count in counts.items() if count > 1), unread, in_finder)


def _unresolved(nodes: list[ast.AST], keys: list[ast.expr | None]) -> bool:
    return any(isinstance(node, ast.Constant) and node.value == "press_key" for node in nodes) or not all(isinstance(key, ast.Constant) for key in keys)


def _key_of(call: ast.Call | None) -> ast.expr | None:
    if call is None:
        return None
    return call.args[0] if call.args else next((given.value for given in call.keywords if given.arg == "key"), None)


def _app_call(node: ast.expr) -> bool:
    match node:
        case ast.Call(func=ast.Attribute(value=ast.Name(id="computer"), attr="app"), args=[ast.Constant()], keywords=[]):
            return True
    return False


def _single_call(code: str, methods: tuple[str, ...] = ("press_key",)) -> ast.Call | None:
    try:
        body = ast.parse(code).body
    except (SyntaxError, ValueError):
        return None
    match body:
        case [ast.Assign(targets=[ast.Name(id=name)], value=value), ast.Expr(value=call)] if _app_call(value):
            bound = name
        case [ast.Expr(value=call)]:
            bound = ""
        case _:
            return None
    match call:
        case ast.Call(func=ast.Attribute(attr=method, value=receiver)) if method in methods and _shortcut_receiver(receiver, bound):
            return call
    return None


def _shortcut_receiver(receiver: ast.expr, bound: str) -> bool:
    if isinstance(receiver, ast.Name):
        return receiver.id != "computer" and (not bound or bound == receiver.id)
    return not bound and _app_call(receiver)


def app_shortcut(code: str) -> str | None:
    """A single literal app shortcut that Windows can send within a window."""
    call = _single_call(code)
    if not call or len(call.args) > 1:
        return None
    if any(k.arg not in {"window", "key", "observe"} or not isinstance(k.value, ast.Constant) for k in call.keywords):
        return None
    key = _key_of(call)
    if not isinstance(key, ast.Constant) or not isinstance(key.value, str):
        return None
    return key.value if _within_window(key.value) else None


def refused_with_other_code(code: str, said: str) -> str | None:
    """What the model is told when the driver refused a shortcut that could be asked about, had it stood alone."""
    if _NOT_APPROVED not in said or app_shortcut(code):
        return None
    nodes = list(ast.walk(ast.parse(code)))
    elements = {name for name, values in _given(nodes).items() if any(map(_names_an_element, values))}
    return SHORTCUT_ALONE if any(_shortcut_to_an_app(node, elements) for node in nodes) else None


def _names_an_element(value: ast.expr) -> bool:
    return any(isinstance(node, ast.Attribute) and node.attr == "element" for node in ast.walk(value))


def _shortcut_to_an_app(node: ast.AST, elements: set[str]) -> bool:
    """Whether this call could be asked about alone, once its window is a number; an element's press never is."""
    match node:
        case ast.Call(func=ast.Attribute(value=ast.Name(id=name))) if name in elements:
            return False
        case ast.Call(func=func, args=args, keywords=keywords):
            bare = ast.Call(func, args, [given for given in keywords if given.arg != "window"])
            return app_shortcut(ast.unparse(bare)) is not None
    return False


def _within_window(text: str) -> bool:
    try:
        chord = normalize_chord(text)
    except ValueError:
        return False
    *mods, last = chord.replace("++", "+plus").split("+")
    if last == "escape" or last == "tab" and "alt" in mods:
        return False
    return set(mods) - {"shift"} in ({"ctrl"}, {"alt"})


def _given(nodes: list[ast.AST]) -> dict[str, list[ast.expr]]:
    names: dict[str, list[ast.expr]] = {}
    for node in nodes:
        match node:
            case ast.Assign(targets=targets, value=value):
                pass
            case ast.For(target=target, iter=value) | ast.comprehension(target=target, iter=value):
                targets = [target]
            case _:
                continue
        for target in targets:
            if isinstance(target, ast.Name):
                names.setdefault(target.id, []).append(value)
    return names


def _texts(value: ast.expr | None, names: dict[str, list[ast.expr]]) -> set[str]:
    pending = [value]
    seen: set[str] = set()
    texts: set[str] = set()
    while pending:
        match pending.pop():
            case ast.Constant(value=str(text)):
                texts.add(text)
            case ast.List(elts=parts) | ast.Tuple(elts=parts) | ast.Set(elts=parts):
                pending.extend(parts)
            case ast.IfExp(body=body, orelse=orelse):
                pending.extend((body, orelse))
            case ast.Name(id=name) if name not in seen:
                seen.add(name)
                pending.extend(names.get(name, []))
    return texts


def shown_chord(name: str, platform: str) -> str:
    names = {"super": {"darwin": "Cmd", "win32": "Win"}.get(platform, "Super"), "return": "Enter", "escape": "Esc"}
    return "+".join(names.get(part, part.capitalize()) for part in name.split("+"))


def windows_input(code: str, progress: dict) -> tuple[str, str, str] | None:
    """Only attribute an error to one isolated app input. A read may quote arbitrary receipt text."""
    call = _single_call(code, ("press_key", "type_text"))
    if call is None or any(isinstance(node, ast.Call) and not _app_call(node) for node in ast.walk(call) if node is not call):
        return None
    intent = "key" if call.func.attr == "press_key" else "insert"
    receipts = progress.get("receipts") or []
    failure = progress.get("failure") or {}
    dispatch = "unknown"
    if progress.get("completion") == "finished":
        if not receipts and failure.get("effect") == "none" and not failure.get("receipt"):
            dispatch = "refused"
        elif len(receipts) == 1 and receipts[0].get("intent") == intent:
            status = receipts[0].get("status")
            if status in ("verified", "dispatched"):
                dispatch = status
    if dispatch == "verified":
        return intent, dispatch, ""
    if dispatch == "refused":
        advice = ("Respect any denial. If allowed, look for the equivalent menu command or button." if intent == "key" else
                  "Check that the document is editable and the caret is in the body.")
    else:
        check = "the command took effect" if intent == "key" else "the requested text appeared at the caret"
        advice = f"Read the window to verify that {check} before continuing. Do not repeat blindly."
    return intent, dispatch, f"Windows {intent} dispatch: {dispatch}. {advice} If blocked, report the incomplete step."
