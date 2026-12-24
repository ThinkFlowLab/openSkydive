"""Trees the driver at 8f79c0b wrote on a real desktop (tests/fixtures/driver-8f79c0b), for the stand-ins."""

import re
from pathlib import Path

from openskydive_bridge.tree_lines import elements_on

FOLDER = Path(__file__).parent / "fixtures" / "driver-8f79c0b"
LRM = "‎"  # the driver writes it before a value read right to left or left to right


def text(name: str) -> str:
    return (FOLDER / name).read_text(encoding="utf-8")


CALCULATOR = text("calculator.txt")
CHROME_FORM = text("chrome_form.txt")
_DISPLAY = f"4 text {LRM}0\n"
assert CALCULATOR.count(_DISPLAY) == 1

# Calculator's keys in calculator.txt: number, the words after it.
CALC_KEYS = {"AC": (6, "button 全部清除"), "7": (9, "button 7"), "8": (10, "button 8"), "9": (11, "button 9"),
             "x": (12, "button 乘"), "1": (17, "button 1"), "2": (18, "button 2"), "+": (20, "button 加"),
             "0": (22, "button 0"), "=": (24, "button 等于")}


CALCULATOR_TYPING = text("calculator_typing.txt")


def shown(display: str) -> str:
    """The display's words as the driver writes them: a U+200E before each number and each operator.

    While a sum is typed the display shows all of it (calculator_typing.txt: ``4 text ‎1‎×‎7`` after
    1, x, 7), not the last number typed; after = it shows the result alone.
    """
    return "".join(LRM + part for part in re.findall(r"[0-9.]+|[^0-9.]", display))


def calculator(display: str = "0") -> str:
    """calculator.txt with the display showing ``display`` (a sum as ``12×7`` while it is typed)."""
    return CALCULATOR.replace(_DISPLAY, f"4 text {shown(display)}\n")


def split(tree: str) -> tuple[str, str]:
    """The header (up to and with "Tree: full") and the rest."""
    head, marker, body = tree.partition("Tree: full\n")
    return head + marker, body


_REFERENCES = re.compile(r"(?<=element )\d+|(?<= \[)\d+(?= [^\]]*\]$)|(?<=^Selection \[)\d+|(?<=Labels for: )\d+"
                         r"|(?<=^Menus unexpanded: )\d+|(?<=^Menus unexpanded: \d\d–)\d+")


def new_session(tree: str, by: int) -> str:
    """A tree as another driver session writes it for the same window: every element number (first on a line, after a
    bar, or a reference to one) ``by`` higher, and another id for the app."""
    lines = []
    for line in tree.splitlines():
        starts = {element.at for element in elements_on(line)} | {m.start() for m in _REFERENCES.finditer(line)}
        lines.append(re.sub(r"\d+", lambda m: str(int(m[0]) + by) if m.start() in starts else m[0], line))
    return re.sub(r"instance:[0-9-]+:\d+", "instance:11111111-1111-1111-1111-111111111111:3", "\n".join(lines) + "\n")
