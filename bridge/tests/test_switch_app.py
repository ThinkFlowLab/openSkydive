import subprocess
from dataclasses import replace
from unittest.mock import Mock

import pytest

from openskydive_bridge import app_switch
from openskydive_bridge.app_switch import MacTarget, named_mac, switch_name
from openskydive_bridge.scope import OneApp
from tests.test_local_answers import Told
from tests.test_show_app import LISTING

NOTES = MacTarget("Notes", 4242, "/System/Applications/Notes.app", "com.apple.Notes")


@pytest.mark.parametrize("name", ["Notes", "NOTES", "备忘录"])
def test_match_displayed_or_bundle_name(name: str) -> None:
    assert named_mac(LISTING.replace('"Notes"', '"备忘录"'), name) == replace(NOTES, label="备忘录")


@pytest.mark.parametrize("name", ["loginwindow", "Note", "openSkydive", "dev.thinkflowlab.openskydive", ""])
def test_exclude_helpers_prefixes_and_our_app(name: str) -> None:
    assert named_mac(LISTING, name) is None


@pytest.mark.parametrize("other", [
    LISTING, LISTING.replace('"Notes"', '"备忘录"'), LISTING.replace('Notes.app', 'Other.app'),
    LISTING.replace('pid = 4242', 'pid = 222'), LISTING.replace('pid = 4242', 'pid = 0'),
])
def test_two_matching_records_never_pick_the_first(other: str) -> None:
    assert named_mac(LISTING + other, "Notes") is None


@pytest.mark.parametrize("absent", ['pid = 4242', 'bundleID="com.apple.Notes"', 'bundle path="/System/Applications/Notes.app"'])
def test_incomplete_candidate(absent: str) -> None:
    assert named_mac(LISTING.replace(absent, ""), "Notes") is None


@pytest.mark.parametrize("words", ["switch to Notes", "切换到 Notes", "Switch to Notes", "请切换到Notes"])
def test_full_request_matches(words: str) -> None:
    assert switch_name(words) == "Notes"


@pytest.mark.parametrize("words", ["switch to Notes and type X", "switch to Notes\nnow", "switch to the next tab",
    "switch to the invoices tab", "切换到下一标签页", "show Notes", "切换到 Notes 然后关闭", "switch to /tmp/Notes.app"])
def test_partial_or_competing_request(words: str) -> None:
    assert switch_name(words) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ["switch to Notes", "切换到Notes"])
async def test_switch_without_a_planner(words: str) -> None:
    app = Told()
    show = Mock(return_value=True)
    app.session.use_switch(lambda name: show if name == "Notes" else None)
    await app.says(words)
    assert app.kinds[-1] == "done" and not app.planner.queries and not app.desktop.calls
    show.assert_called_once()


@pytest.mark.asyncio
async def test_unknown_app_goes_to_the_planner() -> None:
    app = Told()
    app.session.use_switch(lambda name: None)
    await app.says("switch to Notes")
    assert len(app.planner.queries) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["guide", "dry"])
async def test_preview_never_changes_focus(mode: str) -> None:
    app = Told(mode=mode)
    app.session.use_switch(lambda name: Mock(side_effect=AssertionError("focus changed")))
    await app.says("switch to Notes")
    assert app.kinds[-1] == "done" and not app.planner.queries


@pytest.mark.parametrize("other", [None, replace(NOTES, pid=2345), replace(NOTES, path="/Applications/Notes.app")])
def test_recheck_identity_before_switch(monkeypatch, other: MacTarget | None) -> None:
    monkeypatch.setattr(app_switch, "lookup", Mock(side_effect=[NOTES, other]))
    launch = Mock(side_effect=AssertionError("target changed"))
    monkeypatch.setattr(app_switch.foreground.MacForeground, "front", Mock(return_value=100))
    monkeypatch.setattr(app_switch.subprocess, "run", launch)
    show = app_switch.resolve("Notes")
    assert show is not None and not show(lambda: True)
    launch.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("settings", [{"confirm_all": True}, {"scope": OneApp("Notes")}, {"instant": False}])
async def test_restricted_requests_do_not_read_apps(settings) -> None:
    app = Told(**settings)
    app.session.use_switch(Mock(side_effect=AssertionError("unnecessary app list")))
    await app.says("switch to Notes")
    assert app.planner.queries


@pytest.mark.asyncio
async def test_unconfirmed_switch_never_asks_the_planner_again() -> None:
    app = Told()
    app.session.use_switch(lambda name: lambda allowed: False)
    await app.says("switch to Notes")
    assert not app.planner.queries and app.kinds[-1] == "failed"


