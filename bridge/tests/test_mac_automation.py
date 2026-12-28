"""Simulate the Mac permission service without changing a desktop preference."""

import ctypes
import subprocess
from unittest.mock import Mock

import pytest

from openskydive_bridge import mac_automation as mac


@pytest.mark.parametrize("result, consent", [
    (0, "GRANTED"), (-1744, "PROMPT"), (-1743, "DENIED"), (-1, "UNAVAILABLE"),
])
def test_preflight_never_prompts_and_releases_the_target(monkeypatch, result: int, consent: str) -> None:
    service = Mock()
    service.AECreateDesc.return_value = 0
    service.AEDeterminePermissionToAutomateTarget.return_value = result
    monkeypatch.setattr(ctypes, "CDLL", lambda _: service)
    assert mac.permission(mac.SYSTEM_EVENTS, False).name == consent
    address = service.AECreateDesc.call_args.args
    assert address[:3] == (int.from_bytes(b"bund"), b"com.apple.systemevents", len(mac.SYSTEM_EVENTS))
    assert service.AEDeterminePermissionToAutomateTarget.call_args.args[1:] == (0x2a2a2a2a, 0x2a2a2a2a, False)
    service.AEDisposeDesc.assert_called_once()
    assert mac.permission(mac.SYSTEM_EVENTS, True).name == consent
    assert service.AEDeterminePermissionToAutomateTarget.call_args.args[3] is True


def test_a_failed_address_never_prompts(monkeypatch) -> None:
    service = Mock()
    service.AECreateDesc.return_value = -50
    monkeypatch.setattr(ctypes, "CDLL", lambda _: service)
    assert mac.permission(mac.SYSTEM_EVENTS, True) is mac.Consent.UNAVAILABLE
    service.AEDeterminePermissionToAutomateTarget.assert_not_called()
    service.AEDisposeDesc.assert_not_called()


@pytest.mark.parametrize("dark", [True, False])
def test_set_and_verify_after_a_final_permission_check(monkeypatch, dark: bool) -> None:
    expected = str(dark).lower()
    denied = Mock(return_value=mac.Consent.DENIED)
    monkeypatch.setattr(mac, "permission", denied)
    run = Mock(return_value=subprocess.CompletedProcess([], 0, stdout=expected + "\n"))
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(mac.AccessDenied):
        mac.change_theme(dark, lambda: True)
    denied.return_value = mac.Consent.GRANTED
    assert not mac.change_theme(dark, lambda: False)
    run.assert_not_called()
    assert mac.change_theme(dark, lambda: True)
    denied.assert_called_with(mac.SYSTEM_EVENTS, False)
    args = run.call_args.args[0]
    assert args[0] == "/usr/bin/osascript" and "System Events" in args[-1]
    assert f"set dark mode to {expected}" in args[-1] and "return dark mode" in args[-1]
    assert run.call_args.kwargs == {"timeout": 2, "check": True, "text": True, "capture_output": True}
    run.return_value.stdout = "unknown"
    assert not mac.change_theme(dark, lambda: True)


def test_system_events_may_start_in_background_before_checking_again(monkeypatch) -> None:
    service = Mock()
    service.AECreateDesc.return_value = 0
    service.AEDeterminePermissionToAutomateTarget.side_effect = [-600, -1744]
    monkeypatch.setattr(ctypes, "CDLL", lambda _: service)
    run = Mock()
    monkeypatch.setattr(subprocess, "run", run)
    assert mac.theme_permission(lambda: True) is mac.Consent.PROMPT
    assert run.call_args.args[0] == ["/usr/bin/open", "-g", "-j", "-b", "com.apple.systemevents"]
    assert run.call_args.kwargs == {"timeout": 2, "check": True, "capture_output": True}
    assert [call.args[-1] for call in service.AEDeterminePermissionToAutomateTarget.call_args_list] == [False, False]
    assert service.AEDisposeDesc.call_count == 2
