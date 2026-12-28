"""Check the alarm trial with a simulated window before using the X server."""

import sys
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
        grab.return_value = Image.new("L", (340, 1), color=200)
        assert alarm.buttons(x) is None
        grab.return_value.paste(201, (120, 0, 140, 1))
        assert alarm.buttons(x) == (11, 228, 327)
        grab.assert_called_with((100, 327, 440, 328), xdisplay="")
        x.attrs.return_value = (True, 340, 149, 100, 200)
        assert alarm.buttons(x) is None
        x.attrs.return_value = (True, 340, 150, 100, 200)
        assert alarm.buttons(x) == (11, 228, 321)
        x.attrs.return_value = (False, 340, 156, 100, 200)
        assert alarm.buttons(x) is None


@pytest.mark.parametrize("snooze,left", [(True, 395), (False, 228)])
def test_click_only_inside_the_visible_alarm(snooze: bool, left: int) -> None:
    x = desktop()
    with patch.object(alarm, "buttons", return_value=(11, 228, 327)), patch.object(alarm.subprocess, "run") as run:
        x.name.return_value = "other window"
        with patch.object(alarm, "STARTS_S", 0.1):
            alarm.press(x, snooze)
        x.subtree.assert_any_call(11)
        x.move.assert_called_once_with(left, 327)
        run.assert_called_once_with(["xdotool", "click", "1"], check=True, timeout=5)
    x.subtree.return_value = {12}
    with patch.object(alarm, "wait_for", return_value=(11, 228, 327)), patch.object(alarm.subprocess, "run") as run:
        with pytest.raises(AssertionError, match="covered"):
            alarm.press(x, snooze)
        run.assert_not_called()


@pytest.mark.parametrize("due", [1540, 1541])
def test_trial_checks_the_snoozed_deadline_and_deletion(tmp_path: Path, due: int) -> None:
    path = tmp_path / "timers.json"

    def press(x: Mock, snooze: bool) -> None:
        schedule = load(path)
        row, = schedule.timers
        assert row.due == 880
        if snooze:
            schedule.timers[0] = row.model_copy(update={"due": due})
            path.write_text(schedule.model_dump_json(exclude_none=True))
        else:
            path.unlink()

    with patch.object(alarm, "press", side_effect=press), patch.object(alarm.time, "time", return_value=1000):
        alarm.check(Mock(), tmp_path)


@pytest.mark.parametrize("due,text", [(1539, "test reminder"), (1542, "test reminder"), (1540, "wrong note")])
def test_trial_rejects_a_wrong_snooze(tmp_path: Path, due: int, text: str) -> None:
    path = tmp_path / "timers.json"

    def change(x: Mock, snooze: bool) -> None:
        schedule = load(path)
        schedule.timers[0] = schedule.timers[0].model_copy(update={"due": due, "text": text})
        path.write_text(schedule.model_dump_json(exclude_none=True))

    with patch.object(alarm, "press", side_effect=change) as press, patch.object(alarm.time, "time", return_value=1000):
        with pytest.raises(AssertionError):
            alarm.check(Mock(), tmp_path)
        assert press.call_count == 1
        assert load(path).timers[0].due == due


def test_trial_requires_an_app_and_log_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    logs = tmp_path / "app" / "logs"
    with patch.object(alarm, "require_test_display"), patch.object(alarm.ring, "X"), patch.object(alarm, "check"):
        for args in [["--app", "demo"], ["--out", str(logs)]]:
            monkeypatch.setattr(sys, "argv", ["alarm", *args])
            with pytest.raises(SystemExit) as missing:
                alarm.main()
            assert missing.value.code == 2
        monkeypatch.setattr(sys, "argv", ["alarm", "--app", "demo", "--out", str(logs)])
        alarm.main()
        assert logs.is_dir()
        alarm.main()
