"""Choose menu commands by name on a hosted desktop, in English and Chinese. A stand-in counts what would reach a model."""

import json
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from contextlib import ExitStack, closing
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "bridge")]
from bridge_task import ENDINGS, Bridge, answer_for  # noqa: E402
from tests.jiuwen_stand_ins import ScriptedModel  # noqa: E402

ENDS_WITHIN_S, CHANGES_WITHIN_S = 60.0, 8.0
# How a request ended, the questions, what the bar said, the requests to do the task, and those beside it.
Said = tuple[str, list[str], str, int, int]
Seen = tuple[int, str]  # the windows of the app, and the title in front where the check is about it


@dataclass(frozen=True)
class Check:
    words: str
    says: str = ""  # what the bar says at the end; not checked when the model answers
    asks: str = ""  # the question
    allow: bool = True
    windows: int = 0  # how many more there are after it
    title: str = ""  # what the title in front says after it
    model_calls: int = 0  # requests to do the task
    judged: bool = False  # whether the model is asked beside it what the command may do; not checked when it does the task


@dataclass(frozen=True)
class App:
    """An app with a menu bar, and how to see its windows and whether one of its menus is open without the driver."""

    name: str
    start: Callable[[], None]
    seen: Callable[[], Seen]
    menu_open: Callable[[], bool]
    checks: tuple[Check, ...]


def say(bridge: Bridge, model: ScriptedModel, check: Check, task: str) -> Said:
    before, side, questions, deadline = len(model.requests), len(model.beside), [], time.monotonic() + ENDS_WITHIN_S
    bridge.send({"type": "start", "task": task, "text": check.words, "mode": "act"})
    while True:
        event = json.loads(bridge.q.get(timeout=max(0.1, deadline - time.monotonic()))[1])
        if event.get("task") not in (None, task):
            continue
        match event:
            case {"type": "keys", "active": True}:
                bridge.send({"type": "keys_ready", "task": task})
            case {"type": "confirm", "question": question}:
                questions.append(question)
                bridge.send(answer_for(event, "allow" if check.allow else "skip", task))
            case {"type": kind} if kind in ENDINGS:
                return kind, questions, event.get("summary") or event.get("reason") or "", len(model.requests) - before, len(model.beside) - side


def faults(app: App, check: Check, before: Seen, said: Said) -> list[str]:
    kind, questions, summary, calls, side = said
    found = [] if kind == "done" else [f"it ended with {kind}: {summary}"]
    if questions != ([check.asks] if check.asks else []):
        found.append(f"it asked {questions}")
    if calls != check.model_calls:
        found.append(f"{calls} requests reached the model")
    if not check.model_calls and bool(side) != check.judged:
        found.append(f"{side} questions about the command reached the model")
    if not check.model_calls and summary != check.says:
        found.append(f"it said {summary!r}")
    deadline = time.monotonic() + CHANGES_WITHIN_S
    while (now := app.seen()) != (wanted := (before[0] + check.windows, check.title or before[1])) and time.monotonic() < deadline:
        time.sleep(0.25)
    if now != wanted:
        found.append(f"the windows are {now}, not {wanted}")
    if app.menu_open():
        found.append("a menu is still open")
    return found


def tried(app: App, out: Path, model: ScriptedModel) -> int:
    app.start()
    with closing(Bridge(out, app.name.replace(" ", "-"))) as bridge:
        return checked(app, bridge, model)


def checked(app: App, bridge: Bridge, model: ScriptedModel) -> int:
    failed = 0
    for number in range(3):  # a cold Mac can fail the first reads
        if say(bridge, model, app.checks[0], f"{app.name}-warm-{number}")[2] == app.checks[0].says:
            break
    for number, check in enumerate(app.checks):
        before, began = app.seen(), time.monotonic()
        said = say(bridge, model, check, f"{app.name}-{number}")
        took, found = time.monotonic() - began, faults(app, check, before, said)
        failed += bool(found)
        if found:
            newest = max(bridge.logs.glob("*.jsonl"), key=lambda log: log.stat().st_mtime, default=None)
            print(newest.read_text(encoding="utf-8") if newest else "no run log", flush=True)
        print(f"{'FAIL' if found else 'PASS'} {app.name}: {check.words!r} {took:.1f} s: {'; '.join(found) or said[2]}", flush=True)
        time.sleep(1)
    return failed


