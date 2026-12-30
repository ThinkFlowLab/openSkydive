"""Windows desktop regression cases, including simulated Win32 calls on other hosts."""
import io
import logging
import os
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from openskydive_bridge import foreground, live_voice, redact, screen_stream


def test_windows_logs_accept_unicode_and_still_scrub(monkeypatch):
    log = io.BytesIO()
    stream = io.TextIOWrapper(log, encoding="cp1252", errors="strict")
    monkeypatch.setattr(sys, "stderr", stream)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(logging, "basicConfig", Mock())
    redact.scrub_stderr(redact.Redactor(("private-value",)))
    print("任务 → private-value", file=sys.stderr, flush=True)
    assert log.getvalue().decode("utf-8").strip() == "任务 → [redacted]"


def test_window_enumeration_does_not_open_a_console(monkeypatch):
    run = Mock(return_value=SimpleNamespace(stdout=b"[]"))
    monkeypatch.setattr(screen_stream, "offered", lambda **kw: None)
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(subprocess, "run", run)
    assert screen_stream._list("--windows", "helper") == []
    assert run.call_args.kwargs["creationflags"] == 0x08000000


def test_instant_excludes_minimized_tool_and_cloaked_windows():
    api = SimpleNamespace(IsIconic=lambda w: w == 2, GetWindowLongW=lambda w, _: 0x80 if w == 3 else 0)
    assert [w for w in range(1, 5) if foreground.instant_window(api, w, lambda n: n == 4)] == [1]


def test_windows_ledger_locks_the_same_byte_after_an_append(monkeypatch, tmp_path):
    with (tmp_path / "ledger").open("a+", encoding="utf-8") as file:
        file.write("line\n")
        file.flush()
        lock = Mock(side_effect=lambda fd, mode, size: positions.append(os.lseek(fd, 0, os.SEEK_CUR)))
        positions = []
        monkeypatch.setitem(sys.modules, "fcntl", None)
        monkeypatch.setitem(sys.modules, "msvcrt", SimpleNamespace(locking=lock, LK_LOCK=1))
        live_voice._lock(file)
        assert positions == [0]


def test_ledger_lock_failure_never_erases_spend(tmp_path, monkeypatch):
    path = tmp_path / "ledger"
    ledger = live_voice.Ledger(path)
    ledger.add(1.0)
    before = path.read_bytes()
    monkeypatch.setattr(live_voice, "_lock", Mock(side_effect=OSError("busy")))
    assert ledger.hour() >= ledger.BROKEN_USD
    assert path.read_bytes() == before


@pytest.mark.skipif(sys.platform != "win32", reason="Windows helper")
def test_windows_helper_streams_synthetic_pixels_and_lists_shell_windows():
    assert screen_stream.offered() is None
    with screen_stream.ScreenStream(synthetic=(64, 32), fps=30) as stream:
        first = stream.wait_newer(0, timeout=5)
        frame = stream.wait_newer(first.seq, timeout=5)
        assert frame.seq > first.seq
        assert frame.bgr(63, 31) == (frame.seq & 255,) * 3
    assert isinstance(screen_stream.list_windows(), list)


def test_two_reservations_cannot_both_spend_the_last_dollar(tmp_path):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    barrier = threading.Barrier(2)
    path = tmp_path / "ledger"

    def spend():
        ledger = live_voice.Ledger(path)
        barrier.wait(timeout=5)
        return ledger.reserve(1, 1)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(spend) for _ in range(2)]
        assert sorted(f.result(timeout=15) for f in futures) == [False, True]
    assert live_voice.Ledger(path).hour() == 1


