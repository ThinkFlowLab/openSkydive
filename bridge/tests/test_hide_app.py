import subprocess
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from openskydive_bridge import app_hide, app_switch, screen_stream
from openskydive_bridge.scope import OneApp
from tests.test_local_answers import Told
from tests.test_switch_app import NOTES


@pytest.fixture(autouse=True)
def packaged(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    helper = tmp_path / "OpenSkydiveScreenStream"
    helper.touch()
    monkeypatch.setattr(screen_stream, "bundled_helper", lambda: helper)
    monkeypatch.setenv(screen_stream.ENV, "/tmp/test-override")
    return helper


def test_missing_helper_hands_off(packaged: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    packaged.unlink()
    monkeypatch.setattr(app_switch, "lookup", Mock(return_value=NOTES))
    assert app_hide.resolve("Notes") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ["hide Notes", "隐藏Notes", "请隐藏 Notes", "Hide Notes"])
async def test_hide_checks_identity_and_result(monkeypatch: pytest.MonkeyPatch, words: str, packaged: Path) -> None:
    lookup = Mock(return_value=NOTES)
    send = Mock(return_value=subprocess.CompletedProcess([], 0, stdout="true\n"))
    monkeypatch.setattr(app_switch, "lookup", lookup)
    monkeypatch.setattr(subprocess, "run", send)
    app = Told()
    app.session.use_hide(app_hide.for_platform("darwin"))
    await app.says(words)
    assert app.kinds[-1] == "done" and not app.planner.queries and not app.desktop.calls
    assert lookup.call_count >= 2
    assert lookup.call_args.args == ("Notes",)
    assert send.call_count == 1
    assert send.call_args.kwargs == {"capture_output": True, "check": True, "text": True, "timeout": 2}
    assert send.call_args.args[0] == [str(packaged), "--hide-app", "4242", NOTES.bundle, NOTES.path]


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ["don't hide Notes", "hide Notes and quit", "隐藏Notes然后退出", "隐藏所有应用", "hide /tmp/Notes.app", "hide Notes please"])
async def test_incomplete_or_ambiguous_request_skips_lookup(words: str) -> None:
    app = Told()
    lookup = Mock(side_effect=AssertionError("unexpected lookup"))
    app.session.use_hide(lookup)
    await app.says(words)
    assert len(app.planner.queries) == 1 and not lookup.called


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["dry", "guide"])
async def test_preview_does_not_read_running_apps(mode: str) -> None:
    app = Told(mode=mode)
    lookup = Mock(side_effect=AssertionError("lookup during preview"))
    app.session.use_hide(lookup)
    await app.says("hide Notes")
    assert app.kinds[-1] == "done" and not lookup.called and not app.planner.queries


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["missing", "restricted", "confirm", "other"])
async def test_no_local_hide(monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    lookup = Mock(return_value=None)
    monkeypatch.setattr(app_switch, "lookup", lookup)
    app = Told(confirm_all=case == "confirm")
    if case == "restricted":
        app = Told(scope=OneApp("Notes"))
    app.session.use_hide(app_hide.for_platform("linux" if case == "other" else "darwin"))
    await app.says("hide Notes")
    assert len(app.planner.queries) == 1 and lookup.called == (case == "missing")


@pytest.mark.parametrize("case", ["pid", "bundle", "path", "stop", "withdrawn", "denied", "timeout"])
def test_changed_target_and_cancelled_command(monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    changed = {"pid": replace(NOTES, pid=999), "bundle": replace(NOTES, bundle="unknown"),
               "path": replace(NOTES, path="/tmp/Notes.app")}.get(case, NOTES)
    lookup = Mock(side_effect=[NOTES, changed])
    monkeypatch.setattr(app_switch, "lookup", lookup)
    send = Mock(return_value=subprocess.CompletedProcess([], 0, stdout="false\n"))
    if case == "timeout":
        send.side_effect = subprocess.TimeoutExpired("probe", 1)
    monkeypatch.setattr(subprocess, "run", send)
    resolve = app_hide.for_platform("darwin")
    assert resolve
    hide = resolve("Notes")
    assert hide
    assert not hide(lambda: case != "stop" and (case != "withdrawn" or lookup.call_count < 2))
    assert send.call_count == int(case in ("denied", "timeout"))
