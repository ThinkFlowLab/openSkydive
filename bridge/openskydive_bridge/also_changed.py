"""What a step also changed, in words for the model: other fields than the one it filled in, and a menu that closed.

A form can put other fields back when one is chosen (another course: the day, the number of seats and the lunch return to
the standard). The list of changes has that, and the model saved without reading it. Read from the driver's Windows trees;
a tree with other words for a field's state gives no note."""

import re
from collections.abc import Callable, Iterable, Mapping

_FIELD = re.compile(r"(?P<role>checkbox|radio button|combo box|edit|slider|spin button)(?: \((?P<states>[^()\n]*)\))? (?P<rest>.*)", re.S)
_VALUE = re.compile(r', Value: ("(?:[^"\\]|\\.)*"|[^,\n]*)')
_ROW = re.compile(r'list item(?: \([^()\n]*\))? (?P<name>"(?:[^"\\]|\\.)*"|[^,\n]*)')
_MOST, _LONGEST = 6, 40
NOTE = ("Filling in this field also changed others: {changes}. Unless the task asks for that, put each one back before you "
        "save, send or finish.")

MENU_CLOSED = ("The menu closed in this step. If the click was on one of its items, that item has been carried out: do not choose it "
               "again to check.")
_MENU = re.compile(r"menu item \((?:[^()\n]*, )?(expanded|collapsed)[,)]")

_ITEM = re.compile(r"menu item \((?P<on>on, )?[^()\n]*\) (?P<name>[^\n]+?)(?=, Secondary Actions: |, Value: |$)")


def _field(words: str) -> tuple[str, str, str] | None:
    """The role, name and state of a field that a person can fill in; None for anything else."""
    found = _FIELD.match(words)
    states = {state.strip() for state in (found["states"] or "").split(",")} if found else set()
    if found is None or states & {"read-only", "disabled", "reported disabled"}:
        return None
    name = found["rest"].split(", Value: ")[0].split(", Secondary Actions: ")[0].strip()
    match found["role"]:
        case "checkbox":
            state = next((one for one in ("on", "off") if one in states), "")
        case "radio button":
            state = "chosen" if "selected" in states else "not chosen"
        case _:
            value = _VALUE.search(found["rest"])
            state = value[1].strip('"') or "empty" if value and value[1] != "<unavailable>" else ""
    return (found["role"], name, state) if name and state else None


def note(after: Mapping[int, list[str]], before: Callable[[int], str], pressed: Iterable[int]) -> str:
    """``after``: the elements in the changes that the step returned. ``before``: an element's words until then. ``pressed``:
    the elements that the step acted on."""
    pressed = set(pressed)
    changed = {}
    for number, words in after.items():
        old, new = _field(before(number)), _field(words[-1]) if words else None
        if old and new and old[:2] == new[:2] and old[2] != new[2]:
            changed[number] = (*new, old[2])
    rows = {row["name"].strip('"') for row in map(_ROW.match, map(before, pressed)) if row}
    filled = {number for number, (role, _, state, _) in changed.items()
              if number in pressed or role == "combo box" and state in rows}
    if not filled:
        return ""  # a button, or a record of a list, may fill in every field
    a_radio = any(changed[number][0] == "radio button" for number in filled)
    others = [f"{name} is now {_short(state)}" + ("" if role == "radio button" else f" (it was {_short(old)})")
              for number, (role, name, state, old) in changed.items()
              if number not in filled and not (role == "radio button" and (a_radio or state == "not chosen"))]
    left = len(others) - _MOST
    return NOTE.format(changes="; ".join(others[:_MOST]) + (f"; and {left} more" if left > 0 else "")) if others else ""


def menu_closed(after: Mapping[int, list[str]], before: Callable[[int], str], pressed: Iterable[int]) -> str:
    """The same arguments as ``note``, for a step that clicked."""
    now = {number: found[1] for number, words in after.items() if words and (found := _MENU.match(words[-1]))}
    closed = any(state == "collapsed" and number not in pressed and (was := _MENU.match(before(number))) and was[1] == "expanded"
                 for number, state in now.items())
    return MENU_CLOSED if closed and "expanded" not in now.values() else ""


def menu_ticks(after: Mapping[int, list[str]], before: Callable[[int], str]) -> str:
    """The menu items whose tick is not as it was when their menu was last open: Windows names a tick, and not its absence."""
    said = {}
    for number, words in after.items():
        new, old = _ITEM.match(words[-1]) if words else None, _ITEM.match(before(number))
        if new and old and new["name"] == old["name"] and bool(new["on"]) != bool(old["on"]):
            said[new["name"]] = f"{new['name']} is now {'on (it was off)' if new['on'] else 'off (it was on)'}."
    return " ".join(said.values())


def _short(state: str) -> str:
    return state if len(state) <= _LONGEST else state[:_LONGEST] + "\u2026"