def mac_apps(folder: Path) -> tuple[App, ...]:
    lister = folder / "windows"
    subprocess.run(["swiftc", str(HERE / "windows.swift"), "-o", str(lister)], check=True)
    note = folder / "menu-note.txt"
    note.write_text("one two three\n", encoding="utf-8")

    def app(language: str, owner: str, checks: tuple[Check, ...]) -> App:
        def start() -> None:
            while subprocess.run(["/usr/bin/killall", "TextEdit"], capture_output=True, check=False).returncode == 0:
                time.sleep(1)
            opened = ["/usr/bin/open", "-n", "-a", "TextEdit", str(note), "--args", "-AppleLanguages", f"({language})"]
            for wait in (2, 5, 10):  # Launch Services refuses an app that has only just quit
                time.sleep(wait)
                if subprocess.run(opened, check=False).returncode == 0:
                    break
            time.sleep(5)
            assert listed(), f"TextEdit did not open in {language}"

        def listed() -> list[int]:
            return [row["layer"] for row in json.loads(subprocess.check_output([lister, owner], text=True)) if row["owner"] == owner]

        return App(f"TextEdit {language}", start, lambda: (listed().count(0), ""), lambda: any(listed()), checks)

    return (
        app("en", "TextEdit", (
            Check("where is Page Setup?", "Menu: File > Page Setup…"),
            Check("menu New", "Chose “File > New” in the menu.", windows=1),
            Check("menu Close", "Skipped: Choose “File > Close”.", asks="Choose “File > Close”?", allow=False),
            Check("menu Close", "Chose “File > Close” in the menu.", asks="Choose “File > Close”?", windows=-1),
            Check("menu Paste Nothing Here", model_calls=1),
            Check("where is the railway station?", model_calls=1),
        )),
        app("zh-Hans", "文本编辑", (
            Check("页面设置在哪里？", "菜单：文件 > 页面设置…"),
            Check("菜单 新建", "已在菜单中选择“文件 > 新建”。", windows=1),
            Check("菜单 关闭", "已跳过：在菜单中选择“文件 > 关闭”。", asks="在菜单中选择“文件 > 关闭”?", allow=False),
            Check("菜单 关闭", "已在菜单中选择“文件 > 关闭”。", asks="在菜单中选择“文件 > 关闭”?", windows=-1),
            Check("菜单 没有这个命令", model_calls=1),
        )),
    )


FORM = """
using System; using System.Windows.Forms;
static class Trial {
  [STAThread] static void Main() {
    var form = new Form { Text = "Menu trial" };
    var bar = new MainMenu();
    var file = bar.MenuItems.Add("文件(&F)");
    EventHandler chosen = (sender, e) => form.Text = "Chosen " + ((MenuItem)sender).Text;
    file.MenuItems.Add("导出为 PDF(&P)...", chosen);
    file.MenuItems.Add("删除", chosen);
    file.MenuItems.Add("更多").MenuItems.Add("显示标尺", chosen);
    var grey = file.MenuItems.Add("还没有内容", chosen);
    file.Popup += (sender, e) => grey.Enabled = false;
    form.Menu = bar;
    Application.Run(form);
  }
}
"""