def test_model_across_windows_volumes_is_verified_before_use(monkeypatch, tmp_path):
    from pathlib import Path
    from openskydive_bridge import locate_weights as weights

    source = tmp_path / "weights"
    source.write_bytes(b"model")
    target = tmp_path / "staged"
    manifest = {"weights": weights.Pinned(5, weights.sha256(source))}
    different_drive = OSError("another volume")
    different_drive.winerror = 17
    monkeypatch.setattr(Path, "symlink_to", Mock(side_effect=PermissionError()))
    monkeypatch.setattr(os, "link", Mock(side_effect=different_drive))
    weights.stage({"weights": source}, target, manifest)
    assert (target / "weights").read_bytes() == b"model"
    (target / "weights").unlink()
    source.write_bytes(b"wrong")
    with pytest.raises(weights.WeightsError):
        weights.stage({"weights": source}, target, manifest)
    assert not list(target.iterdir())


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell")
@pytest.mark.parametrize(("stage", "message"), [
    ("venv", "Creating the bridge environment failed."),
    ("pip", "Installing bridge dependencies failed."),
])
def test_windows_setup_stops_at_failed_tool_and_restores_location(tmp_path, stage, message):
    import shutil
    from pathlib import Path

    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in ("setup-agent.ps1", "need-dotnet48.ps1", "computer-use.ref"):
        shutil.copy(Path(__file__).resolve().parents[2] / "scripts" / name, scripts)
    (tmp_path / "checkout" / ".git").mkdir(parents=True)
    (tmp_path / "bridge").mkdir()
    # No real checkout, downloads, toolchain or user environment.
    command = r"""
    function git { $global:LASTEXITCODE = 0; 'fixture' }
    function cargo { throw 'Unexpected cargo invocation' }
    function uv {
        if ($args[0] -eq $env:FAIL_STAGE) { $global:LASTEXITCODE = 9 }
        else { $global:LASTEXITCODE = 0 }
    }
    $start = $PWD.Path
    try { & .\scripts\setup-agent.ps1 -CuDir .\checkout }
    catch {
        Write-Output $_.Exception.Message
        if ($PWD.Path -ne $start) { exit 2 }
        exit 1
    }
    exit 0
    """
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", command],
        cwd=tmp_path, env={**os.environ, "FAIL_STAGE": stage}, capture_output=True, timeout=30,
    )
    assert result.returncode == 1 and message.encode() in result.stdout, result
    assert b"Done." not in result.stdout


_FILES = ("演示_会议记录.txt", "演示_截图.png", "演示_数据.csv")
_FOLDER = "演示归档_20261229"
_MOVE = f"On the Desktop, create a folder {_FOLDER} and move these three files into it: {', '.join(_FILES)}."
_MOVE_ZH = f"在桌面新建文件夹{_FOLDER}，并将{'、'.join(_FILES)}移动到该文件夹。"


@pytest.mark.parametrize("words,allow", [(_MOVE, True), (_MOVE_ZH, True), (_MOVE, False), (_MOVE, None)])
async def test_move_desktop_files_as_one_confirmed_task(tmp_path, monkeypatch, words, allow):
    from pathlib import Path
    from openskydive_bridge import selected_rename, session, windows_folders
    from openskydive_bridge.protocol import Command
    from tests.test_instant import _wait_for
    from tests.test_local_answers import Told

    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    for name in (*_FILES, "other.txt"):
        (desktop / name).write_text(name, encoding="utf-8")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(windows_folders, "known_folder", lambda *args: desktop)
    monkeypatch.setattr(session, "PLATFORM", "win32")
    if sys.platform != "win32":
        def move(item, target, original, allowed):
            return allowed() and item.rename(target) == target

        monkeypatch.setattr(selected_rename, "move", move)
    trial = Told()
    try:
        await trial.session.handle(Command("start", {"task": "t", "text": words, "mode": "act"}))
        event = await _wait_for(trial._events, "confirm", "done", "failed")
        assert event.type == "confirm" and not (desktop / _FOLDER).exists()
        assert all(name in event.fields["question"] for name in (*_FILES, _FOLDER))
        if allow is None:  # Confirmation cannot outlive a change of privacy mode.
            for on in (True, False):
                await trial.session.handle(Command("private_mode", {"on": on}))
        await trial.session.handle(Command("answer", {"id": event.fields["id"], "allow": allow is not False}))
        end = await _wait_for(trial._events, "done", "failed")
        assert end.type == ("done" if allow else "failed")
        assert not trial.planner.queries and not trial.desktop.calls
        assert (desktop / _FOLDER).exists() == bool(allow)
        assert (desktop / "other.txt").exists()
        for name in _FILES:
            assert (desktop / name).exists() != bool(allow)
            assert (desktop / (_FOLDER if allow else "") / name).read_text(encoding="utf-8") == name
    finally:
        await trial.session.close()


