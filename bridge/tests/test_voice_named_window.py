"""The ear sees no window, so it alone cannot call a sentence vague that names an app or a window of this computer."""
import asyncio
import contextlib
import ctypes
import io
from types import SimpleNamespace as Row
from unittest import mock

import pytest

from openskydive_bridge import close_app, driver_patches, session as session_module
from openskydive_bridge.scope import OneApp

from .test_close_window import DONE, Desk, app_with, holder
from .test_live_voice import ear
from .test_voice_queue_order import until

LOOK = "List the apps and windows"
APPLE = "把记事本里叫苹果的那个窗口关掉"
WINDOWS = {"记事本": ["香蕉.txt - 记事本", "苹果.txt - 记事本"], "Google Chrome": ["Budget 2027 - Google Chrome"]}
ALSO = {"记事本": ("Notepad",)}


@pytest.fixture(autouse=True)
def on_windows(monkeypatch):
    monkeypatch.setattr(session_module.sys, "platform", "win32")
    monkeypatch.setattr(driver_patches, "offers_closed_apps", lambda: True)


class Computer:
    """What the driver tells of the apps and their windows. ``installed``: apps that do not run. ``whole``: whether all
    windows could be read."""

    def __init__(self, windows=WINDOWS, installed=("画图",), whole=True):
        self.windows, self.installed, self.whole = windows, installed, whole

    def list_apps(self, *_, **__):
        rows = [Row(display_name=n, id=n, aliases=ALSO.get(n, ()), is_running=True, visible_window_count=len(titles),
                    window_titles=tuple(titles)[:2]) for n, titles in self.windows.items()]
        return rows + [Row(display_name=n, id=n, aliases=(), is_running=False, visible_window_count=0, window_titles=())
                       for n in self.installed]

    def list_windows(self, app_name):
        return Row(windows=[Row(app_id=7, window_ref=3 + i, title=t) for i, t in enumerate(self.windows.get(app_name, ()))],
                   stop_reasons=[] if self.whole else ["late"])


def ran(code, computer):
    out = io.StringIO()
    no_windows = mock.patch.object(ctypes, "WinDLL", lambda _: Row(GetDriveTypeW=lambda drive: 4), create=True)
    with contextlib.redirect_stdout(out), contextlib.nullcontext() if hasattr(ctypes, "WinDLL") else no_windows:
        exec(code, {"computer": computer})
    return {"content": [{"type": "text", "text": out.getvalue()}], "isError": False}


class Shows(Desk):
    """A driver that runs both looks, the one for a window to close and the one for names, on a computer with these windows.
    Only the closing itself is made up."""

    def __init__(self, computer=None, wait_at=None):
        super().__init__(wait_at=wait_at)
        self.computer, self.look_fails, self.found_what = computer or Computer(), False, []

    async def call(self, title, code, **more):
        result = await super().call(title, code, **more)
        if title not in (LOOK, close_app.FIND_TITLE):
            return result
        if title == LOOK and self.look_fails:
            return {"content": [], "isError": True}
        result = ran(code, self.computer)
        if title != LOOK:
            self.found_what.append(close_app.found_in(result).what)
        return result

    @property
    def looks(self):
        return [title for title, _ in self.calls].count(LOOK)


def vague(words, kind="request", **more):
    return ear(kind, words, needs_which=True, **more)


async def said(app, words, call):
    await app.speak(words)
    await app.backend.says(call, DONE)
    await until(lambda: app.of("voice_intent"))


def asked_back(app):
    return any(e.fields["done"] is False for e in app.of("voice_intent"))


def handed(app, state):
    return [e.fields["text"] for e in app.of("voice_request")] if state == "idle" else app.agent.steered


EXPLORER = "文件资源管理器"
BOTH = {**WINDOWS, "计算器": ["计算器"]}


@pytest.mark.parametrize("state", ["idle", "running"])
@pytest.mark.parametrize("words, given, windows, what, looks", [
    (APPLE, "记事本 / Notepad", WINDOWS, "meant", 0), (APPLE, "记事本 / 计算器", BOTH, "several", 1),
    (APPLE, "", WINDOWS, "none", 1), ("把苹果那个窗口关掉", "", WINDOWS, "none", 1)])
