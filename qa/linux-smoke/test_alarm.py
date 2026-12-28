"""Check the alarm trial with a simulated window before using the X server."""

from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from PIL import Image

import alarm
from openskydive_bridge.timer_file import load


def desktop() -> Mock:
    x = Mock(root=10)
    x.subtree.return_value = {11}
    x.name.return_value = "openSkydive alarm"
    x.attrs.return_value = (True, 340, 156, 100, 200)
    x.pointer.return_value = (11, 0, 0)
    return x


def test_wait_for_the_button_strip() -> None:
    x = desktop()
    assert alarm.alarm_window(x) == 11
    with patch.object(alarm.ImageGrab, "grab") as grab:
        grab.return_value = Image.new("L", (340, 1))
        assert alarm.buttons(x) is None
        grab.return_value.paste(201, (120, 0, 140, 1))
        assert alarm.buttons(x) == (11, 228, 327)
        grab.assert_called_with((100, 327, 440, 328), xdisplay="")
        x.attrs.return_value = (False, 340, 156, 100, 200)
        assert alarm.buttons(x) is None


@pytest.mark.parametrize("snooze,left", [(True, 395), (False, 228)])
def test_click_only_inside_the_visible_alarm(snooze: bool, left: int) -> None:
    x = desktop()
    with patch.object(alarm, "wait_for", side_effect=[(11, 228, 327), True]), patch.object(alarm.subprocess, "run") as run:
        alarm.press(x, snooze)
        x.move.assert_called_once_with(left, 327)
        run.assert_called_once_with(["xdotool", "click", "1"], check=True, timeout=5)
    x.subtree.return_value = {12}
    with patch.object(alarm, "wait_for", return_value=(11, 228, 327)), patch.object(alarm.subprocess, "run") as run:
        with pytest.raises(AssertionError, match="covered"):
            alarm.press(x, snooze)
        run.assert_not_called()


def test_trial_checks_the_snoozed_deadline_and_deletion(tmp_path: Path) -> None:
    path = tmp_path / "timers.json"

    def press(x: Mock, snooze: bool) -> None:
        schedule = load(path)
        row, = schedule.timers
        assert row.due == 880
        if snooze:
            schedule.timers[0] = row.model_copy(update={"due": 1540})
            path.write_text(schedule.model_dump_json(exclude_none=True))
        else:
            path.unlink()

    with patch.object(alarm, "press", side_effect=press), patch.object(alarm.time, "time", return_value=1000):
        alarm.check(Mock(), tmp_path)
