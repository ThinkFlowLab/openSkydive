"""Asked to close an app by voice, the bridge closes that window now: the task beside it is neither stopped nor queued behind."""
import asyncio
import contextlib
import ctypes
import io
import sys
from dataclasses import replace
from types import SimpleNamespace as Row
from unittest import mock

import pytest

from openskydive_bridge import close_app, session as session_module
from openskydive_bridge.driver import Driving
from openskydive_bridge.plan_runner import Reply
from openskydive_bridge.protocol import Command
from openskydive_bridge.scope import OneApp

from .test_instant import FakeDesktop
from .test_live_voice import SLOW, App, LiveEvent, Steerable, ear
from .test_voice_queue_order import until

DONE = LiveEvent("turn_done")
SAID = "把计算器关掉"


@pytest.fixture(autouse=True)
def on_windows(monkeypatch):
    monkeypatch.setattr(session_module.sys, "platform", "win32")


# --- the sentence -----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, name", [
    ("把计算器关掉", "计算器"), ("帮我把计算器关一下", "计算器"), ("计算器关了吧", "计算器"), ("关一下计算器", "计算器"),
    ("请把 计算 器 关掉。", "计算器"), ("能帮我把计算器关掉吗？", "计算器"), ("关闭计算器窗口", "计算器"), ("把那个计算器关掉", "计算器"), ("把计算器给关了", "计算器"), ("退出微信", "微信"),
    ("please close the calculator", "calculator"), ("Can you close Notepad?", "notepad"), ("Quit Notepad.", "notepad"),
    ("Close the calculator, please.", "calculator"), ("shut the calculator down", "calculator")])
def test_a_whole_order_to_close_names_its_app(said, name):
    assert name in close_app.asked(said)


@pytest.mark.parametrize("said", [
    "关闭计算器，不要", "关闭计算器不要", "关计算器，不对，关记事本", "关闭计算器，可以吗", "把计算器关了吗", "计算器关了",
    "关计算器干嘛", "停掉计算器的任务", "Close the calculator, no",
    "别关计算器", "不要关计算器", "不要把计算器关掉", "先别把计算器关掉", "计算器别关掉", "Don't close the calculator",
    "never close the calculator", "计算器关了", "计算器关了吗", "计算器怎么关不掉", "关计算器干嘛", "为什么把计算器关了", "他说把计算器关掉",
    "把计算器关了，然后别做了", "把计算器关了再打开记事本", "close the calculator and stop", "close the calculator then open Notepad",
    "停掉计算器的任务", "停止音乐", "停", "退出吧", "退出", "关掉", "关机", "把它关掉", "把那个关掉", "把这个给关了", "关掉任务", "Quit what you're doing.", "Quit this job.", "Shut it down.", "关掉音乐其他的都取消", "Did you close the calculator?", ""])
def test_any_other_sentence_orders_no_window_closed(said):
    assert "计算器" not in close_app.asked(said) and not close_app.asked(said)


# --- the code the driver runs -----------------------------------------------------------------------------------------
class Computer:
    def __init__(self, windows, stays=False, alias=()):
        self.windows, self.stays, self.alias, self.closed = windows, stays, alias, []

    def list_apps(self):
        return [Row(display_name=n, aliases=self.alias, is_running=True) for n in self.windows]

    def list_windows(self, app_name):
        return Row(windows=[Row(app_id=7, window_ref=ref) for ref in self.windows.get(app_name, ())], stop_reasons=[])

    def app(self, app_id):
        def close_window(ref):
            self.closed.append((app_id, ref))
            if not self.stays:
                self.windows = {n: [r for r in refs if r != ref] for n, refs in self.windows.items()}
        return Row(close_window=close_window)


def ran(code, computer):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        exec(code, {"computer": computer})
    return {"content": [{"type": "text", "text": out.getvalue()}], "isError": False}


@pytest.mark.parametrize("windows, meant, what", [
    ({"计算器": [3], "记事本": [4]}, "", "one"), ({"计算器": [3, 5]}, "", "one"), ({"计算器": []}, "", "several"),
    ({"记事本": [4]}, "", "none"), ({"计算器助手": [4]}, "", "none"), ({"Calculator": [3]}, "Calculator", "meant")])
def test_the_window_used_last_of_the_app_named_is_found(windows, meant, what):
    computer = Computer(windows)
    found = close_app.found_in(ran(close_app.find_code(close_app.asked(SAID), meant), computer))
    assert found.what == what and not computer.closed
    if what == "one":
        assert (found.app, found.app_id, found.window) == ("计算器", 7, 3)  # the driver lists the one used last first
        assert found.left == len(windows["计算器"]) - 1


@pytest.mark.parametrize("said, windows, meant, what", [
    ("Close the calculator", {"计算器": [3], "Excel": [4]}, "calculator / 计算器", "one"),
    ("关闭记事本", {"Notepad": [3]}, "记事本 / Notepad", "one"), ("关闭微信窗口", {"WeChat": [3]}, "微信/WeChat", "one"),
    ("Close the calculator", {"计算器": [3, 5]}, "Calculator / 计算器", "one"),  # the one used last
    ("Close the calculator", {"计算器": [3], "Calculator": [4]}, "Calculator / 计算器", "one_of_that_name"),
    ("Close the calculator", {"计算器": [3]}, "计算器", "meant"),  # not the user's own word beside it
    ("关闭淘宝", {"Chrome": [3]}, "Chrome / 谷歌浏览器", "meant"), ("关闭预算窗口", {"Excel": [3]}, "Excel", "meant"),
    ("关闭计算器", {"计算本": [3]}, "计算器 / 计算本", "meant"),  # no other language: a word misheard
    ("Close QQ", {"QQ音乐": [3]}, "QQ / QQ音乐", "meant"),  # nor is this
    ("Close the calculator", {"记事本": [3]}, "Calculator / 计算器", "none"),
    ("Close Notes", {"便笺": [3], "备忘录": [4]}, "Notes / 便笺 / 备忘录", "several")])
