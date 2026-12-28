"""Check the evidence for a new file manager destination on a hosted desktop."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from tests import live_folders


@pytest.mark.asyncio
@pytest.mark.parametrize("runner,actions", [("self-hosted", "true"), ("github-hosted", ""), ("", "true")])
async def test_personal_desktops_cannot_start_the_fixture(monkeypatch, runner: str, actions: str) -> None:
    monkeypatch.setenv("RUNNER_ENVIRONMENT", runner)
    monkeypatch.setenv("GITHUB_ACTIONS", actions)
    monkeypatch.setattr(live_folders, "folder_opener", lambda platform: pytest.fail("personal desktop"))
    with pytest.raises(RuntimeError, match="hosted"):
        await live_folders.test_hosted_folders()


@pytest.mark.parametrize("platform,reply,expected", [
    ("darwin", "/Users/test/Downloads/\n", True),
    ("darwin", "/Users/other/Downloads/", False),
    ("darwin", "/Users/test/Downloads/other", False),
    ("linux", "Downloads\n", True),
    ("linux", "Downloads - Thunar\n", True),
    ("linux", "Other - Thunar\n", False),
    ("linux", "My Downloads", False),
    ("linux", "Downloads 2", False),
])
def test_the_active_folder_matches_the_expected_destination(monkeypatch, platform: str, reply: str, expected: bool) -> None:
    run = Mock(return_value=reply)
    monkeypatch.setattr(live_folders.subprocess, "check_output", run)
    assert live_folders.showing(platform, Path("/Users/test/Downloads")) is expected
    assert run.call_args.args[0][0] == ("osascript" if platform == "darwin" else "xdotool")


@pytest.mark.parametrize("platform", ["darwin", "linux", "win32"])
def test_selection_proof_needs_exactly_the_expected_file(monkeypatch, platform: str, tmp_path: Path) -> None:
    expected = tmp_path / "a b.txt"
    reply = (expected.as_uri() if platform == "linux" else str(expected)) + "\r\n"
    run = Mock(return_value=reply)
    monkeypatch.setattr(live_folders.subprocess, "check_output", run)
    assert live_folders.selected(platform, expected)
    assert not live_folders.selected(platform, tmp_path / "other" / "a b.txt")
    run.return_value = reply + reply
    assert not live_folders.selected(platform, expected)


@pytest.mark.parametrize("event,os_name", [("pull_request", "github-hosted"), ("workflow_dispatch", "self-hosted")])
@pytest.mark.asyncio
async def test_file_selection_requires_manual_hosted_runner(monkeypatch, event: str, os_name: str) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("RUNNER_ENVIRONMENT", os_name)
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    monkeypatch.setattr(live_folders, "Path", Mock(side_effect=AssertionError("unexpected file access")))
    with pytest.raises(RuntimeError, match="hosted"):
        await live_folders.test_latest_download()


def test_explorer_reads_the_selection_without_sending_keys(monkeypatch, tmp_path: Path) -> None:
    expected = tmp_path / "test, name.txt"
    run = Mock(return_value=str(expected) + "\n")
    monkeypatch.setattr(live_folders.subprocess, "check_output", run)
    monkeypatch.setattr(live_folders.subprocess, "run", Mock(side_effect=AssertionError("unexpected input")))
    assert live_folders.selected("win32", expected)
    assert run.call_args.args[0][0] == "pwsh.exe"
    assert run.call_args.kwargs["encoding"] == "utf-8"


@pytest.mark.asyncio
@pytest.mark.parametrize("accepted", [False, True])
async def test_trial_requires_a_completed_local_request(accepted: bool) -> None:
    trial = live_folders.Told()
    trial.session.use_downloads(lambda name, allowed: accepted and allowed())
    if accepted:
        await live_folders.request_selection(trial, "show my latest download")
    else:
        with pytest.raises(AssertionError, match="failed"):
            await live_folders.request_selection(trial, "显示我最近下载的文件")


def test_trial_files_are_closed_before_explorer_reads_them(tmp_path: Path) -> None:
    with live_folders.selection_sample(tmp_path, "selection ", ".txt") as item:
        assert item.parent == tmp_path
        assert item.read_bytes() == b"selection"
    assert not item.exists()


@pytest.mark.asyncio
async def test_screenshot_selection_requires_the_manual_runner(monkeypatch) -> None:
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("RUNNER_ENVIRONMENT", "github-hosted")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(live_folders, "Path", Mock(side_effect=AssertionError("unexpected file access")))
    with pytest.raises(RuntimeError, match="hosted"):
        await live_folders.test_latest_screenshot()


def test_selection_does_not_send_keys_to_another_window(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(live_folders.sys, "platform", "linux")
    reply = Mock(side_effect=["77", 'WM_CLASS(STRING) = "thunar", "Terminal"'])
    monkeypatch.setattr(live_folders.subprocess, "check_output", reply)
    monkeypatch.setattr(live_folders.subprocess, "run", Mock(side_effect=AssertionError("unexpected input")))
    assert not live_folders._check_selection(tmp_path / "Screenshot 1.png")


@pytest.mark.asyncio
async def test_screenshot_trial_reveals_distinct_files_per_language(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    monkeypatch.setenv("RUNNER_ENVIRONMENT", "github-hosted")
    monkeypatch.setattr(live_folders.sys, "platform", "darwin")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    seen: list[Path] = []

    def selected(path: Path) -> bool:
        assert path.is_file() and path.parent == tmp_path / "Desktop"
        assert path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
        assert path.name.startswith("Screenshot ") and path.suffix == ".png"
        seen.append(path)
        return True

    reveal = Mock(return_value=True)
    monkeypatch.setattr(live_folders, "download_revealer", lambda platform: reveal)
    monkeypatch.setattr(live_folders, "_check_selection", selected)
    await live_folders.test_latest_screenshot()
    assert [call.args[0] for call in reveal.call_args_list] == ["screenshots", "screenshots"]
    assert len(set(seen)) == 2 and not any(path.exists() for path in seen)


def test_trial_reports_only_selection_counts_and_match(monkeypatch, tmp_path: Path, capsys) -> None:
    expected = tmp_path / "Screenshot 1.png"
    other = tmp_path / "report.docx"
    reply = Mock(return_value=f"{other}\n{expected}\n")
    monkeypatch.setattr(live_folders.subprocess, "check_output", reply)
    assert not live_folders.selected("win32", expected)
    out = capsys.readouterr().out
    assert "Selected 2, matching 1" in out
    assert str(tmp_path) not in out


@pytest.mark.asyncio
async def test_explorer_comparisons_require_a_hosted_runner(monkeypatch) -> None:
    monkeypatch.setenv("RUNNER_ENVIRONMENT", "self-hosted")
    monkeypatch.setattr(live_folders.subprocess, "run", Mock(side_effect=AssertionError("unexpected input")))
    with pytest.raises(RuntimeError, match="hosted"):
        await live_folders.test_explorer_methods()


def test_explorer_trial_keeps_names_out_of_script(monkeypatch, tmp_path: Path) -> None:
    run = Mock()
    monkeypatch.setattr(live_folders.subprocess, "run", run)
    target = tmp_path / "Screenshot ' test.png"
    live_folders.select_in_folder(target)
    assert run.call_args.kwargs["env"]["SAMPLE_FILE"] == str(target)
    assert str(target) not in " ".join(run.call_args.args[0])
