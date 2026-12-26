"""A turn of the mouse wheel over a web page: where it turns, and whether the page moved."""

import base64
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .commands.shortcut import Wheel
from .pixels import compare, decode
from .pointer import RULERS, png_size

# Parts of the window's width and height, tried in this order until the page moves. At the right edge no field, list or map lies under
# the wheel, but some pages have a fixed strip there. The middle can hold a number field, which the wheel changes while it has the keyboard.
PLACES = ((0.985, 0.6), (0.5, 0.6))
_BELOW_THE_BARS = 0.25  # what changes above this part of the window can be the browser's own
# Stands for the picture of a window that is not looked at, in Dry run and Guide.
NO_PICTURE = base64.b64encode(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + bytes((0, 0, 1, 0)) * 2).decode()
_FAR_ENOUGH = 0.15  # of the window's height; the shortest turn moves the page by more
ON_A_NUMBER = "INSTANT_ON_A_NUMBER"


@dataclass(frozen=True)
class Seen:
    """A window in the picture that the driver gave out of it, and the place in ``PLACES`` where the wheel turns."""

    app_id: int
    window_ref: int
    picture: str  # a PNG in base64, the driver's rulers included
    place: int


def picture_in(content: Sequence[Mapping[str, Any]]) -> str | None:
    """The largest picture of an answer of the driver: a small window of the browser's own comes with one of its own."""
    pictures = [str(block["data"]) for block in content if block.get("type") == "image"]
    return max((picture for picture in pictures if png_size(picture)), key=lambda picture: math.prod(png_size(picture) or ()), default=None)


def turn_lines(app: str, seen: Seen, wheel: Wheel, sent: str) -> list[str]:
    """The script of the turn: it says ``sent`` once the wheel turned, then gives out the window as it is now, and says when a number
    field, or a control that is not known, has the keyboard. Only macOS tells that in the tree that it reads after a turn."""
    size = png_size(seen.picture)
    assert size is not None  # picture_in
    across, down = ((side - ruler) * part for side, ruler, part in zip(size, RULERS, PLACES[seen.place]))
    return [
        f"app = {app}",
        f"after = app.scroll({json.dumps(wheel.direction)}, at=({across:.1f}, {down:.1f}), pages={wheel.pages}, window={seen.window_ref}).observation",
        f"print({json.dumps(sent)})",
        "if after is None or after.screenshot is None:",
        "    try:",
        f'        app.read(view="image", window={seen.window_ref})',
        # On macOS the driver can give the window another number after a turn; the app's window that is current is then this one.
        "    except Exception:",
        '        app.read(view="image")',
        "text = '' if after is None else after.text",
        "held = text.partition('at capture: element ')[2].partition('.')[0]",
        "if not held or any(line.strip().startswith(held + ' ') and 'AXIncrement' in line for line in text.splitlines()):",
        f"    print({json.dumps(ON_A_NUMBER)})",
    ]


def page_moved(before: str, after: str) -> bool:
    """Whether what changed below the browser's bars reaches over enough of the height: a small window of the browser's own that goes, or
    a blinking caret, does not. True too when the size changed, so that they cannot be compared."""
    first, second = (decode(base64.b64decode(picture)) for picture in (before, after))
    width, height = (side - ruler for side, ruler in zip(first.size, RULERS))
    change = compare(first, second, (0, round(height * _BELOW_THE_BARS), width, height))
    if not change.comparable:
        return True
    return change.bbox is not None and change.bbox[3] - change.bbox[1] > height * _FAR_ENOUGH