def test_an_app_named_in_the_other_language_is_closed_too(said, windows, meant, what):
    """The ear gives both names. The user's own word must be one of them, the app's name here the other."""
    computer = Computer(windows)
    found = close_app.found_in(ran(close_app.find_code(close_app.asked(said), meant), computer))
    assert not computer.closed
    if what == "one_of_that_name":
        assert (found.what, found.app) == ("one", "Calculator")  # the user's own word goes first
    else:
        assert found.what == what
        assert what != "one" or (found.app in windows and found.window == 3)


@pytest.mark.parametrize("stays, came", [(False, "closed"), (True, "still_open")])
def test_the_window_is_asked_to_close_once(stays, came, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    computer = Computer({"计算器": [3]}, stays)
    assert close_app.came_of(ran(close_app.close_code(close_app.Found("one", "计算器", 7, 3)), computer)) == came
    assert computer.closed == [(7, 3)]


@pytest.mark.parametrize("stays, came", [(False, "closed"), (True, "still_open")])
def test_only_the_one_used_last_of_several_is_closed(stays, came, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    computer = Computer({"计算器": [3, 5]}, stays)
    found = close_app.found_in(ran(close_app.find_code(close_app.asked(SAID)), computer))
    assert close_app.came_of(ran(close_app.close_code(found), computer)) == came
    assert computer.closed == [(7, 3)]


@pytest.mark.parametrize("windows", [[3], [3, 5]])
def test_a_window_that_asks_whether_to_save_is_left_to_the_user(windows, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    computer = Computer({"计算器": windows})
    find = close_app.find_code(close_app.asked(SAID))
    code = close_app.close_code(close_app.found_in(ran(find, computer)))
    app = computer.app

    def asks_to_save(app_id):
        def close_window(ref):
            app(app_id).close_window(ref)
            computer.windows["计算器"].append(9)
        return Row(close_window=close_window)
    computer.app = asks_to_save
    assert close_app.came_of(ran(code, computer)) == "still_open" and computer.closed == [(7, 3)]


@pytest.mark.parametrize("said, all_of_them", [("把计算器都关了", True), ("把计算器关掉", False), ("关闭计算器", False)])
def test_all_windows_is_another_order_than_one(said, all_of_them):
    assert close_app.every(said) is all_of_them


# --- a folder, by the title of its File Explorer window ----------------------------------------------------------------
class Explorer:
    """File Explorer (its name follows the display language, its process name does not) beside other apps. The desktop and
    the taskbar, which has no title, are its windows too."""

    def __init__(self, titles, others=(), name="文件资源管理器", stays=False):
        self.titles, self.others, self.name, self.stays, self.closed, self.listed = dict(titles), others, name, stays, [], []

    def list_apps(self):
        return [Row(display_name=self.name, aliases=("explorer",), is_running=True),
                *(Row(display_name=n, aliases=(), is_running=True) for n in self.others)]

    def list_windows(self, app_name):
        self.listed.append(app_name)
        titles = {1: "Program Manager", 2: "", **self.titles} if app_name == self.name else {90: "下载"}
        return Row(windows=[Row(app_id=7, window_ref=ref, title=t) for ref, t in titles.items()], stop_reasons=[])

    def app(self, app_id):
        def close_window(ref):
            self.closed.append((app_id, ref))
            if not self.stays:
                del self.titles[ref]
        return Row(close_window=close_window)


def folder(said, computer, meant=""):
    # Elsewhere no Windows is there to name a folder by its path: every drive is one that it is not asked about (4).
    no_windows = mock.patch.object(ctypes, "WinDLL", lambda _: Row(GetDriveTypeW=lambda drive: 4), create=True)
    with contextlib.nullcontext() if hasattr(ctypes, "WinDLL") else no_windows:
        return close_app.found_in(ran(close_app.find_code(close_app.asked(said), meant), computer))


@pytest.mark.parametrize("said, title", [
    ("关闭下载文件夹", "下载"), ("把下载文件夹关掉", "下载"), ("关闭下载的文件夹", "下载"), ("关闭下载窗口", "下载"),
    ("关闭下载文件夹窗口", "下载"), ("Close the Downloads folder.", "Downloads"), ("close the downloads window", "Downloads"),
    ("关闭下载文件夹", "下载 - 文件资源管理器"), ("Close the Downloads folder.", r"D:\Downloads"),
    ("Close the Downloads folder.", r"\\server\share\Downloads"), ("关闭报表文件夹", r"E:\工作\报表")])
def test_a_folder_is_found_by_the_title_of_its_window(said, title):
    found = folder(said, Explorer({3: title, 4: "图片"}))
    assert (found.what, found.app_id, found.window) == ("one", 7, 3)
    assert found.name.casefold() in ("下载", "downloads", "报表")  # what the user is told was closed


@pytest.mark.parametrize("said, title, app, meant, what", [
    ("关闭微信窗口", "微信", "WeChat", "WeChat", "meant"), ("close the notes window", "Notes", "Notepad", "Notepad", "meant"),
    ("关闭微信文件夹", "微信", "WeChat", "WeChat", "one"), ("close the notes folder", "Notes", "Notepad", "Notepad", "one"),
    ("关闭下载窗口", "下载", "WeChat", "文件资源管理器", "one")])
def test_a_window_that_may_be_an_apps_is_not_taken_for_a_folder(said, title, app, meant, what):
    """An app that runs under another name than the user's goes before a folder that happens to have the user's name."""
    assert folder(said, Explorer({3: title}, others=(app,)), meant).what == what


@pytest.mark.parametrize("said, titles, meant, what", [
    ("关闭微信窗口", {3: "微信"}, "微信 / WeChat", "several"),  # the folder has the user's word, the app the other name
    ("关闭微信窗口", {3: "图片"}, "微信 / WeChat", "one"), ("关闭微信文件夹", {}, "微信 / WeChat", "meant"),
    ("close the Downloads window", {3: "图片"}, "Downloads / 文件资源管理器", "meant")])  # not whatever folder is open
def test_the_other_name_closes_no_app_when_a_folder_may_be_meant(said, titles, meant, what):
    found = folder(said, Explorer(titles, others=("WeChat",)), meant)
    assert found.what == what and found.window != 3 and (what != "one" or found.app == "WeChat")


@pytest.mark.parametrize("said", ["close the program manager window", "关闭文件资源管理器"])
def test_the_desktop_and_the_taskbar_are_no_windows_to_close(said):
    """They belong to File Explorer. Asked to close, Windows offers to shut down."""
    assert folder(said, Explorer({})).what != "one"


@pytest.mark.parametrize("name", ["文件资源管理器", "Windows 资源管理器", "Windows Explorer"])
@pytest.mark.parametrize("said", ["关闭文件资源管理器", "把资源管理器窗口关掉", "close File Explorer"])
def test_file_explorer_itself_closes_its_only_window(said, name, monkeypatch):
    """Windows 10 lists it as "Windows 资源管理器", while its windows and its users say 文件资源管理器."""
    monkeypatch.setattr("time.sleep", lambda _: None)
    found = folder(said, computer := Explorer({3: "下载"}, name=name))
    assert (found.what, found.window, found.app) == ("one", 3, name)
    assert found.name == "The File Explorer window"
    assert close_app.came_of(ran(close_app.close_code(found), computer)) == "closed"  # the desktop stays


@pytest.mark.skipif(sys.platform != "win32", reason="Windows names its folders")
def test_a_window_titled_with_its_path_is_found_by_the_name_windows_shows(tmp_path):
    """File Explorer can be set to show the whole path: "D:\\Downloads" is the folder that Windows shows as 下载."""
    place = tmp_path / "Downloads"
    place.mkdir()
    (place / "desktop.ini").write_text("[.ShellClassInfo]\nLocalizedResourceName=下载\n", encoding="utf-16")
    ctypes.windll.kernel32.SetFileAttributesW(str(place), 1)  # read-only: Windows looks into desktop.ini
    assert folder("关闭下载文件夹", Explorer({3: str(place)})).window == 3


@pytest.mark.parametrize("said, titles, others, what", [
    ("关闭下载文件夹", {3: "下载", 5: r"D:\下载"}, (), "several"),  # two of that name
    ("关闭下载文件夹", {3: "下载 和另外 1 个标签页 - 文件资源管理器"}, (), "several"),  # it would close the other tab too
    ("关闭下载文件夹", {3: "下载资料"}, (), "several"), ("关闭下载文件夹", {3: "图片"}, (), "none"),
    ("关闭下载文件夹", {}, ("浏览器",), "none"),  # another app's window titled 下载
    ("关闭下载", {3: "下载"}, (), "none"),  # may be the downloading that is meant
    ("关闭此电脑", {3: "此电脑"}, (), "none"),  # or the computer
    ("关闭微信窗口", {3: "微信"}, ("微信",), "one")])
def test_any_other_folder_window_is_not_closed_at_once(said, titles, others, what):
    computer = Explorer(titles, others)
    found = folder(said, computer)
    assert found.what == what and found.window != 3 and not computer.closed


def test_naming_an_app_looks_at_no_folder():
    computer = Explorer({3: "微信"}, ("微信",))
    folder("关闭微信窗口", computer)
    assert computer.listed == ["微信"]


@pytest.mark.parametrize("stays, came", [(False, "closed"), (True, "still_open")])
def test_a_folder_is_closed_once_its_own_window_is_gone(stays, came, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    computer = Explorer({3: "下载", 4: "图片"}, stays=stays)
    assert close_app.came_of(ran(close_app.close_code(folder("关闭下载文件夹", computer)), computer)) == came
    assert computer.closed == [(7, 3)]


# --- with a task -----------------------------------------------------------------------------------------------------
class Desk(FakeDesktop):
    """The session's own line to the driver. ``wait_at`` holds that call until ``go`` is set."""

    def __init__(self, found=("one", "计算器", 7, 3), came="closed", wait_at=None):
        super().__init__()
        self.found, self.came, self.wait_at, self.go = found, came, wait_at, asyncio.Event()
        self.at = asyncio.Event()
        self.find_fails = False

    async def call(self, title, code, **_):
        self.calls.append((title, code))
        if title == self.wait_at:
            self.at.set()
            await self.go.wait()
        text = repr(self.found) if title == close_app.FIND_TITLE else repr(self.came)
        return {"content": [{"type": "text", "text": f"{close_app.MARK} {text}"}], "isError": (
            self.find_fails if title == close_app.FIND_TITLE else self.came == "error")}

    @property
    def closes(self):
        return [title for title, _ in self.calls].count(close_app.CLOSE_TITLE)


async def app_with(desk, state="running", **start):
    agent = Steerable([("Reading", "app.read()")] * 200, step_delay=start.pop("step_delay", SLOW))
    app = App(agent, driving=Driving(desk, lambda _: None))
    app.agent = agent
    app.session._confirm = False  # Normal mode
    await app.voice_on()
    if state != "idle":
        await app.send("start", **{"task": "t1", "text": "Export this report", "mode": "act", **start})
    if state == "paused":
        await app.send("pause", task="t1")
    return app


def order(kind="stop", words=SAID, **more):
    return ear(kind, more.pop("evidence", words), **{"close_app": "计算器", "only_close": True, **more})


async def says(app, words=SAID, call=None):
    await app.speak(words)
    await app.backend.says(call or order(words=words), DONE)
    await until(lambda: not app.live._closings)


def holder(app):
    return app.session._arbiter.holder


def told(app):
    return [e.fields["text"] for e in app.of("voice_alert")]


def untouched(app):
    return not app.of("voice_request") and not app.of("voice_steer") and not app.live._queued


@pytest.mark.parametrize("kind", ["stop", "change", "request", "pause"])
async def test_a_running_task_goes_on_by_itself(kind):
    app = await app_with(desk := Desk())
    await says(app, call=order(kind))
    assert desk.closes == 1 and app.session._running() and not app.session._arbiter.paused and untouched(app)
    assert told(app)[-1] == "已关闭计算器" and app.agent.steered == [close_app.TOLD_AGENT]
    assert "计算器" not in close_app.TOLD_AGENT
    await app.session.close()


@pytest.mark.parametrize("kind", ["stop", "change"])
async def test_a_paused_task_stays_paused_and_is_not_ended(kind):
    app = await app_with(desk := Desk(), "paused")
    await says(app, call=order(kind))
    assert desk.closes == 1 and app.session._running() and holder(app) == "pause_button" and untouched(app)
    assert "任务仍暂停" in told(app)[-1]
    await app.session.close()


@pytest.mark.parametrize("kind", ["stop", "request"])
async def test_with_no_task_none_is_started(kind):
    app = await app_with(desk := Desk(), "idle")
    await says(app, call=order(kind))
    assert desk.closes == 1 and not app.session._running() and untouched(app) and told(app) == ["已关闭计算器"]
    await app.session.close()


async def test_a_task_held_meanwhile_goes_on_only_once_the_window_is_gone():
    app = await app_with(desk := Desk(wait_at=close_app.CLOSE_TITLE))
    await app.speak(SAID)
    await app.backend.says(order(), DONE)
    await desk.at.wait()
    assert holder(app) == "voice_soft"
    desk.go.set()
    await until(lambda: holder(app) != "voice_soft")
    assert app.session._running() and not app.session._arbiter.paused
    await app.session.close()


@pytest.mark.parametrize("call", [order(), ear("change", SAID, close_app="计算器")], ids=["marked", "mark_missing"])
@pytest.mark.parametrize("came", ["still_open", "unsure", "error"])
async def test_an_app_that_may_ask_to_save_leaves_the_task_paused_and_the_answer_to_the_user(came, call):
    app = await app_with(desk := Desk(came=came), step_delay=0.01)
    await says(app, call=call)
    assert desk.closes == 1 and app.session._running() and holder(app) == "voice" and "任务已暂停" in told(app)[-1]
    steps = len(app.of("step"))
    await asyncio.sleep(0.1)
    assert len(app.of("step")) == steps  # the task answers no question for the user
    await app.session.close()


# --- called off -------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("wait_at", [close_app.FIND_TITLE, "step"])
@pytest.mark.parametrize("by", ["stop", "pause", "private", "gone", "speech"])
async def test_nothing_is_closed_once_the_user_stops_it(by, wait_at):
    app = await app_with(desk := Desk(wait_at=wait_at))
    if wait_at == "step":
        await until(lambda: app.of("step"))
        app.session._authorize.under_way = True
        app.session._authorize.step_ended = lambda *_: None
    await app.speak(SAID)
    saying = asyncio.create_task(app.backend.says(order()))
    if wait_at == "step":
        await saying
        await until(lambda: app.session._closing is not None)
    else:
        await desk.at.wait()
    if by in ("stop", "pause"):
        app.session.arrived(Command(by, {"task": "t1"}))
        await app.send(by, task="t1")
    elif by == "private":
        app.session.arrived(Command("private_mode", {"on": True}))
        await app.send("private_mode", on=True)
    elif by == "gone":
        app.session._app_gone()
    else:
        await app.live.speech_start()
    desk.go.set()
    await saying
    await until(lambda: not app.live._closings)
    assert desk.closes == 0
    assert not app.of("voice_request") and SAID not in " ".join(app.agent.steered)  # nor is the task's model asked to
    if app.session._running() and by != "private":
        assert app.session._arbiter.paused
    await app.session.close()


async def test_a_step_that_does_not_end_is_cut_and_the_task_goes_on_after(monkeypatch):
    monkeypatch.setattr(session_module, "STEP_OVER_S", 0.05)
    app = await app_with(desk := Desk())
    await until(lambda: app.of("step"))
    held = []
    app.session._authorize.under_way = True
    was = desk.call

    async def call(title, code, **more):
        if title == close_app.CLOSE_TITLE:
            held.append(holder(app))
            app.session._authorize.under_way = False
        return await was(title, code, **more)
    desk.call = call
    await says(app)
    assert held == ["voice"] and desk.closes == 1 and app.session._running() and not app.session._arbiter.paused
    await app.session.close()


@pytest.mark.parametrize("cut", [False, True])
@pytest.mark.parametrize("then", ["pause", "speech"])
async def test_a_pause_or_a_new_sentence_meanwhile_is_not_let_go(monkeypatch, cut, then):
    """The hold is of voice already, so neither changes who holds the task: it must not go on over them."""
    monkeypatch.setattr(session_module, "STEP_OVER_S", 0.05)
    app = await app_with(desk := Desk(wait_at=close_app.CLOSE_TITLE))
    await until(lambda: app.of("step"))
    app.session._authorize.under_way = cut
    await app.speak(SAID)
    await app.backend.says(order(), DONE)
    await desk.at.wait()
    assert holder(app) == ("voice" if cut else "voice_soft")
    hands = app.live._hands
    hands.pause() if then == "pause" else hands.soft_hold()
    desk.go.set()
    await until(lambda: not app.live._closings)
    await asyncio.sleep(0.05)
    assert desk.closes == 1 and app.session._running() and app.session._arbiter.paused
    await app.session.close()


async def test_your_hands_on_the_desk_meanwhile_pause_the_task_as_ever():
    app = await app_with(desk := Desk(wait_at=close_app.CLOSE_TITLE))
    await app.speak(SAID)
    await app.backend.says(order(), DONE)
    await desk.at.wait()
    assert app.session._pause_for_hands("test")
    desk.go.set()
    await until(lambda: not app.live._closings)
    assert desk.closes == 1 and app.session._running() and holder(app) == "user_input"
    await app.session.close()


async def test_a_step_planned_before_the_window_closed_is_not_done_after():
    app = await app_with(desk := Desk(wait_at=close_app.CLOSE_TITLE), step_delay=0.02)
    answers, was = [], app.session._authorize
    asked = type(was).__call__

    class Watched(type(was)):
        async def __call__(self, *args, **more):
            answers.append("asked")
            answers.append(await asked(self, *args, **more))
            return answers[-1]
    was.__class__ = Watched
    await app.speak(SAID)
    await app.backend.says(order(), DONE)
    await desk.at.wait()
    await until(lambda: answers and answers[-1] == "asked")  # the next step waits for the hold to go
    waiting = len(answers)
    await asyncio.sleep(0.05)
    assert len(answers) == waiting
    desk.go.set()
    await until(lambda: len(answers) > waiting + 1)
    assert answers[waiting] is not None and answers[waiting] != "asked"  # refused; the ones after it are judged anew
    await app.session.close()


async def held_by_nothing(app):
    """The user speaks while a question is on screen, which takes no hold; the question is gone before the ear answers."""
    was, app.session._open_question = app.session._open_question, lambda: ("q1", "")
    await app.speak(SAID)
    app.session._open_question = was
    assert app.session._running() and not app.session._arbiter.paused


async def test_a_task_that_speaking_did_not_hold_is_held_while_the_window_closes():
    app = await app_with(desk := Desk(wait_at=close_app.CLOSE_TITLE), step_delay=0.01)
    await held_by_nothing(app)
    await app.backend.says(order(), DONE)
    await desk.at.wait()
    assert holder(app) == "voice_soft"
    await asyncio.sleep(0.05)
    steps = len(app.of("step"))
    await asyncio.sleep(0.1)
    assert len(app.of("step")) == steps
    desk.go.set()
    await until(lambda: len(app.of("step")) > steps and told(app))
    assert desk.closes == 1 and not app.session._arbiter.paused and told(app) == ["已关闭计算器"]
    await app.session.close()


@pytest.mark.parametrize("then", ["stop", "pause", "speech"])
async def test_that_hold_is_not_let_go_over_what_the_user_does_meanwhile(then):
    app = await app_with(desk := Desk(wait_at=close_app.CLOSE_TITLE), step_delay=0.01)
    await held_by_nothing(app)
    await app.backend.says(order(), DONE)
    await desk.at.wait()
    if then == "speech":
        assert app.live._hands.soft_hold()
    else:
        await app.send(then, task="t1")
    desk.go.set()
    await until(lambda: not app.live._closings)
    assert desk.closes == 1 and app.session._running() == (then != "stop")
    assert then == "stop" or app.session._arbiter.paused
    await app.session.close()


async def test_nothing_is_closed_beside_an_open_question_or_a_task_nothing_holds(monkeypatch):
    app = await app_with(desk := Desk())
    monkeypatch.setattr(type(app.session._confirmations), "waiting", property(lambda _: True))
    closing = app.session._close_window(close_app.Found("one", "计算器", 7, 3), lambda: True)
    assert not app.session._arbiter.paused  # a hold would void the answer to it
    monkeypatch.setattr(type(app.session._confirmations), "waiting", property(lambda _: False))
    assert await closing == close_app.NOT_SENT and desk.closes == 0
    await app.session.close()


async def test_a_task_that_stays_paused_after_a_cut_step_is_said_to_be(monkeypatch):
    monkeypatch.setattr(session_module, "STEP_OVER_S", 0.05)
    app = await app_with(desk := Desk(wait_at=close_app.CLOSE_TITLE))
    await until(lambda: app.of("step"))
    app.session._authorize.under_way = True
    await app.speak(SAID)
    await app.backend.says(order(), DONE)
    await desk.at.wait()
    app.live._hands.soft_hold()
    desk.go.set()
    await until(lambda: not app.live._closings)
    assert holder(app) == "voice" and "已关闭计算器。任务仍暂停" in told(app)[-1]
    await app.session.close()


# --- not closed from here ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("words, more", [
    ("把计算器关了，然后别做了", {}), ("别关计算器", {}), ("计算器怎么关不掉", {}), (SAID, {"only_close": False}),
    (SAID, {"complete": False}), ("停", {})])
async def test_a_stop_that_is_not_only_that_order_holds_the_task_and_closes_nothing(words, more):
    app = await app_with(desk := Desk())
    await says(app, words, order(words=words, **more))
    assert desk.closes == 0 and app.session._running() and holder(app) == "voice"
    await app.session.close()


FOLDER = "把测试文件夹的窗口关掉"
A_FOLDER = ("one", "explorer", 7, 3, "测试文件夹")


def marked(app, name):
    return [fields for event, fields in app.marks if event == name]


@pytest.mark.parametrize("state, kind", [("idle", "request"), ("running", "change"), ("paused", "change")])
@pytest.mark.parametrize("words, name", [(FOLDER, None), ("把计算器关掉", "计算器"), ("close the Downloads folder", None)])
async def test_a_whole_order_that_the_ear_forgot_to_mark_closes_its_window(state, kind, words, name):
    app = await app_with(desk := Desk(found=A_FOLDER), state)
    await says(app, words, ear(kind, words, **({"close_app": name} if name else {})))
    assert desk.closes == 1 and untouched(app) and app.session._running() == (state != "idle")
    assert [f["ear"] for f in marked(app, "live_close_found")] == ["missing"] and not marked(app, "live_close_passed")
    assert not any(text in repr(app.marks) for text in ("测试", "计算器", "Downloads", "explorer"))
    await app.session.close()


@pytest.mark.parametrize("words, more, why", [
    (FOLDER, {"only_close": False}, "only_close_false"),
    (FOLDER, {"only_close": "false"}, "only_close_false"), (FOLDER, {"only_close": None}, "only_close_false"),
    ("关闭音乐", {}, "only_close_missing"),  # it may mean the playing: the ear leaves the fields out then, too
    (FOLDER, {"needs_which": True}, "needs_which"),
    (FOLDER, {"complete": False}, "incomplete"),
    ("别把测试文件夹的窗口关掉", {"close_app": "测试文件夹"}, "not_whole_order"),
    ("把测试文件夹的窗口关掉吗？", {"close_app": "测试文件夹"}, "not_whole_order"),
    ("把测试文件夹的窗口关掉，再打开记事本", {"close_app": "测试文件夹"}, "not_whole_order")])
async def test_an_order_without_the_mark_that_may_be_more_or_none_closes_nothing_and_the_log_says_why(words, more, why):
    app = await app_with(desk := Desk(found=A_FOLDER), "idle")
    await says(app, words, ear("request", words, **more))
    assert desk.closes == 0 and [f["why"] for f in marked(app, "live_close_passed")] == [why]
    assert not any(text in repr(app.marks) for text in ("测试", "音乐", "记事本"))
    await app.session.close()


@pytest.mark.parametrize("kind", ["stop", "pause"])
async def test_a_stop_without_the_mark_is_for_the_task(kind):
    app = await app_with(desk := Desk(found=A_FOLDER))
    await says(app, FOLDER, ear(kind, FOLDER))
    assert desk.closes == 0 and app.session._arbiter.paused
    assert [f["why"] for f in marked(app, "live_close_passed")] == ["only_close_missing"]
    await app.session.close()


@pytest.mark.parametrize("found", [("none", "", 0, 0), ("several", "", 0, 0), ("meant", "Music", 0, 0)])
async def test_an_order_without_the_mark_whose_window_is_not_told_is_for_the_tasks_model(found):
    app = await app_with(desk := Desk(found=found), "idle")
    await says(app, FOLDER, ear("request", FOLDER))
    assert desk.closes == 0 and [e.fields["text"] for e in app.of("voice_request")] == [FOLDER]
    await app.session.close()


@pytest.mark.parametrize("marks", [{}, {"only_close": True}])
async def test_an_unmarked_request_beside_a_task_still_waits_in_line_where_no_window_is_told(marks):
    app = await app_with(desk := Desk(found=("several", "", 0, 0)))
    await says(app, FOLDER, ear("request", FOLDER, **marks))
    assert desk.closes == 0 and bool(app.live._queued) == (not marks) and bool(app.of("voice_steer")) == bool(marks)
    await app.session.close()


async def test_a_sentence_about_no_close_is_not_in_that_log():
    app = await app_with(Desk(), "idle")
    await says(app, "打开记事本", ear("request", "打开记事本"))
    assert not marked(app, "live_close_passed") and not marked(app, "live_close_found")
    await app.session.close()


@pytest.mark.parametrize("change, why", [
    (dict(playback_only=True), "spoken_over"), (dict(faint=True), "faint"), (dict(short_over_reply=True), "short"),
    (dict(cut=True), "held"), (dict(cut_in=True), "start_missed"), (dict(keep_hold=True), "held"),
    (dict(unfinished_before=True), "unfinished_before"), (dict(task_epoch=-1), "other_task"),
    (dict(local_words="停"), "holding_word"), (dict(local_words=SAID + "然后打开记事本再写一封信"), "more_heard_here"),
    (dict(evidence="把记事本关掉"), "not_grounded"), (dict(kind="answer"), "kind"), (dict(turn=None), "not_newest"),
    (dict(_echo=lambda turn: True), "echo"), (dict(finder=None), "cannot_look"), (dict(asking=True), "question_open"), (dict(_unchecked=object()), "number_open"),
    (dict(_half=object()), "half_open"), (dict(_vague=(0, 0, "", "")), "which_open")])
async def test_each_condition_of_a_close_from_here_has_its_name_in_the_log(monkeypatch, change, why):
    app = await app_with(Desk(), "idle")
    await app.speak(SAID)
    live, turn = app.live, app.live._turn
    turn.heard, turn.local_words = [SAID], SAID
    kind, evidence = change.get("kind", "request"), change.get("evidence", SAID)
    assert live._why_not_closed(turn, order("request"), SAID) == ""
    call = order(kind, evidence=evidence)
    for name, value in change.items():
        if name in ("finder", "asking"):
            hands = {"find_window": None} if name == "finder" else {"asking": lambda: True}
            monkeypatch.setattr(live, "_hands", replace(live._hands, **hands))
        elif name not in ("kind", "evidence"):
            own = name == "turn" or name.startswith("_")
            monkeypatch.setattr(live if own else turn, "_turn" if name == "turn" else name, value)
    assert live._why_not_closed(turn, call, SAID) == why
    monkeypatch.undo()
    await app.session.close()


async def test_what_else_was_asked_is_not_dropped():
    words = "把计算器关了再打开记事本"
    app = await app_with(desk := Desk(), "idle")
    await says(app, words, order("request", words))
    assert desk.closes == 0 and [e.fields["text"] for e in app.of("voice_request")] == [words]
    await app.session.close()


async def test_a_holding_word_only_this_computer_heard_closes_nothing():
    app = await app_with(desk := Desk())
    await app.speak(SAID)
    app.live._turn.local_words = "停"
    await app.backend.says(order(), DONE)
    await until(lambda: not app.live._closings)
    assert desk.closes == 0 and holder(app) == "voice"
    await app.session.close()


@pytest.mark.parametrize("found", [("several", "计算器", 0, 0), ("meant", "Calculator", 0, 0)])
async def test_a_window_this_computer_cannot_tell_is_for_the_tasks_model(found):
    app = await app_with(desk := Desk(found=found), "idle")
    await says(app)
    assert desk.closes == 0 and [e.fields["text"] for e in app.of("voice_request")] == [SAID]
    await app.session.close()


@pytest.mark.parametrize("kind", ["stop", "pause"])
@pytest.mark.parametrize("state, says_so", [
    ("running", "没找到要关的窗口"), ("paused", "没找到要关的窗口，任务仍暂停。说“停”结束任务，或说“继续”"), ("idle", "没找到要关的窗口")])
async def test_a_window_that_is_not_there_is_said_and_changes_no_task(state, says_so, kind):
    app = await app_with(desk := Desk(found=("none", "", 0, 0)), state)
    await says(app, call=order(kind))
    await until(lambda: holder(app) != "voice_soft")
    assert desk.closes == 0 and told(app) == [says_so] and untouched(app) and not app.agent.steered
    assert app.session._running() == (state != "idle") and app.session._arbiter.paused == (state == "paused")
    await app.session.close()


@pytest.mark.parametrize("state", ["running", "paused"])
@pytest.mark.parametrize("why", ["linux", "one_app", "busy", "late", "failed", "garbled"])
async def test_a_window_not_looked_for_is_for_the_tasks_model_and_never_said_to_be_missing(monkeypatch, why, state):
    desk = Desk(wait_at=close_app.FIND_TITLE if why == "late" else None)
    app = await app_with(desk, state)
    if why == "linux":
        monkeypatch.setattr(session_module.sys, "platform", "linux")
    elif why == "one_app":
        app.session._scope = OneApp("Notes")
    elif why == "busy":
        app.session._instant_agent = object()
    elif why == "late":
        monkeypatch.setattr(close_app, "FIND_TIMEOUT_S", 0.05)
    elif why == "failed":
        desk.find_fails = True
    else:
        desk.found = "?"
    await says(app)
    await until(lambda: any(SAID in text for text in app.agent.steered))
    assert desk.closes == 0 and app.session._running() and not any("没找到" in t or "单独" in t for t in told(app))
    if state == "running":
        await until(lambda: not app.session._arbiter.paused)
    desk.go.set()
    app.session._instant_agent = None
    await app.session.close()


@pytest.mark.parametrize("safe", [False, True], ids=["normal", "safe"])
@pytest.mark.parametrize("state", ["running", "paused", "idle"])
async def test_only_safe_mode_leaves_the_window_you_order_closed_to_the_task_that_asks(safe, state):
    app = await app_with(desk := Desk(), "idle")
    app.session._confirm = safe
    if state != "idle":
        await app.send("start", task="t1", text="Export this report", mode="act")
    if state == "paused":
        await app.send("pause", task="t1")
    if step := app.session._authorize:
        assert step._gate.safe_mode == safe
        words = list(step.ask_first._said)
    await says(app)
    assert desk.closes == int(not safe) and not app.of("confirm") and app.session._open_question() is None
    if step and not safe:  # what the task's model is told of it is not the user's own word for any step
        assert step.ask_first._said == words and not step.given
    await app.session.close()


@pytest.mark.parametrize("how", ["guide", "dry", "confirm_all", "one_app"])
async def test_where_the_gate_would_not_let_it_nothing_is_closed(how):
    app = await app_with(desk := Desk(), mode=how if how in ("guide", "dry") else "act")
    if how == "one_app":
        app.session._scope = OneApp("Notes")
    if how == "confirm_all":
        app.session._confirm_all = True
    await says(app)
    assert desk.closes == 0
    await app.session.close()


async def test_a_folder_said_aloud_is_closed_beside_the_task_and_named():
    desk = Desk(found=("one", "文件资源管理器", 7, 3, "下载"))
    app = await app_with(desk)
    await says(app, "关闭下载文件夹")
    assert desk.closes == 1 and app.session._running()
    assert told(app)[-1] == "已关闭下载"
    await app.session.close()


# --- the driver, before the first window is named ----------------------------------------------------------------------
class Prepared(Desk):
    def __init__(self, *results, **more):
        super().__init__(**more)
        self.prepared, self.results, self.hold = 0, list(results), None

    async def prepare(self):
        self.prepared += 1
        if self.hold is not None:
            await self.hold.wait()
        result = self.results.pop(0) if self.results else {"isError": False}
        if isinstance(result, Exception):
            raise result
        return result


async def settled(app):
    if app.session._own_ready is not None:
        await app.session._own_ready


async def test_voice_turned_on_gets_the_driver_for_windows_ready_once():
    app = await app_with(desk := Prepared(), "idle")
    await settled(app)
    assert desk.prepared == 1 and desk.calls == []
    await app.live.speech_start()
    await settled(app)
    assert desk.prepared == 1
    await app.session.close()


async def test_a_window_named_meanwhile_waits_for_that_driver_and_is_closed():
    desk = Prepared()
    desk.hold = asyncio.Event()
    app = await app_with(desk, "idle")
    saying = asyncio.create_task(says(app))
    await asyncio.sleep(0.05)
    assert desk.prepared == 1 and desk.calls == []
    desk.hold.set()
    await saying
    assert desk.closes == 1 and untouched(app)
    await app.session.close()


@pytest.mark.parametrize("failed", [RuntimeError("driver missing"), {"isError": True}])
async def test_a_driver_not_made_ready_is_tried_again_and_stops_no_window_from_closing(failed):
    app = await app_with(desk := Prepared(failed), "idle")
    await settled(app)
    await says(app)
    await settled(app)
    assert desk.closes == 1 and desk.prepared == 2
    await app.session.close()


async def test_a_driver_that_hangs_is_given_up_and_tried_again_at_the_next_sentence(monkeypatch):
    monkeypatch.setattr(session_module, "CONNECT_S", 0.05)
    desk = Prepared()
    desk.hold = asyncio.Event()
    app = await app_with(desk, "idle")
    async with asyncio.timeout(2):
        await settled(app)
    assert app.session._own_ready.result() is False and not app.session._own_calls.locked()
    desk.hold.set()
    await says(app)
    await settled(app)
    assert desk.closes == 1 and desk.prepared == 2 and app.session._own_ready.result() is True
    await app.session.close()


@pytest.mark.parametrize("why", ["voice off", "private", "one app", "paused", "a task runs", "not Windows"])
async def test_the_driver_is_left_alone(why, monkeypatch):
    desk = Prepared()
    app = App(Steerable([("Reading", "app.read()")] * 200, step_delay=SLOW), driving=Driving(desk, lambda _: None))
    if why == "not Windows":
        monkeypatch.setattr(session_module.sys, "platform", "darwin")
    if why == "private":
        app.session._private = True
    if why == "one app":
        app.session._scope = OneApp("Notes")
    if why in ("a task runs", "paused"):
        await app.start()
    if why == "paused":
        await app.send("pause", task="t1")
    if why == "voice off":
        app.session._warm_driver()
    else:
        await app.voice_on()
    await settled(app)
    assert desk.prepared == 0
    await app.session.close()


# --- File Explorer's name ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, told_as", [("关闭文件资源管理器", "已关闭文件资源管理器"),
                                           ("Close File Explorer", "Closed the File Explorer window")])
