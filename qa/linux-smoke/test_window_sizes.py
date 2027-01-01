"""Check the window size trial with simulated windows before using the X server."""

import sys
import time
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

import window_sizes
from openskydive_bridge.timer_file import load

MASCOT, ALARM = "openSkydive mascot", "openSkydive alarm"
RUNNING = Mock(**{"poll.return_value": None})


def desktop(windows: dict[str, tuple[bool, int, int]]) -> Mock:
    titles = dict(enumerate(windows, start=11))
    x = Mock(root=10)
    x.subtree.return_value = [10, *titles]
    x.name.side_effect = titles.get
    x.attrs.side_effect = lambda window: (*windows[titles[window]], 0, 0)
    return x


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(window_sizes, "STARTS_S", 0.01)
    monkeypatch.setattr(window_sizes, "SETTLES_S", 0.01)
    monkeypatch.setattr(window_sizes, "STAYS_S", 0.01)


@pytest.mark.parametrize("scale,mascot,alarm", [(1.0, (136, 136), (340, 156)), (1.3, (177, 177), (442, 203))])
def test_windows_as_large_as_their_zoomed_pages_pass(
        scale: float, mascot: tuple[int, int], alarm: tuple[int, int]) -> None:
    x = desktop({MASCOT: (True, *mascot), ALARM: (True, *alarm)})
    assert [ok for ok, _ in window_sizes.check(x, RUNNING, scale)] == [True, True, True]


@pytest.mark.parametrize("windows,passed", [
    ({MASCOT: (True, 136, 136), ALARM: (True, 340, 156)}, [False, False]),  # the page is zoomed, its window is not
    ({MASCOT: (True, 177, 136), ALARM: (True, 442, 156)}, [False, False]),
    ({MASCOT: (False, 177, 177), ALARM: (True, 442, 203)}, [False, True]),  # as with no compositor
    ({MASCOT: (True, 177, 177)}, [True, False]),
])
def test_a_window_of_another_size_or_off_the_screen_fails(
        windows: dict[str, tuple[bool, int, int]], passed: list[bool]) -> None:
    assert [ok for ok, _ in window_sizes.check(desktop(windows), RUNNING, 1.3)] == [*passed, True]


def test_a_window_that_gets_its_size_late_is_waited_for(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(window_sizes, "SETTLES_S", 5)
    sizes = iter([(136, 136)] * 3)
    with patch.object(window_sizes, "WINDOWS", window_sizes.WINDOWS[:1]), \
            patch.object(window_sizes, "size_of", side_effect=lambda x, title: next(sizes, (177, 177))):
        assert [ok for ok, _ in window_sizes.check(Mock(), RUNNING, 1.3)] == [True, True]


@pytest.mark.parametrize("code", [0, 101])
@pytest.mark.parametrize("windows", [{}, {MASCOT: (True, 136, 136), ALARM: (True, 340, 156)}])
def test_an_app_that_ended_is_reported_at_once(
        windows: dict[str, tuple[bool, int, int]], code: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(window_sizes, "STARTS_S", 60)
    monkeypatch.setattr(window_sizes, "SETTLES_S", 60)
    began = time.monotonic()
    results = window_sizes.check(desktop(windows), Mock(**{"poll.return_value": code}), 1.3)
    assert time.monotonic() - began < 5
    assert results[-1] == (False, f"[text scale 1.3] the app is still running (it ended with {code})")


def test_an_app_that_ends_after_both_windows_fit_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(window_sizes, "STAYS_S", 5)
    x = desktop({MASCOT: (True, 136, 136), ALARM: (True, 340, 156)})
    codes = iter([None] * 5)  # four looks while the windows are found, and one after
    app = Mock(**{"poll.side_effect": lambda: next(codes, 101)})
    assert [ok for ok, _ in window_sizes.check(x, app, 1.0)] == [True, True, False]


@pytest.mark.parametrize("output,code", [("all well", 0), ("thread 'main' panicked at src/app.rs", 1)])
def test_a_panic_in_the_output_of_an_app_that_goes_on_fails(
        tmp_path: Path, output: str, code: int, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(sys, "argv", ["window_sizes", "--app", "demo", "--out", str(tmp_path)])

    def last_words() -> None:
        for folder in tmp_path.iterdir():
            (folder / "start-0.log").write_text(output if folder.name == "1.3" else "")

    with patch.object(window_sizes, "require_test_display"), patch.object(window_sizes.ring, "X"), \
            patch.object(window_sizes, "Desk") as desk, \
            patch.object(window_sizes, "check", return_value=[(True, "fits")]):
        desk.return_value.kill.side_effect = last_words
        assert window_sizes.main() == code
    assert f"app output: {tmp_path}" in capsys.readouterr().out


@pytest.mark.parametrize("args", [["--app", "demo"], ["--out", "logs"]])
def test_the_trial_requires_an_app_and_a_log_folder(args: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["window_sizes", *args])
    with patch.object(window_sizes, "require_test_display"), pytest.raises(SystemExit) as missing:
        window_sizes.main()
    assert missing.value.code == 2


def test_the_trial_starts_the_app_once_per_text_size_with_a_missed_reminder(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["window_sizes", "--app", "demo", "--out", str(tmp_path / "app" / "logs")])
    with patch.object(window_sizes, "require_test_display"), patch.object(window_sizes.ring, "X"), \
            patch.object(window_sizes, "Desk") as desk, patch.object(window_sizes, "check") as check:
        check.return_value = [(True, "fits")]
        assert window_sizes.main() == 0
        assert [call.args[0] for call in desk.call_args_list] == [
            ["env", "GDK_DPI_SCALE=1.3", "demo"], ["env", "GDK_DPI_SCALE=1.0", "demo"]]
        for call in desk.return_value.start.call_args_list:
            row, = load(call.args[0] / "timers.json").timers
            assert row.due is not None and row.due < window_sizes.time.time() - 60
        assert desk.return_value.kill.call_count == 2
        check.return_value = [(True, "fits"), (False, "cut off")]
        assert window_sizes.main() == 1
