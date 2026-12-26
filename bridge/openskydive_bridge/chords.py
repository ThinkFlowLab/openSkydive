"""Key chords: how they are written, and which of them do something hard to take back."""

from collections.abc import Iterable
from dataclasses import dataclass

from .messages import Message

# Key chords that do something hard to take back, recognised from the chord alone, on any of the three
# desktops (PR #6's executor/risk.py, which had only the macOS chords). A plain Return that submits is not
# here: that needs the step's own risky flag or the gate's words.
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
# Chords with a modifier that only edit, select or move within what has the focus. Any other chord with
# a modifier is asked about: a list of the dangerous ones is never complete (one more modifier, another
# desktop's binding), a list of the harmless ones can be.
# Ctrl+C and Ctrl+Z interrupt and suspend in a terminal: there, every key is asked about (runs_commands.py). So are
# Ctrl+N, Ctrl+Shift+N and Ctrl+T, which elsewhere open something empty, Ctrl+L, which goes to an address bar (not Super+L:
# Win+L locks the screen), and Ctrl+S, which saves the file that is open or
# asks for a name: replacing another file is asked about where the app asks (gate.py).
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
    """Why a key step needs the user's yes: a chord with a modifier that is not only editing or moving.

    A key with no modifier (Return, Escape, a letter, Delete) is judged as typing is: by the step's
    own risky mark and the gate. A chord that cannot be read is asked about.
    """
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
    """The keys of a step that are asked about."""

    known: tuple[str, ...]  # chords of the table, normalized
    unknown: tuple[str, ...]  # as the code writes them: not a chord this can read
    unread: bool  # the code does not show every key that it may press

    def __bool__(self) -> bool:
        return bool(self.known or self.unknown or self.unread)


def asked_about(keys: Iterable[frozenset[str] | None]) -> Pressed:
    """Those of these keys that are asked about; None stands for keys that the code does not show."""
    each = list(keys)
    written = sorted(set().union(*(some for some in each if some is not None)))
    known = {normalize_chord(chord) for chord in written if what_it_does(chord) is not None}
    return Pressed(tuple(sorted(known)), tuple(filter(unreadable_chord, written)), None in each)


def shown_chord(name: str, platform: str) -> str:
    """A normalized chord as a person knows it: Cmd+Enter on a Mac, Win+Enter on Windows."""
    names = {"super": {"darwin": "Cmd", "win32": "Win"}.get(platform, "Super"), "return": "Enter", "escape": "Esc"}
    return "+".join(names.get(part, part.capitalize()) for part in name.split("+"))