def windows_apps(folder: Path) -> tuple[App, ...]:
    import ctypes
    from ctypes import wintypes

    from openskydive_bridge.foreground import WindowsFront, WindowsShow, _user32

    user32 = _user32()
    user32.FindWindowW.restype = wintypes.HWND
    front, show = WindowsFront(user32), WindowsShow()

    class About(ctypes.Structure):  # GUITHREADINFO
        _fields_ = [("size", wintypes.DWORD), ("flags", wintypes.DWORD), ("windows", wintypes.HWND * 6), ("caret", wintypes.RECT)]

    def menu_open() -> bool:
        about = About(size=ctypes.sizeof(About))
        assert user32.GetGUIThreadInfo(0, ctypes.byref(about))
        return bool(about.flags & 0x4)  # GUI_INMENUMODE

    def title() -> str:
        text = ctypes.create_unicode_buffer(200)
        user32.GetWindowTextW(wintypes.HWND((front.identity() or (0, 0))[1]), text, 200)
        return text.value

    def notepads() -> int:
        count, last = 0, None
        while last := user32.FindWindowExW(None, wintypes.HWND(last), "Notepad", None):
            count += 1
        return count

    user32.FindWindowExW.restype = wintypes.HWND

    def started(command: list[str], window_title: str) -> None:
        subprocess.Popen(command)
        deadline = time.monotonic() + 30
        while not ((window := user32.FindWindowW(None, window_title)) and show.bring(window)):
            assert time.monotonic() < deadline, f"{window_title} did not come to the front"
            time.sleep(0.5)
        time.sleep(2)

    source, form, note = folder / "trial.cs", folder / "MenuTrial.exe", folder / "menu-note.txt"
    source.write_text(FORM, encoding="utf-8-sig")
    note.write_text("one two three\n", encoding="utf-8")
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run([str(compiler), "/nologo", "/target:winexe", f"/out:{form}", "/reference:System.Windows.Forms.dll", str(source)], check=True)
    return (
        App("Notepad", lambda: started(["notepad.exe", str(note)], "menu-note.txt - Notepad"), lambda: (notepads(), ""), menu_open, (
            Check("where is Page Setup?", "Menu: File > Page Setup..."),
            Check("where is Zoom In?", "Menu: View > Zoom > Zoom In"),
            Check("menu New Window", "Chose “File > New Window” in the menu.", windows=1),
            Check("menu Exit", "Skipped: Choose “File > Exit”.", asks="Choose “File > Exit”?", allow=False),
            Check("menu Exit", "Chose “File > Exit” in the menu.", asks="Choose “File > Exit”?", windows=-1),
            # On Windows a command is found to be greyed out only when its menu opens, after the question about it.
            Check("menu Cut", "“Edit > Cut” is greyed out in the menu now. Nothing was chosen.", judged=True),
            Check("menu Zoom In", "Chose “View > Zoom > Zoom In” in the menu."),
            Check("menu Time/Date", "Chose “Edit > Time/Date” in the menu.", judged=True),
            Check("menu Paste Nothing Here", model_calls=1),
            Check("where is the railway station?", model_calls=1),
        )),
        App("Chinese form", lambda: started([str(form)], "Menu trial"),
            lambda: (0, title()), menu_open, (
                Check("导出为 PDF在哪里？", "菜单：文件(F) > 导出为 PDF(P)..."),
                Check("菜单 导出为 PDF", "已在菜单中选择“文件(F) > 导出为 PDF(P)...”。", title="Chosen 导出为 PDF(&P)..."),
                Check("菜单 显示标尺", "已在菜单中选择“文件(F) > 更多 > 显示标尺”。", title="Chosen 显示标尺"),
                Check("菜单 还没有内容", "菜单中的“文件(F) > 还没有内容”现在不可用，没有选择任何菜单项。", judged=True),
                Check("菜单 删除", "已跳过：在菜单中选择“文件(F) > 删除”。", asks="在菜单中选择“文件(F) > 删除”?", allow=False),
                Check("菜单 删除", "已在菜单中选择“文件(F) > 删除”。", asks="在菜单中选择“文件(F) > 删除”?", title="Chosen 删除"),
                Check("菜单 没有这个命令", model_calls=1),
            )),
    )


def linux_apps(folder: Path) -> tuple[App, ...]:
    note = folder / "menu-note.txt"
    note.write_text("one two three\n", encoding="utf-8")

    def told(*asked: str) -> list[str]:
        return subprocess.run(["xdotool", *asked], capture_output=True, text=True, check=False).stdout.split("\n")[:-1]

    def seen() -> Seen:
        return len([name for name in told("search", "--onlyvisible", "--class", "mousepad", "getwindowname", "%@") if name.endswith("Mousepad")]), ""

    def start() -> None:
        subprocess.Popen(["mousepad", str(note)])
        time.sleep(6)
        assert seen()[0] == 1, "Mousepad did not open"

    def menu_open() -> bool:
        shown = subprocess.run(["xwininfo", "-root", "-tree"], capture_output=True, text=True, check=True).stdout
        return "popup" in shown.casefold() and "mousepad" in shown.casefold().partition("popup")[2].partition("\n")[0]

    return (App("Mousepad", start, seen, menu_open, (
        Check("where is Clear History in the menu?", "Menu: File > Open Recent > Clear History"),
        Check("where is Clear History?", model_calls=1),
        Check("Clear History在哪个菜单里？", "菜单：File > Open Recent > Clear History"),
        Check("menu Cut", "“Edit > Cut” is greyed out in the menu now. Nothing was chosen."),
        Check("menu New Window", "Chose “File > New Window” in the menu.", windows=1),
        Check("菜单 Close Window", "已跳过：在菜单中选择“File > Close Window”。", asks="在菜单中选择“File > Close Window”?", allow=False),
        Check("菜单 Close Window", "已在菜单中选择“File > Close Window”。", asks="在菜单中选择“File > Close Window”?", windows=-1),
        Check("menu Paste Nothing Here", model_calls=1),
        Check("菜单 没有这个命令", model_calls=1),
        Check("where is the railway station?", model_calls=1),
    )),)


def main() -> int:
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        raise SystemExit("This needs a disposable hosted desktop")
    out = Path(sys.argv[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        folder = Path(stack.enter_context(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        apps = {"darwin": mac_apps, "win32": windows_apps, "linux": linux_apps}[sys.platform](folder)
        model = stack.enter_context(closing(ScriptedModel([])))
        os.environ.update(model.env | {"OPENSKYDIVE_RUN_LOGS": str(out / "logs")})
        failed = sum(tried(app, out, model) for app in apps)
    print(f"{failed} of {sum(len(app.checks) for app in apps)} checks failed")
    return min(failed, 1)


if __name__ == "__main__":
    raise SystemExit(main())