def test_action_observes_system_focus(monkeypatch) -> None:
    shell = Mock(return_value=Mock(stdout=LISTING))
    brought = Mock(return_value=True)
    monkeypatch.setattr(app_switch.mac_activation, "bring_forward", brought)
    monkeypatch.setattr(app_switch.subprocess, "run", shell)
    front = Mock(side_effect=[99, NOTES.pid])
    monkeypatch.setattr(app_switch.foreground.MacForeground, "front", front)
    show = app_switch.resolve("Notes")
    assert show is not None and show(lambda: True)
    assert [call.args[0] for call in shell.call_args_list] == [["/usr/bin/lsappinfo", "list"]] * 2
    assert brought.call_args.args[0] == NOTES.path
    assert front.call_count == 2
    for call in shell.call_args_list:
        assert call.kwargs["check"] and call.kwargs["capture_output"] and call.kwargs["timeout"] == 1
    assert shell.call_args_list[0].kwargs["text"]


def test_withdrawal_during_focus_read_blocks_launch(monkeypatch) -> None:
    monkeypatch.setattr(app_switch, "lookup", lambda name: NOTES)
    front = Mock(return_value=99)
    monkeypatch.setattr(app_switch.foreground.MacForeground, "front", front)
    monkeypatch.setattr(app_switch.subprocess, "run", Mock(side_effect=AssertionError("launch")))
    show = app_switch.resolve("Notes")
    assert show is not None and not show(lambda: not front.called)


def test_matching_front_needs_no_launch(monkeypatch) -> None:
    monkeypatch.setattr(app_switch, "lookup", lambda name: NOTES)
    monkeypatch.setattr(app_switch.foreground.MacForeground, "front", Mock(return_value=NOTES.pid))
    monkeypatch.setattr(app_switch.subprocess, "run", Mock(side_effect=AssertionError("launch")))
    show = app_switch.resolve("Notes")
    assert show is not None and show(lambda: True)


@pytest.mark.parametrize("path", ["Notes.app", "/Applications/Notes", "/Applications/Sample.txt"])
def test_launch_requires_an_absolute_bundle_path(path: str) -> None:
    assert named_mac(LISTING.replace(NOTES.path, path), "Notes") is None


def test_unsupported_desktops_have_no_mac_resolver() -> None:
    assert app_switch.for_platform("other") is None
    assert app_switch.for_platform("darwin") is app_switch.resolve


@pytest.mark.asyncio
async def test_an_unrelated_sentence_still_reaches_the_planner() -> None:
    app = Told()
    app.session.use_switch(Mock(side_effect=AssertionError("unnecessary app list")))
    await app.says("tell me about Notes")
    assert app.planner.queries


@pytest.mark.parametrize("fault", [OSError, subprocess.TimeoutExpired, subprocess.CalledProcessError])
def test_unavailable_launch_services_returns_no_target(monkeypatch, fault) -> None:
    error = fault("read", 1) if fault is subprocess.TimeoutExpired else fault(1, "read")
    monkeypatch.setattr(app_switch.subprocess, "run", Mock(side_effect=error))
    assert app_switch.resolve("Notes") is None


def test_a_failed_activation_is_reported(monkeypatch) -> None:
    monkeypatch.setattr(app_switch, "lookup", lambda name: NOTES)
    monkeypatch.setattr(app_switch.foreground.MacForeground, "front", Mock(return_value=99))
    monkeypatch.setattr(app_switch.subprocess, "run", Mock(side_effect=subprocess.CalledProcessError(1, "open")))
    with pytest.raises(OSError):
        app_switch.activate("Notes", NOTES, lambda: True)


@pytest.mark.parametrize("words", ["switch to Notes Please", "切换到备忘录一下", "switch to Notes.", "switch to ＡBC"])
def test_never_turn_a_literal_name_into_a_different_app(words: str) -> None:
    assert switch_name(words) is None


def test_quit_during_foreground_read_must_not_reopen_the_app(monkeypatch) -> None:
    front = Mock(return_value=99)
    monkeypatch.setattr(app_switch.foreground.MacForeground, "front", front)
    monkeypatch.setattr(app_switch, "lookup", lambda name: None if front.called else NOTES)
    monkeypatch.setattr(app_switch.subprocess, "run", Mock(side_effect=AssertionError("app quit")))
    show = app_switch.resolve("Notes")
    assert show is not None and not show(lambda: True)


@pytest.mark.parametrize("final_pid", [NOTES.pid, 882, None])
def test_already_active_needs_current_focus_and_permission(monkeypatch, final_pid: int | None) -> None:
    monkeypatch.setattr(app_switch, "lookup", lambda name: NOTES)
    front = Mock(side_effect=[NOTES.pid, final_pid])
    monkeypatch.setattr(app_switch.foreground.MacForeground, "front", front)
    monkeypatch.setattr(app_switch.subprocess, "run", Mock(side_effect=AssertionError("unexpected launch")))
    assert not app_switch.activate("Notes", NOTES, lambda: final_pid != NOTES.pid or front.call_count < 2)


def test_permission_lost_while_confirming_activation_does_not_report_success(monkeypatch) -> None:
    monkeypatch.setattr(app_switch, "lookup", lambda name: NOTES)
    front = Mock(side_effect=[882, NOTES.pid])
    monkeypatch.setattr(app_switch.foreground.MacForeground, "front", front)
    monkeypatch.setattr(app_switch.subprocess, "run", Mock())
    assert not app_switch.activate("Notes", NOTES, lambda: front.call_count < 2)
