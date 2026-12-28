from unittest.mock import Mock

import pytest

from openskydive_bridge import window_size
from openskydive_bridge.protocol import Command
from openskydive_bridge.scope import EveryApp, OneApp
from tests.test_local_answers import Told, _wait_for


@pytest.mark.asyncio
@pytest.mark.parametrize("words,kind", [
    ("minimise this", "minimize"), ("minimize the window", "minimize"), ("最小化当前窗口", "minimize"),
    ("Maximise this window", "maximize"), ("maximize", "maximize"), ("最大化", "maximize"),
    ("restore this window", "restore"), ("还原窗口", "restore"),
])
async def test_exact_request(words: str, kind: str) -> None:
    trial = Told()
    send = Mock(return_value=True)
    trial.session.use_window_size(lambda key: send if key == kind else None)
    await trial.says(words)
    assert not trial.planner.queries and trial.kinds[-1] == "done"
    send.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ["maximize then save", "minimize Chrome", "最小化然后关闭", "restore backup", "maximize profit"])
async def test_exclude_longer_requests(words: str) -> None:
    trial = Told()
    resolve = Mock()
    trial.session.use_window_size(resolve)
    await trial.says(words)
    assert len(trial.planner.queries) == 1
    resolve.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["background", "scope", "all", "off", "missing", "private", "dry", "guide"])
async def test_restricted_requests_do_not_move_a_window(change: str) -> None:
    trial = Told(scope=OneApp("Notes") if change == "scope" else EveryApp(),
                 confirm_all=change == "all", instant=change != "off")
    trial.session._private = change == "private"
    resolve = Mock(return_value=None)
    trial.session.use_window_size(resolve)
    if change in {"dry", "guide"}:
        trial.mode = change
    if change == "background":
        try:
            await trial.session.handle(Command("start", {"task": "t", "text": "minimize", "mode": "act", "background": True}))
            await _wait_for(trial._events, "done", "failed")
        finally:
            await trial.session.close()
    else:
        await trial.says("minimize")
    assert len(trial.planner.queries) == int(change not in {"dry", "guide"})
    assert resolve.call_count == int(change == "missing")


@pytest.mark.parametrize("kind,show", [("minimize", 6), ("maximize", 3), ("restore", 9)])
@pytest.mark.parametrize("change", ["ok", "focus", "pid", "scope", "refused", "ignored", "error", "replaced"])
def test_verify_the_foreground_window_before_the_request(monkeypatch: pytest.MonkeyPatch, kind: str, show: int, change: str) -> None:
    user = Mock()
    user.IsWindowVisible.return_value = user.IsWindowEnabled.return_value = True
    user.GetWindow.return_value = 0
    user.GetWindowLongW.side_effect = lambda handle, index: 0x00CF0000 if index == -16 else 0
    monkeypatch.setattr(window_size.foreground, "is_cloaked", lambda handle: False)
    user.IsIconic.return_value = False
    user.IsZoomed.return_value = kind == "restore"
    active = ("notepad", "5:42")
    front = Mock(return_value=active)
    monkeypatch.setattr(window_size.foreground, "shortcut_window", front)
    monkeypatch.setattr(window_size, "settled", lambda test: test())
    same = Mock(return_value=True)
    monkeypatch.setattr(window_size, "_same_process", same)
    move = window_size.resolve(user, kind, False)
    assert move is not None
    front.return_value = {"focus": ("notepad", "5:41"), "pid": ("notepad", "7:42")}.get(change, active)

    def send(handle: int, how: int) -> bool:
        if change == "error":
            raise OSError
        if change != "ignored":
            user.IsZoomed.return_value = kind == "maximize"
            user.IsIconic.return_value = kind == "minimize"
        same.return_value = change != "replaced"
        return change != "refused"

    user.ShowWindowAsync.side_effect = send
    assert move(lambda: change != "scope") == (change == "ok")
    if change in {"focus", "pid", "scope"}:
        user.ShowWindowAsync.assert_not_called()
    else:
        user.ShowWindowAsync.assert_called_once_with(42, show)


