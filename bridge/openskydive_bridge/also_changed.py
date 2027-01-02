"""What a step also changed, in words for the model: other fields than the one it filled in, and a menu that closed.

Read from the driver's Windows trees; a tree with other words for a field's state gives no note."""

import re
from collections.abc import Callable, Iterable, Mapping

from .element_labels import tree_labels

_FIELD = re.compile(r"(?P<role>checkbox|radio button|combo box|edit|slider|spin button)(?: \((?P<states>[^()\n]*)\))? (?P<rest>.*)", re.S)
_VALUE = re.compile(r', Value: ("(?:[^"\\]|\\.)*"|[^,\n]*)')
_ROW = re.compile(r'list item(?: \([^()\n]*\))? (?P<name>"(?:[^"\\]|\\.)*"|[^,\n]*)')
_MOST, _LONGEST = 6, 40
NOTE = ("Filling in this field also changed others: {changes}. The program did that. Before you save, send or finish, check each "
        "against the task: leave one that follows from what you filled in, and put back one that the task wants as it was.")
MENU_CLOSED = ("The menu closed in this step. If the click was on one of its items, that item has been carried out: do not choose it "
               "again to check.")
_MENU = re.compile(r"menu item \((?:[^()\n]*, )?(expanded|collapsed)[,)]")
_ITEM = re.compile(r"menu item \((?P<on>on\b)?[^()\n]*\) (?P<name>[^\n]+?)(?=, Secondary Actions: |, Value: |$)")


def notes(changes: str, before: Callable[[int], str], pressed: Iterable[object], clicked: bool) -> list[str]:
    """``changes``: the trees of a step that went through. ``pressed``: the element of each of its actions, None for one that
    named no element and may have filled in any field. ``clicked``: whether one of them was a click."""
    after, numbers = tree_labels(changes), {one for one in pressed if type(one) is int}
    named = all(type(one) is int for one in pressed)
    said = [note(after, before, numbers) if named else "", menu_ticks(after, before), menu_closed(after, before, numbers) if clicked else ""]
    return [one for one in said if one]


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


def _row(words: str) -> str:
    row = _ROW.match(words)
    return row["name"].strip('"') if row else ""


def note(after: Mapping[int, list[str]], before: Callable[[int], str], pressed: Iterable[int]) -> str:
    """``after``: the elements in the changes that the step returned. ``before``: an element's words until then. ``pressed``:
    the elements that the step acted on."""
    pressed = set(pressed)
    changed = {}
    for number, words in after.items():
        old, new = _field(before(number)), _field(words[-1]) if words else None
        if old and new and old[:2] == new[:2] and old[2] != new[2]:
            changed[number] = (*new, old[2])
    rows = {row for number in pressed if (row := _row(before(number)))}
    filled = {number for number, (role, _, state, _) in changed.items()
              if number in pressed or role == "combo box" and state in rows}
    chosen = {changed[number][2] for number in filled if changed[number][0] == "combo box"}
    if not filled or not all(_field(before(number)) or _row(before(number)) in chosen for number in pressed):
        return ""  # a button, or a record of a list, may fill in every field
    a_radio = any(changed[number][0] == "radio button" for number in filled)
    others = [f'"{_short(name)}" is now {_short(state)}' + ("" if role == "radio button" else f" (it was {_short(old)})")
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
            said[new["name"]] = f'"{_short(new["name"])}" is now {"on (it was off)" if new["on"] else "off (it was on)"}.'
    return " ".join(said.values())


def _short(state: str) -> str:
    return state if len(state) <= _LONGEST else state[:_LONGEST] + "\u2026"
