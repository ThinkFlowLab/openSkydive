"""What the driver printed for a real Chrome on hosted desktops, read as the numbers read it."""

from pathlib import Path

import pytest

from openskydive_bridge.aimed_agent import _linux_read
from openskydive_bridge.numbered import arranged, number_them

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize("system", ("windows", "linux"))
def test_each_control_that_shows_has_a_number_at_its_place(system):
    printed = arranged((FIXTURES / f"controls_with_places_{system}.txt").read_text(encoding="utf-8"))
    tree = printed if system == "windows" else _linux_read(printed, "Two - Google Chrome")[0]
    found, left = number_them(tree)
    twins = [one.box for one in found.values() if one.control.name == "Twin"]
    named = {one.control.name for one in found.values()}
    assert len(twins) == 2 and twins[0].x < twins[1].x and twins[0].y == twins[1].y and left == 0
    assert {"Delete draft", "Count up", "More news", ""} <= named and not {"Back", "Locked"} & named