@pytest.mark.parametrize("reason", ["disabled", "hidden", "owned", "tool", "cloaked", "iconic", "fixed", "unknown", "normal", "error"])
def test_unavailable_or_unsuitable_window(monkeypatch: pytest.MonkeyPatch, reason: str) -> None:
    user = Mock()
    user.IsWindowEnabled.return_value = reason != "disabled"
    user.IsWindowVisible.return_value = reason != "hidden"
    user.GetWindow.return_value = int(reason == "owned")
    user.IsIconic.return_value = reason == "iconic"
    user.IsZoomed.return_value = False
    user.GetWindowLongW.side_effect = lambda handle, index: {
        -16: 0x00CC0000 if reason == "fixed" else 0x00CF0000, -20: 0x80 if reason == "tool" else 0
    }[index]
    if reason == "error":
        user.GetWindow.side_effect = OSError
    monkeypatch.setattr(window_size.foreground, "shortcut_window", lambda: None if reason == "unknown" else ("editor", "44:80"))
    monkeypatch.setattr(window_size.foreground, "is_cloaked", lambda handle: reason == "cloaked")
    assert window_size.resolve(user, "restore" if reason == "normal" else "maximize", False) is None
    user.ShowWindowAsync.assert_not_called()


@pytest.mark.parametrize("change", ["permission", "hidden", "same", "ok"])
def test_recheck_at_dispatch(monkeypatch: pytest.MonkeyPatch, change: str) -> None:
    user = Mock()
    user.IsWindowEnabled.return_value = True
    user.IsWindowVisible.side_effect = [True, change != "hidden"]
    user.GetWindow.return_value = 0
    user.IsIconic.return_value = False
    user.IsZoomed.side_effect = [False, change == "same"]
    user.GetWindowLongW.side_effect = lambda handle, index: {-16: 0x10000, -20: 0}[index]
    monkeypatch.setattr(window_size.foreground, "shortcut_window", lambda: ("editor", "44:80"))
    monkeypatch.setattr(window_size.foreground, "is_cloaked", lambda handle: False)
    monkeypatch.setattr(window_size, "_same_process", lambda u, h, p: (h, p) == (80, 44))
    user.ShowWindowAsync.side_effect = lambda handle, how: setattr(user.IsZoomed, "side_effect", lambda handle: True) or True
    move = window_size.resolve(user, "maximize", False)
    assert move is not None
    allowed = Mock(side_effect=[True, change != "permission"])
    assert move(allowed) == (change == "ok")
    assert user.ShowWindowAsync.call_count == int(change == "ok")


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_windows_bindings(monkeypatch: pytest.MonkeyPatch, platform: str) -> None:
    user = Mock()
    monkeypatch.setattr(window_size.foreground, "_user32", lambda: user)
    monkeypatch.setattr(window_size.foreground, "_kernel32", Mock())
    assert bool(window_size.for_platform(platform)) == (platform == "win32")
    if platform == "win32":
        assert user.ShowWindowAsync.argtypes[0] == window_size.wintypes.HWND
        assert user.IsZoomed.argtypes == [window_size.wintypes.HWND]
        monkeypatch.setattr(window_size.foreground, "_user32", lambda: None)
        assert window_size.for_platform(platform) is None


@pytest.mark.parametrize("pid", [8, 11])
def test_same_window_process(pid: int) -> None:
    def identity(handle: int, output: object) -> int:
        output._obj.value = 8
        return 9

    user = Mock()
    user.GetWindowThreadProcessId.side_effect = identity
    assert window_size._same_process(user, 12, pid) == (pid == 8)


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["mode", "background", "ended"])
async def test_dispatch_requires_a_connection_and_keeps_the_mode_at_start(reason: str) -> None:
    trial = Told()
    allowed_at_send = []

    def move(allowed):
        if reason == "mode":
            trial.session._mode = "dry"
        elif reason == "background":
            trial.session._background = True
        else:
            trial.session.input_ended()
        allowed_at_send.append(allowed())
        return False

    trial.session.use_window_size(lambda key: move)
    await trial.says("minimize")
    assert allowed_at_send == [reason != "ended"]


