from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from openskydive_bridge.open_first import typed
from tests import live_windows_places as trial


@pytest.mark.asyncio
async def test_personal_session_cannot_open_an_explorer_window(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(trial, "PLATFORM", "win32")
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    with pytest.raises(RuntimeError, match="hosted Windows"):
        await trial.test_windows_places()


@pytest.mark.asyncio
@pytest.mark.parametrize("failed", [True, False])
async def test_preserve_the_real_driver_reply(failed: bool) -> None:
    reply = SimpleNamespace(isError=failed, content=[SimpleNamespace(type="text", text="Window 1: folder"),
                                                    SimpleNamespace(type="image"), SimpleNamespace(type="text", text="Tree: full")])
    call = AsyncMock(return_value=reply)
    toolkit = trial.Folders(SimpleNamespace(call=call))
    request = {"title": "Open Downloads", "code": "read"}
    answer = await toolkit.call("computer_use", request)
    assert answer.success is not failed and answer.data["content"] == "Window 1: folder\nTree: full"
    call.assert_awaited_once_with("computer_use", request)


@pytest.mark.parametrize("handles,expected", [([91], True), ([24], False), ([91, 92], False), ([], False)])
def test_check_foreground_handle_not_process_id(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, handles: list[int], expected: bool) -> None:
    monkeypatch.setattr(trial, "WindowsFront", lambda: SimpleNamespace(identity=lambda: (24, 91)))
    monkeypatch.setattr(trial, "Dispatch", lambda name: None, raising=False)
    monkeypatch.setattr(trial.explorer_selection, "_find", lambda shell, path: [SimpleNamespace(HWND=h) for h in handles])
    assert trial.front_folder(tmp_path) is expected


@pytest.mark.asyncio
async def test_documents_starts_a_fresh_conversation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(trial.driver_patches, "offers_places", lambda: True)
    words = "打开文档文件夹"
    check = trial.first_request([], words)
    hint = typed(check.asked_for, check.first_task)
    assert hint and hint.app == "place:documents"
    assert typed(words, False).app != hint.app