@pytest.mark.parametrize("words", [
    _MOVE.replace(_FILES[0], "archive.zip"),
    _MOVE.replace(_FILES[0], "../note.txt"), _MOVE.replace(_FILES[0], "CON.txt"),
    _MOVE.replace(_FILES[0], _FILES[1]), _MOVE.replace("three", "two"),
    _MOVE.replace(_FOLDER, "D:/Other"), _MOVE + " Then delete the folder.",
    _MOVE_ZH.replace(_FILES[0], "*.txt"), _MOVE_ZH.replace(_FILES[0], "foo:bar.txt"),
])
def test_no_batch_for_ambiguous_or_unsafe_names(words):
    from openskydive_bridge.desktop_move import parse

    assert parse(words) is None


@pytest.mark.parametrize("case", ["taken", "missing", "directory", "interrupted", "not_moved"])
def test_batch_cannot_overwrite_or_claim_partial_success(case, tmp_path, monkeypatch):
    from pathlib import Path
    from openskydive_bridge import desktop_move, selected_rename, windows_folders

    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(windows_folders, "known_folder", lambda *args: desktop)
    target = desktop / _FOLDER
    for name in _FILES:
        (desktop / name).touch()
    if case == "taken":
        target.mkdir()
        (target / _FILES[0]).write_bytes(b"existing")
    if case in ("missing", "directory"):
        (desktop / _FILES[-1]).unlink()
        if case == "directory":
            (desktop / _FILES[-1]).mkdir()

    def move(item, destination, original, allowed):
        if case == "not_moved":
            return True
        assert case == "interrupted" and item.name == _FILES[0]
        item.rename(destination)
        return True

    monkeypatch.setattr(selected_rename, "move", move)
    try:
        assert not desktop_move.move(list(_FILES), _FOLDER, lambda: (desktop / _FILES[0]).exists())
    except OSError:
        assert case in ("taken", "missing")
    if case == "taken":
        assert (target / _FILES[0]).read_bytes() == b"existing"
    if case in ("missing", "directory"):
        assert not target.exists()
    assert (desktop / _FILES[1]).exists()


@pytest.mark.parametrize("method,intent,status,effect,dispatch", [
    ('press_key("Ctrl+End")', "key", None, "none", "refused"),
    ('press_key("Ctrl+S")', "key", None, "partial", "unknown"),
    ('press_key("Ctrl+S")', "key", "dispatched", None, "dispatched"),
    ('type_text("private")', "insert", "dispatched", None, "dispatched"),
    ('type_text("private")', "insert", "verified", None, "verified"),
    ('type_text("private")', "insert", None, "possible", "unknown"),
])
async def test_windows_input_receipt(monkeypatch, method, intent, status, effect, dispatch):
    from openskydive_bridge.real_agent import RealAgent

    agent = RealAgent({})
    agent._mark = Mock()
    agent._authorize = SimpleNamespace(code_ran=Mock())
    progress = {"completion": "finished", "receipts": []}
    if status:
        progress["receipts"].append({"intent": intent, "status": status, "target": "private"})
    else:
        progress.update(isError=True, failure={"effect": effect, "code": "input_unavailable"})
    calls = []

    async def driver(name, inputs):
        calls.append(name)
        # A clean envelope must not hide a structured refusal. Displayed text cannot prove delivery.
        data = {"execution_progress": progress, "content": "Action [verified]: Window 0 / key."}
        return SimpleNamespace(success=bool(status) or effect == "none", data=data, error=None)

    monkeypatch.setattr(sys, "platform", "win32")
    result = await agent._limited_call(driver, "computer_use", {"code": f'computer.app("Word").{method}'})
    assert calls == ["computer_use"]
    agent._mark.assert_any_call("windows_input", intent=intent, dispatch=dispatch)
    assert "private" not in str(agent._mark.call_args_list)
    assert result.success == bool(status)
    assert agent._authorize.code_ran.call_args.args[1] == result.success
    if status != "verified":
        assert f"{intent} dispatch: {dispatch}" in result.data["content"]
        assert ("menu" if dispatch == "refused" else "verify") in result.data["content"]


def test_windows_input_never_attributes_another_actions_refusal():
    from openskydive_bridge.chords import windows_input

    progress = {"completion": "finished", "isError": True, "failure": {"effect": "none"}}
    assert windows_input('app.read()', progress) is None
    assert windows_input('app.press_key("Ctrl+S")\napp.read()', progress) is None
    assert windows_input('app.press_key(get_key())', progress) is None
    progress["receipts"] = [{"intent": "click", "status": "verified"}]
    assert windows_input('app.press_key("Ctrl+S")', progress)[1] == "unknown"
    assert windows_input('app.press_key("Ctrl+S")', {"completion": "unknown"})[1] == "unknown"