@pytest.fixture
def still(monkeypatch: pytest.MonkeyPatch) -> Mock:
    user = Mock()
    user.IsWindowVisible.return_value = user.IsWindowEnabled.return_value = True
    user.GetWindow.return_value = 0
    user.IsIconic.return_value = False
    user.GetWindowLongW.side_effect = lambda handle, index: 0x00CF0000 if index == -16 else 0
    user.front = ("editor", "44:80")
    monkeypatch.setattr(window_size.foreground, "is_cloaked", lambda handle: False)
    monkeypatch.setattr(window_size.foreground, "shortcut_window", lambda: user.front)
    return user


@pytest.mark.asyncio
@pytest.mark.parametrize("zoomed,words,said", [
    (True, "maximize", "The window is already maximized."), (True, "最大化", "窗口已经是最大化状态。"),
])
async def test_say_that_the_window_has_the_size_already(still: Mock, zoomed: bool, words: str, said: str) -> None:
    still.IsZoomed.return_value = zoomed
    trial = Told()
    trial.session.use_window_size(window_size.for_user(still))
    await trial.says(words)
    assert trial.said == [said] and not trial.planner.queries
    still.ShowWindowAsync.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ["restore the window", "还原窗口"])
async def test_restore_can_mean_a_window_that_was_minimized(still: Mock, words: str) -> None:
    """After "minimize" another window is in front. That one has its normal size, and it is not the one that is meant."""
    still.IsZoomed.return_value = False
    trial = Told()
    trial.session.use_window_size(window_size.for_user(still))
    await trial.says(words)
    assert len(trial.planner.queries) == 1 and trial.planner.queries[0].endswith(words)
    still.ShowWindowAsync.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("between", [(), ("What is 12 times 7?",), ("What is 12 times 7?", "What is 2 times 3?")])
async def test_restore_after_minimize_is_not_for_the_maximized_window_behind(still: Mock, between: tuple[str, ...]) -> None:
    trial = Told()
    asked: list[str] = []
    trial.session.use_window_size(lambda key: asked.append(key) or (lambda allowed: True))
    await trial.says("minimize this window", *between, "restore the window")
    assert asked == ["minimize"] and len(trial.planner.queries) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("before", ["minimize Chrome", "shrink all of them"])
async def test_restore_after_the_model_acted_can_mean_a_window_it_minimized(still: Mock, before: str) -> None:
    trial = Told()
    asked: list[str] = []
    trial.session.use_window_size(lambda key: asked.append(key) or (lambda allowed: True))
    session = trial.session
    for task, words in (("a", before), ("b", "restore the window")):
        trial._events.clear()
        await session.handle(Command("start", {"task": task, "text": words, "mode": "act"}))
        await _wait_for(trial._events, "done", "failed")
    await session.close()
    assert not asked and len(trial.planner.queries) == 2


@pytest.mark.asyncio
async def test_restore_after_the_next_window_can_mean_the_minimized_one(still: Mock) -> None:
    trial = Told()
    asked: list[str] = []
    trial.session.use_window_size(lambda key: asked.append(key) or (lambda allowed: True))
    await trial.says("minimize", "next window", "restore the window")
    assert asked == ["minimize", "next"] and len(trial.planner.queries) == 1


@pytest.mark.asyncio
async def test_restore_after_another_window_command_is_for_the_window_in_front(still: Mock) -> None:
    trial = Told()
    asked: list[str] = []
    trial.session.use_window_size(lambda key: asked.append(key) or (lambda allowed: True))
    await trial.says("minimize", "maximize", "restore the window")
    assert asked == ["minimize", "maximize", "restore"] and not trial.planner.queries


@pytest.mark.parametrize("change", ["permission", "focus", "size"])
def test_what_was_so_already_is_checked_again(still: Mock, change: str) -> None:
    still.IsZoomed.return_value = True
    answer = window_size.for_user(still)("already maximize")
    still.front = ("editor", "44:81" if change == "focus" else "44:80")
    still.IsZoomed.return_value = change != "size"
    assert not answer(lambda: change != "permission")
