import os
import sys
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from openskydive_bridge import driver_patches, foreground, windows_activation


@pytest.mark.parametrize("old,now,answer,result", [
    (90, 90, True, "accepted"), (90, 90, False, "denied"), (0, 0, True, "accepted"),
    (90, 0, True, "foreground changed"), (0, 99, True, "foreground changed"), (90, 10, True, "foreground changed"),
])
def test_one_activation_only_if_the_same_window_is_in_front(old: int, now: int, answer: bool, result: str) -> None:
    foreground_window = Mock(return_value=now or None)
    request = Mock(return_value=answer)
    assert windows_activation.ask(55, old, foreground_window, request) == result
    assert request.call_args_list == ([call(55)] if old == now else [])


def test_the_child_runs_without_site_packages_or_a_launcher(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(driver_patches, "offers_bring_forward", lambda: True)
    command = foreground._helper_command(55, 90)
    assert command == [os.path.join(sys.base_prefix, "python.exe"), "-I", "-S", str(Path(windows_activation.__file__)), "55", "90"]


def test_native_calls_use_window_handles(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    user = Mock()
    user.GetForegroundWindow.return_value = 22
    user.SetForegroundWindow.return_value = 1
    windows_activation.run(user, ["55", "22"])
    user.SetForegroundWindow.assert_called_once_with(55)
    assert capsys.readouterr().out == "accepted\n"
