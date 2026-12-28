"""Which controls of a window get a number, and where each one is."""

import json
import re
from collections.abc import Mapping
from dataclasses import astuple, dataclass

from .controls import PRESSED, Control, controls, in_full, out_of_view

MOST = 99  # numbers of two digits; the controls after these have none
READ_WITHIN_S = 1.5  # for the places of a window's controls, one after the other
PLACES = "INSTANT_PLACES "
_DETAILS = re.escape("Captured details (same observation):")  # the driver shows each page that is asked for
SAME_PLACE = 2.0  # of the desktop's units, for a place that the system rounds
_WINDOW = r"(?m)^\d+(?= )"
_ROLES = "|".join(sorted((re.escape(role) for roles in PRESSED.values() for role in roles), key=len, reverse=True))
_NUMBERS = rf"(?im)^\d+(?= )|(?<![^\s|:])\d+(?= (?:[\[(][ x*-][\])] )?(?:{_ROLES})(?! \([^)]*disabled)(?: |$))"
_BOUNDS = r'(?m)^\s*"geometry\.bounds": (\{.*\})$'
_LINE = re.compile(rf"(?m)^{PLACES}(\{{.*\}})$")
_SHOWN_TOO = re.compile(rf"(?ms)^{_DETAILS}$.*?(?=^{PLACES})")
_ROOT = re.compile(r"(?m)^\d+(?= )")


@dataclass(frozen=True)
class Box:
    x: float
    y: float
    w: float
    h: float

    def has(self, other: "Box") -> bool:
        x, y = other.x + other.w / 2, other.y + other.h / 2
        return self.x <= x < self.x + self.w and self.y <= y < self.y + self.h

    def near(self, other: "Box") -> bool:
        return all(abs(mine - its) <= SAME_PLACE for mine, its in zip(astuple(self), astuple(other)))


@dataclass(frozen=True)
class Numbered:
    control: Control
    box: Box

    def is_still(self, now: "Numbered") -> bool:
        """Whether this is the same control with the same name in the same place."""
        before, after = self.control, now.control
        return (before.number, before.kind, before.name) == (after.number, after.kind, after.name) and self.box.near(now.box)


def look_lines(app: str, window: str, only: int | None) -> list[str]:
    """Code that reads the window and prints where it and its controls are, or where it and one of them are."""
    asked = f"re.findall({_NUMBERS!r}, seen.text)" if only is None else f"[*re.findall({_WINDOW!r}, seen.text)[:1], {only}]"
    return [
        "import json",
        "import re",
        "import time",
        f"seen = {app}.read(view='tree', window={window}, full=True)",
        "places, unread = [], 0",
        f"until = time.perf_counter() + {READ_WITHIN_S}",
        f"for number in sorted(set(map(int, {asked}))):",
        "    if time.perf_counter() > until:",
        "        unread += 1",
        "        continue",
        "    try:",
        "        told = seen.read_details(element=number, length=16384).text",
        "    except ComputerUseError:",
        "        continue",
        f"    found = re.search({_BOUNDS!r}, told)",
        "    if found:",
        "        place = json.loads(found[1])",
        "        if place.get('valid') is not False:",
        "            places.append([number, place.get('space'), *(place.get(key) for key in ('x', 'y', 'width', 'height'))])",
        f"print({PLACES!r} + json.dumps({{'places': places, 'unread': unread}}))",
    ]


def _box(place: list[object]) -> Box | None:
    sizes = [float(value) for value in place if isinstance(value, (int, float)) and not isinstance(value, bool)]
    return Box(*sizes) if len(sizes) == len(place) == 4 and sizes[2] > 0 and sizes[3] > 0 else None


def arranged(printed: str) -> str:
    """The tree and then the places, without the detail pages. Each system's driver shows them in an order of its own."""
    text = _SHOWN_TOO.sub("", printed)
    return "\n".join((_LINE.sub("", text), *(PLACES + places for places in _LINE.findall(text))))


def places_in(seen: str) -> tuple[dict[int, Box], int]:
    """Where the window and its controls are on the screen, and how many of them there was no time for."""
    lines = _LINE.findall(seen)
    told = json.loads(lines[0]) if len(lines) == 1 else {"places": [], "unread": 0}
    found = {row[0]: _box(row[2:]) for row in told["places"] if str(row[1]).endswith(":screen")}
    return {number: box for number, box in found.items() if box is not None}, told["unread"]


def pressable(seen: str) -> dict[int, Numbered]:
    """The controls that can be pressed and are inside the window, by the driver's number."""
    tree, (places, _) = _LINE.sub("", seen), places_in(seen)
    root = _ROOT.search(tree)
    window = places.get(int(root[0])) if root else None
    if window is None or not in_full(tree):
        return {}
    unseen = out_of_view(tree)
    return {control.number: Numbered(control, places[control.number]) for control in controls(tree)
            if control.kind in PRESSED and control.enabled and control.number in places
            and window.has(places[control.number]) and not unseen(control.number)}


def _one_for_each_place(found: Mapping[int, Numbered]) -> list[Numbered]:
    """A control around another of the same size is the same place to press; the one that has a name is kept. With two
    names nothing says which of them a press there means, and none is."""
    places: dict[Box, list[Numbered]] = {}
    for one in found.values():
        places.setdefault(one.box, []).append(one)
    named = [[one for one in group if one.control.name] or group for group in places.values()]
    return [group[0] for group in named if len({one.control.name for one in group}) == 1]


def number_them(seen: str) -> tuple[dict[int, Numbered], int]:
    """The controls by the number each gets, and how many got none."""
    shown = pressable(seen)
    found = _one_for_each_place(shown)
    places = {one.box for one in shown.values()} - {one.box for one in found}
    unclear = sum(one.box in places for one in shown.values())
    return dict(enumerate(found[:MOST], 1)), max(0, len(found) - MOST) + unclear + places_in(seen)[1]
