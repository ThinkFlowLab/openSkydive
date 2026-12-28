from unittest.mock import Mock

import pytest

from tests import live_switch, live_windows_switch


@pytest.mark.asyncio
@pytest.mark.parametrize("event,runner,platform", [
    ("pull_request", "github-hosted", "darwin"),
    ("workflow_dispatch", "self-hosted", "darwin"),
    ("workflow_dispatch", "github-hosted", "linux"),
])
async def test_trial_rejects_non_matching_desktops(monkeypatch, event: str, runner: str, platform: str) -> None:
    monkeypatch.setattr(live_switch, "PLATFORM", platform)
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    monkeypatch.setenv("RUNNER_ENVIRONMENT", runner)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(live_switch.subprocess, "run", Mock(side_effect=AssertionError("unexpected launch")))
    with pytest.raises(RuntimeError, match="hosted"):
        await live_switch.test_switch_between_apps()


@pytest.mark.parametrize("finder,editor,front,ready", [
    (True, True, 2, True), (False, True, 2, False), (True, False, 2, False),
    (True, True, 1, False), (True, True, 3, False),
])
def test_both_apps_must_be_running_with_the_editor_in_front(monkeypatch, finder, editor, front, ready) -> None:
    apps = {"Finder": Mock(pid=1) if finder else None, "TextEdit": Mock(pid=2) if editor else None}
    monkeypatch.setattr(live_switch, "lookup", apps.get)
    assert live_switch.prepared(front) is ready


def test_editor_waits_for_finder_activation(tmp_path, monkeypatch) -> None:
    launch = Mock()
    monkeypatch.setattr(live_switch.subprocess, "run", launch)
    finder = Mock(pid=17)
    monkeypatch.setattr(live_switch, "lookup", lambda name: finder if name == "Finder" else None)
    monkeypatch.setattr(live_switch, "settled", lambda ready: ready())
    with pytest.raises(AssertionError, match="Finder"):
        live_switch.prepare_apps(tmp_path, Mock(front=Mock(return_value=4)))
    launch.assert_called_once_with(["/usr/bin/open", "-a", "Finder", str(tmp_path)], check=True, timeout=5)


@pytest.mark.asyncio
@pytest.mark.parametrize("found", [True, False])
async def test_switch_trial_requires_a_terminal_result_from_the_worker(found: bool) -> None:
    trial = live_switch.Told()
    trial.session.use_switch(lambda name: lambda allowed: found and allowed())
    if found:
        await live_switch.request_switch(trial, "switch to Finder")
        assert trial._events[-1].type == "done"
    else:
        with pytest.raises(AssertionError, match="failed"):
            await live_switch.request_switch(trial, "switch to Finder")


@pytest.mark.asyncio
@pytest.mark.parametrize("pid", [None, 42, 1])
async def test_trial_requires_textedit_before_switching_to_finder(monkeypatch, pid: int | None) -> None:
    monkeypatch.setattr(live_switch, "PLATFORM", "darwin")
    monkeypatch.setattr(live_switch, "hosted", lambda env: True)
    monkeypatch.setattr(live_switch, "prepare_apps", Mock())
    monkeypatch.setattr(live_switch, "MacForeground", lambda: Mock(front=Mock(return_value=pid)))
    monkeypatch.setattr(live_switch, "lookup", {"Finder": Mock(pid=1), "TextEdit": Mock(pid=2)}.get)
    run = Mock(side_effect=RuntimeError("unexpected command"))
    monkeypatch.setattr(live_switch, "request_switch", run)
    with pytest.raises(AssertionError, match="TextEdit"):
        await live_switch.test_switch_between_apps()
    run.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("event,runner,platform", [
    ("pull_request", "github-hosted", "win32"),
    ("workflow_dispatch", "self-hosted", "win32"),
    ("workflow_dispatch", "github-hosted", "darwin"),
])
async def test_windows_switch_requires_a_disposable_runner(monkeypatch: pytest.MonkeyPatch, event: str, runner: str, platform: str) -> None:
    monkeypatch.setattr(live_windows_switch, "PLATFORM", platform)
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    monkeypatch.setenv("RUNNER_ENVIRONMENT", runner)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    with pytest.raises(RuntimeError, match="hosted"):
        await live_windows_switch.test_windows_switch()


@pytest.mark.parametrize("opened,brought", [("in front", False), ("behind", True), ("missing", False)])
def test_an_app_opened_behind_is_brought_forward(monkeypatch: pytest.MonkeyPatch, opened: str, brought: bool) -> None:
    view = Mock()
    view.named_window.return_value = None if opened == "missing" else (7, 3)
    view.bring.side_effect = lambda window, wanted: window == 3 and wanted()
    monkeypatch.setattr(live_windows_switch, "settled", lambda look: look())
    monkeypatch.setattr(live_windows_switch, "active_app", lambda view, name: opened == "in front")
    assert live_windows_switch.shown(view, "Notepad") == (opened != "missing")
    assert view.bring.called == brought
