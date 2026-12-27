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

# A wheel turn in the middle may change a focused number field.
PLACES = ((0.985, 0.6), (0.5, 0.6))
_BELOW_THE_BARS = 0.25  # what changes above this part of the window can be the browser's own
_FAR_ENOUGH = 0.15  # of the window's height; the shortest turn moves the page by more
ON_A_NUMBER = "INSTANT_ON_A_NUMBER"


@dataclass(frozen=True)
class Seen:
    app_id: int
    window_ref: int
    picture: str  # a PNG in base64, the driver's rulers included
    place: int


def picture_in(content: Sequence[Mapping[str, Any]]) -> str | None:
    pictures = [str(block["data"]) for block in content if block.get("type") == "image"]
    return max((picture for picture in pictures if png_size(picture)), key=lambda picture: math.prod(png_size(picture) or ()), default=None)


def turn_lines(app: str, seen: Seen, wheel: Wheel, sent: str) -> list[str]:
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


def page_moved(before: str, after: str) -> bool | None:
    """A resize leaves the scroll distance unknown."""
    first, second = (decode(base64.b64decode(picture)) for picture in (before, after))
    width, height = (side - ruler for side, ruler in zip(first.size, RULERS))
    change = compare(first, second, (0, round(height * _BELOW_THE_BARS), width, height))
    if not change.comparable:
        return None
    return change.bbox is not None and change.bbox[3] - change.bbox[1] > height * _FAR_ENOUGH