async def test_a_window_to_close_that_the_words_name_is_not_asked_about(words, given, windows, what, looks, state):
    app = await app_with(desk := Shows(Computer(windows)), state)
    await said(app, words, vague(words, "request" if state == "idle" else "change", close_app=given, only_close=True))
    assert handed(app, state) == [words] and not asked_back(app)
    assert (desk.found_what, desk.closes, desk.looks) == ([what], 0, looks)
    await app.session.close()


@pytest.mark.parametrize("state", ["idle", "running"])
@pytest.mark.parametrize("words, given, windows, whole, what", [
    ("close the top window", "", {EXPLORER: ["Desktop"]}, True, "several"),
    ("把此窗口关掉", "", {EXPLORER: ["此电脑"]}, True, "several"),
    ("把上面那个窗口关掉", "记事本 / 计算器", BOTH, True, "several"),
    ("把旁边的窗口关掉", "记事本 / 计算器", BOTH, True, "several"),
    ("把上面那个窗口关掉", "", {EXPLORER: ["下载"], **WINDOWS}, False, "several"),
    ("把上面那个窗口关掉", "记事本 / Notepad", WINDOWS, True, "meant"), ("关掉那个", "", WINDOWS, True, None)])
async def test_a_window_to_close_that_the_words_do_not_name_is_asked_about(monkeypatch, words, given, windows, whole, what, state):
    monkeypatch.setitem(ALSO, EXPLORER, ("explorer",))
    app = await app_with(desk := Shows(Computer(windows, whole=whole)), state)
    await said(app, words, vague(words, "request" if state == "idle" else "change", close_app=given, only_close=True))
    assert not handed(app, state) and asked_back(app) and desk.closes == 0
    assert desk.found_what == ([] if what is None else [what])
    await app.session.close()


@pytest.mark.parametrize("state, kind", [("idle", "request"), ("running", "change"), ("idle", "unclear"), ("running", "unclear")])
@pytest.mark.parametrize("words, more", [
    (APPLE, {"only_close": True}), ("close the notepad window called apple", {"close_app": "Notepad / 记事本", "only_close": True}),
    ("切换到记事本", {}), ("切换到记事本。", {}), ("switch to notepad", {}), ("switch to the notepad window", {}),
    ("切换到苹果那个窗口", {}), ("switch to the budget 2027 window", {}),  # the window's own name, and no app's
    ("打开画图", {}), ("把画图打开", {"open_app": "画图", "only_open": True}), ("打开记事本", {}), ("打开苹果那个窗口", {})])
async def test_an_order_for_an_app_or_a_window_here_is_not_asked_about(words, more, state, kind):
    app = await app_with(Shows(), state)
    await said(app, words, vague(words, kind, **more))
    assert handed(app, state) == [words] and not asked_back(app)
    await app.session.close()


@pytest.mark.parametrize("state", ["idle", "running"])
@pytest.mark.parametrize("words, more", [
    ("点它", {}), ("点那个按钮", {}), ("关掉那个", {}), ("打开那个", {"open_app": "画图", "only_open": True}), ("切换到那个窗口", {}),
    ("click it", {}), ("打开那个", {"open_app": "记事本", "only_open": True}), ("打开剪映", {}), ("切换到微信", {})])
async def test_a_sentence_that_names_nothing_here_is_still_asked_about(words, more, state):
    """A name that only the ear gave is its guess."""
    app = await app_with(desk := Shows(), state)
    await said(app, words, vague(words, **more))
    assert not handed(app, state) and asked_back(app) and desk.closes == 0
    assert state == "idle" or app.session._arbiter.paused
    await app.session.close()