async def test_file_explorer_is_told_by_its_name_and_not_its_program_s(said, told_as):
    app = await app_with(desk := Desk(found=("one", "explorer", 7, 3, "explorer")), "idle")
    await says(app, said)
    [event] = app.of("voice_alert")
    assert desk.closes == 1 and event.fields["text"] == told_as
    say = event.fields["text"].say  # so the bar shows it in the interface's language
    assert say["values"]["name"]["code"] == "voiceSaid.fileExplorer"
    await app.session.close()


async def test_an_independent_voice_close_does_not_renew_a_task_close() -> None:
    """The task was asked to close one window: one closed by voice beside it gives it no second one."""
    app = await app_with(desk := Desk(), "idle")
    left = [3, 4, 5]

    async def lists(_: str) -> Reply:
        return Reply(True, "\n".join(f"app=1 window={number} '{number}'" for number in left))

    async def closes(number: int) -> str | None:
        if (note := await step("Close Notes", f'computer.app("Notes").close_window({number})')) is None:
            step.step_ended("tool_result", {"result": ""})
            left.remove(number)
        return note

    try:
        await app.send("start", task="t1", text="Close Notes", mode="act")
        step = app.session._authorize
        step.reads_with(lists)
        assert await closes(left[0]) is None
        assert "asked to close one" in await closes(left[0])
        await says(app)
        assert desk.closes == 1
        assert "asked to close one" in await closes(left[0])
        await app.send("follow_up", task="t1", text="Close Notes")
        assert app.of("steer")[-1].fields["state"] == "taken"
        assert await asyncio.wait_for(closes(left[0]), 1) is None
        assert not app.of("confirm")
    finally:
        await app.session.close()
