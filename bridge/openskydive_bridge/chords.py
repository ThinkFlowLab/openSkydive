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
_ORDER = ("super", "ctrl", "alt", "shift")
# Terminal shortcuts such as Ctrl+C have separate checks in runs_commands.py.
_NAVIGATION = ("left", "right", "up", "down", "home", "end", "pageup", "pagedown")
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


def is_typing(name: str) -> bool:
    """A printable character, alone or with Shift (`+`, `shift+8`): what typing it would send."""
    key = name.removeprefix("shift+")
    return len(key) == 1 and key.isprintable() and not key.isspace()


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
    """What a chord of the table does; None for any other, and for one that cannot be read."""
    return None if unreadable_chord(chord) else RISKY_CHORDS.get(normalize_chord(chord))


@dataclass(frozen=True)
class Pressed:
    """The shortcuts of the table that a step's code shows it to press."""

    known: tuple[str, ...]  # normalized
    again: frozenset[str]  # those that may be pressed more than once
    unread: bool  # it may press keys that its code does not show as plain text


# These expressions can run repeatedly.
_AGAIN = (ast.For, ast.AsyncFor, ast.While, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.FunctionDef,
          ast.AsyncFunctionDef, ast.Lambda)


def read_keys(code: str) -> Pressed:
    """Find shortcuts for the prompt. The driver checks the final key at dispatch."""
    try:
        nodes = list(ast.walk(ast.parse(code)))
    except (SyntaxError, ValueError):
        return Pressed((), frozenset(), True)
    calls = {id(node.func): node for node in nodes if isinstance(node, ast.Call)}
    looped = {id(node) for loop in nodes if isinstance(loop, _AGAIN) for node in ast.walk(loop)}
    names = _given(nodes)
    presses = [node for node in nodes if isinstance(node, ast.Attribute) and node.attr == "press_key"]
    keys = [_key_of(calls.get(id(node))) for node in presses]
    counts: Counter[str] = Counter()
    for node, key in zip(presses, keys):
        for chord in _of_the_table(_texts(key, names)):
            counts[chord] += 2 if id(node) in looped else 1
    looked_up = any(isinstance(node, ast.Constant) and node.value == "press_key" for node in nodes)  # getattr(app, "press_key")
    unread = looked_up or not all(isinstance(key, ast.Constant) for key in keys)
    return Pressed(tuple(sorted(counts)), frozenset(chord for chord, count in counts.items() if count > 1), unread)


def _of_the_table(texts: set[str]) -> set[str]:
    return {normalize_chord(text) for text in texts if what_it_does(text) is not None}


def _key_of(call: ast.Call | None) -> ast.expr | None:
    if call is None:
        return None
    return call.args[0] if call.args else next((given.value for given in call.keywords if given.arg == "key"), None)


def _given(nodes: list[ast.AST]) -> dict[str, list[ast.expr]]:
    """What each name of the code is given, one by one or as a list to go through."""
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
    """A normalized chord as a person knows it: Cmd+Enter on a Mac, Win+Enter on Windows."""
    names = {"super": {"darwin": "Cmd", "win32": "Win"}.get(platform, "Super"), "return": "Enter", "escape": "Esc"}
    return "+".join(names.get(part, part.capitalize()) for part in name.split("+"))
