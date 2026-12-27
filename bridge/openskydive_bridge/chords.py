"""Key chords: how they are written, and which of them do something hard to take back."""

_MODIFIERS = {
    "cmd": "super", "command": "super", "meta": "super", "super": "super", "win": "super",
    "ctrl": "ctrl", "control": "ctrl", "alt": "alt", "option": "alt", "opt": "alt", "shift": "shift",
}
_KEY_NAMES = {"enter": "return", "esc": "escape", "del": "delete", "backspace": "backspace"}
RISKY_CHORDS = {
    "super+q": "quits the app",
    "super+w": "closes the window or tab",
    "super+alt+w": "closes all windows",
    "super+return": "sends (mail, chat)",
    "super+backspace": "deletes (moves to Trash, deletes a message or line)",
    "super+delete": "deletes (moves to Trash, deletes a message or line)",
    "super+shift+backspace": "empties the Trash",
    "super+alt+shift+backspace": "empties the Trash without asking",
    "super+shift+q": "logs out",
    "super+alt+shift+q": "logs out without asking",
    "super+ctrl+q": "locks the screen",
    "super+alt+escape": "opens Force Quit",
    "alt+f4": "closes the window",
    "ctrl+w": "closes the window or tab",
    "ctrl+q": "quits the app",
    "ctrl+return": "sends (mail, chat)",
    "shift+delete": "deletes without the Recycle Bin",
}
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
