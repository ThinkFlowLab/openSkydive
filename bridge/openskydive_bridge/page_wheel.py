import base64
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from .commands.shortcut import Wheel
from .pixels import compare, decode
from .pointer import RULERS, png_size

# A wheel turn in the middle may change a focused number field.
PLACES = ((0.985, 0.6), (0.5, 0.6))
_BELOW_THE_BARS = 0.25  # what changes above this part of the window can be the browser's own
_FAR_ENOUGH = 0.15  # of the window's height; the shortest turn moves the page by more


@dataclass(frozen=True)
class Seen:
    app_id: int
    window_ref: int
    picture: str  # a PNG in base64, the driver's rulers included
    place: int


def picture_in(content: Sequence[Mapping[str, object]]) -> str | None:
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
        f'    app.read(view="image", window={seen.window_ref})',
    ]


def after_focus(lines: list[str], window: int, declined: str) -> list[str]:
    return [
        lines[0],
        f"rows = app.read(view='tree', full=True, window={window}).text.split(chr(10))",
        f"prefix = 'Reported AX focus in window {window} at capture: element '",
        "reports = [line for line in rows if line.startswith('Reported AX focus in window ')]",
        "report = reports[0] if len(reports) == 1 else ''",
        "held = report[len(prefix):-1] if report.startswith(prefix) and report.endswith('.') else ''",
        "details = [line.strip() for line in rows if line.strip().startswith((held + ' ', 'Region: ' + held + ' '))]",
        "page = (held + ' HTML content', 'Region: ' + held + ' HTML content', held + ' slider', held + ' container')",
        "if 'Tree: full' in rows and held.isdecimal() and any(row.startswith(page) for row in details) and not any('AXIncrement' in row for row in details):",
        *['    ' + line for line in lines[1:]],
        "else:",
        f"    print({json.dumps(declined)})",
    ]


def page_moved(before: str, after: str, continuous: bool) -> bool | None:
    first, second = (decode(base64.b64decode(picture)) for picture in (before, after))
    width, height = (side - ruler for side, ruler in zip(first.size, RULERS))
    area = (0, round(height * _BELOW_THE_BARS), width, height)
    change = compare(first, second, area)
    if not change.comparable:
        return None
    # Windows may recolour the one-pixel focus border on the first wheel turn.
    # Check the page inside that frame before deciding against a second location.
    if change.bbox == area and width > 2 and height > area[1] + 1:
        area = (1, area[1], width - 1, height - 1)
        change = compare(first, second, area)
    if change.bbox is not None and change.bbox[3] - change.bbox[1] > height * _FAR_ENOUGH:
        return True
    # Short turns on a pale page may shift most pixels by only two shades.
    return continuous and compare(first, second, area, threshold=1).share >= 0.25