@pytest.mark.parametrize("state", ["idle", "running"])
@pytest.mark.parametrize("words, more", [
    ("把那张照片删了", {}), ("把那封邮件发出去", {}), ("点那个按钮", {}), ("打开照片里那张图", {}), ("打开那封邮件", {}),
    ("切换到照片里那张图", {}), ("把照片里那张图关掉", {}), ("在记事本里删掉那一行", {"open_app": "记事本", "only_open": False}),
    ("把记事本里的字号调大", {}), ("关掉记事本然后删了那个", {"close_app": "记事本", "only_close": False})])
async def test_which_thing_in_an_app_is_still_asked_about(words, more, state):
    """That the app is known does not tell which photo or mail is meant."""
    computer = Computer({**WINDOWS, "照片": ["照片"], "邮件": ["收件箱 - 邮件"], "Edge": ["按钮 - Edge"]})
    app = await app_with(desk := Shows(computer), state)
    await said(app, words, vague(words, "request" if state == "idle" else "change", **more))
    assert not handed(app, state) and asked_back(app) and desk.closes == 0
    await app.session.close()


@pytest.mark.parametrize("why", ["linux", "one_app", "busy", "late", "failed", "instead"])
async def test_what_could_not_be_looked_up_is_asked_about(monkeypatch, why):
    app = await app_with(desk := Shows(wait_at=LOOK if why == "late" else None), "running")
    if why == "linux":
        monkeypatch.setattr(session_module.sys, "platform", "linux")
    elif why == "one_app":
        app.session._scope = OneApp("Notes")
    elif why == "busy":
        app.session._instant_agent = object()
    elif why == "late":
        monkeypatch.setattr(close_app, "FIND_TIMEOUT_S", 0.05)
    desk.look_fails = why == "failed"
    await said(app, "切换到记事本", vague("切换到记事本", "change", **({"needs_instead": True} if why == "instead" else {})))
    assert not app.agent.steered and asked_back(app) and app.session._arbiter.paused
    assert desk.looks == (why in ("late", "failed"))
    desk.go.set()
    app.session._instant_agent = None
    await app.session.close()


async def test_a_pause_pressed_during_the_look_holds():
    app = await app_with(desk := Shows(wait_at=LOOK), "running")
    await app.speak("切换到记事本")
    says = asyncio.ensure_future(app.backend.says(vague("切换到记事本", "change"), DONE))
    await asyncio.wait_for(desk.at.wait(), 5)
    await app.send("pause", task="t1")
    desk.go.set()
    await says
    await until(lambda: app.of("voice_intent"))
    assert holder(app) == "pause_button" and app.session._running()
    await app.session.close()


@pytest.mark.parametrize("words, needs, named", [("切换到记事本", True, True), ("点它", True, False), ("切换到记事本", False, None)])
async def test_the_log_says_whether_the_ear_called_it_vague_and_nothing_of_what_was_said(words, needs, named):
    app = await app_with(desk := Shows(), "idle")
    await said(app, words, ear("request", words, **({"needs_which": True} if needs else {})))
    marks = [(name, fields) for name, fields in app.marks if name in ("live_intent", "live_which_checked")]
    assert [f["needs_which"] for n, f in marks if n == "live_intent"] == [needs]
    assert [f["named"] for n, f in marks if n == "live_which_checked"] == ([] if named is None else [named])
    assert desk.looks == int(bool(named))  # no wait for a sentence that is clear, nor for one about no app or window
    assert not any(text in repr(marks) for text in ("记事本", "苹果", "点它", "Notepad"))
    await app.session.close()


@pytest.mark.parametrize("words, named", [
    ("切换到记事本", True), ("切换到 苹果.txt", True), ("打开苹果.txt", True), ("切换到苹果那个窗口", True), ("切换到 记 事 本", True),
    ("switch to it", False), ("打开我", False), ("open a new item", False), ("切换到便签", False), ("切换到便签窗口", False)])
def test_names_are_compared_with_the_users_words_here(words, named):
    from openskydive_bridge import named_here
    computer = Computer({**WINDOWS, "Paint": ["It - Paint", "我 - Paint"], "openSkydive": ["便签"]})
    meant = named_here.target(words, {})
    assert bool(meant and named_here.named(words, meant, ran(named_here.code(meant.opens), computer))) is named
