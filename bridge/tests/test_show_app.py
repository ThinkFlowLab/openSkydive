"""The app a task acts on is brought forward, so the person sees the agent work (the overlay's Act mode); its Background
mode leaves it where it is."""

import asyncio
import ctypes
import sys
import threading
import time
from pathlib import Path

import pytest

from openskydive_bridge import driver_patches, foreground
from openskydive_bridge.arbiter import Action, Arbiter, Signal, resume_button, stop, voice_soft_hold
from openskydive_bridge.authorizer import Authorizer
from openskydive_bridge.confirmation import Confirmations
from openskydive_bridge.foreground import MacShow, WindowsShow, pick_window, running_bundle
from openskydive_bridge.gate import Gate
from openskydive_bridge.hands_off import HandsOff
from openskydive_bridge.plan_runner import Reply
from openskydive_bridge.run import Run
from openskydive_bridge.scope import EveryApp, OneApp

APPS = ("app=0 'Notes' (running) · 1 window 'Shopping'\n"
        "app=1 'TextEdit' (running) · 2 windows 'Untitled', \"Bob's letter\"\n"
        "app=2 'Calculator'")


@pytest.fixture
def app_input_leaves_your_hands(monkeypatch):
    """As on macOS and Windows, wherever the tests run: the driver acts on an app without the real mouse and keyboard."""
    from openskydive_bridge import session

    monkeypatch.setattr(session, "APP_INPUT_TAKES_OVER", False)


class Shown:
    def __init__(self, answer=True):
        self.calls, self.answer = [], answer

    def __call__(self, name, titles, wanted):
        self.calls.append((name, titles))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class Front:
    """The app in front, by pid, as ``Foreground`` reads it."""

    def __init__(self, front=7):
        self.now, self.brought = front, []

    def front(self):
        return self.now

    def bring_back(self, app):
        self.brought.append(app)
        self.now = app
        return True

    def name(self, app):
        return None


def authorizer_for(show, scope=None, confirm=False, answer=True, front=None, hands_off=None):
    confirmations = Confirmations()

    def emit(event):
        if event.type == "confirm":
            confirmations.answer(event.fields["id"], answer)

    run = Run("t1", emit)
    arbiter = Arbiter(lambda: confirmations.waiting)
    arbiter.begin(run.say)
    return Authorizer(run, Gate("act", scope or EveryApp(), confirm=confirm), confirmations, arbiter,
                      on_refused=lambda title, code: None, show=show, foreground=front, hands_off=hands_off)


def result(text):
    return {"result": {"content": [{"type": "text", "text": text}]}}


async def listed(authorize, text=APPS):
    assert await authorize("List the running apps", "print(computer.list_apps())") is None
    authorize.step_ended("tool_result", result(text))


async def test_the_first_app_a_task_acts_on_is_brought_forward_before_the_step_runs():
    show = Shown()
    authorize = authorizer_for(show)
    assert await authorize("Read Notes", 'app = computer.app("Notes")\napp.read(view="both")') is None
    assert show.calls == [("Notes", ())]


async def test_an_app_bound_by_number_is_shown_by_the_name_and_windows_the_app_list_gave():
    show = Shown()
    authorize = authorizer_for(show)
    await listed(authorize)
    assert await authorize("Read", "app = computer.app(1)\napp.read(window=0)") is None
    assert show.calls == [("TextEdit", ("Untitled", "Bob's letter"))]


async def test_it_is_shown_again_only_when_the_task_moves_to_another_app():
    show = Shown()
    authorize = authorizer_for(show)
    await listed(authorize)
    for code in ("computer.app(0).read()", 'computer.app(0).element(3).click()', 'computer.app("notes").read()',
                 "computer.app(1).read()", "computer.app(0).read()"):
        assert await authorize("Step", code) is None
    assert [name for name, _ in show.calls] == ["Notes", "TextEdit", "Notes"]


async def test_only_a_real_call_counts_never_a_comment_or_a_string():
    show = Shown()
    authorize = authorizer_for(show, scope=OneApp("Notes"))
    for code in ('# computer.app("Terminal")\ncomputer.app("Notes").read()',
                 'x = \'computer.app("Terminal")\'\ncomputer.app("Notes").read()'):
        authorize.paused(by_your_input=True)
        assert await authorize("Read", code) is None
    assert show.calls == [("Notes", ()), ("Notes", ())]


async def test_only_an_app_lists_result_names_numbers_and_its_first_line_for_a_number_counts():
    show = Shown()
    authorize = authorizer_for(show)
    assert await authorize("Read the page", 'computer.app("Notes").read()') is None
    authorize.step_ended("tool_result", result("page text: app=5 'Terminal' (running)"))
    assert await authorize("Read", "computer.app(5).read()") is None  # a page's text names no app
    await listed(authorize, "app=0 'Notes' (running) · 1 window 'app=0 \\'Terminal\\''\napp=0 'Terminal'")
    authorize.paused(by_your_input=True)
    assert await authorize("Read", "computer.app(0).read()") is None
    assert [name for name, _ in show.calls] == ["Notes", "Notes"]


async def test_an_app_the_list_shows_with_no_window_is_not_brought_forward():
    show = Shown()
    authorize = authorizer_for(show)
    await listed(authorize, "app=0 'Finder' (running) · 0 windows")
    assert await authorize("Read", "computer.app(0).read()") is None
    assert show.calls == []


async def test_paused_while_it_is_brought_forward_your_app_comes_back_and_the_step_does_not_run():
    import asyncio
    import threading

    front, release, called = Front(front=7), threading.Event(), asyncio.Event()
    loop = asyncio.get_running_loop()

    def show(name, titles, wanted):
        loop.call_soon_threadsafe(called.set)
        release.wait(2)
        front.now = 42
        return True

    authorize = authorizer_for(show, front=front)
    step = asyncio.create_task(authorize("Read", 'computer.app("Notes").read()'))
    await called.wait()
    authorize.paused(by_your_input=False)  # Pause
    authorize._arbiter.signal(pause_signal())
    release.set()
    assert await step is not None  # never sent
    assert front.brought == [7] and front.now == 7


async def test_paused_by_your_hands_your_focus_is_left_alone():
    import asyncio
    import threading

    front, release, called = Front(front=7), threading.Event(), asyncio.Event()
    loop = asyncio.get_running_loop()

    def show(name, titles, wanted):
        loop.call_soon_threadsafe(called.set)
        front.now = 42
        release.wait(2)
        return True

    authorize = authorizer_for(show, front=front)
    step = asyncio.create_task(authorize("Read", 'computer.app("Notes").read()'))
    await called.wait()
    authorize.user_moved()
    release.set()
    assert await step is not None
    assert front.brought == []


def pause_signal():
    return Signal("button", Action.PAUSE, 1, "Paused")


async def test_after_a_pause_the_agents_app_is_shown_again():
    show = Shown()
    authorize = authorizer_for(show)
    assert await authorize("Read", 'computer.app("Notes").read()') is None
    authorize.paused(by_your_input=True)
    assert await authorize("Read", 'computer.app("Notes").read()') is None
    assert len(show.calls) == 2


async def test_an_app_that_could_not_be_shown_is_tried_again_on_the_next_step():
    show = Shown(answer=False)  # not running yet: computer.app("Name") starts it
    authorize = authorizer_for(show)
    for _ in range(2):
        assert await authorize("Open", 'computer.app("Calculator").read()') is None
    assert len(show.calls) == 2


async def test_a_failure_to_show_never_stops_the_step():
    authorize = authorizer_for(Shown(answer=OSError("refused")))
    assert await authorize("Read", 'computer.app("Notes").read()') is None


async def test_steps_that_bind_no_app_or_an_app_never_listed_show_nothing():
    show = Shown()
    authorize = authorizer_for(show)
    assert await authorize("List apps", "print(computer.apps())") is None
    assert await authorize("Read", "computer.app(9).read()") is None  # no app list said what app 9 is
    assert show.calls == []


async def test_in_private_mode_only_the_shared_app_is_ever_shown():
    show = Shown()
    authorize = authorizer_for(show, scope=OneApp("Notes"))
    assert await authorize("Read", 'computer.app("TextEdit").read()') is not None  # refused by the scope
    assert await authorize("Read", 'computer.app("Notes").read()') is None
    assert show.calls == [("Notes", ())]


async def test_a_step_the_person_skipped_shows_nothing():
    show = Shown()
    authorize = authorizer_for(show, confirm=True, answer=False)
    assert await authorize("Delete the note", 'computer.app("Notes").element(4).click()') is not None
    assert show.calls == []


async def test_with_the_agent_working_in_the_background_nothing_is_shown():
    authorize = authorizer_for(None)
    assert await authorize("Read", 'computer.app("Notes").read()') is None  # and nothing to call


async def test_your_app_is_read_before_the_agents_is_shown_so_it_is_brought_back_at_the_end():
    front = Front(front=7)  # your app

    def show(name, titles, wanted):
        front.now = 42  # the agent's app
        return True

    authorize = authorizer_for(show, front=front)
    assert await authorize("Read", 'computer.app("Notes").read()') is None
    assert await authorize("Click", "computer.click(target=computer.app(\"Notes\").point((5, 5)))") is None
    authorize.step_ended("tool_result", {"result": "Clicked"})
    authorize.ended(stopped=False)
    assert front.brought == [7]


async def test_showing_an_app_is_not_counted_as_the_person_using_the_mouse_or_keyboard():
    idle = [60.0]  # the desktop's own count: nothing showing does resets it
    hands = HandsOff(lambda: idle[0])
    authorize = authorizer_for(Shown(), hands_off=hands)
    assert await authorize("Read", 'computer.app("Notes").read()') is None
    assert await authorize("Click", 'computer.app("Notes").element(3).click()') is None
    assert not hands.user_active()


# --- macOS: a running app's bundle, opened as the Dock does ------------------------------------------------------

LISTING = '''
 1) "loginwindow" ASN:0x0-0x3003:
    bundleID="com.apple.loginwindow"
    bundle path="/System/Library/CoreServices/loginwindow.app"
    pid = 170 type="UIElement" flavor=3
 2) "Notes" ASN:0x0-0x1a01a:
    bundleID="com.apple.Notes"
    bundle path="/System/Applications/Notes.app"
    pid = 4242 type="Foreground" flavor=3
 3) "openSkydive" ASN:0x0-0x2b02b:
    bundleID="dev.thinkflowlab.openskydive"
    bundle path="/Applications/openSkydive.app"
    pid = 99 type="Foreground" flavor=3
'''


def test_the_running_apps_bundle_is_found_by_its_name():
    assert running_bundle(LISTING, "notes") == "/System/Applications/Notes.app"


def test_an_app_shown_in_the_persons_language_is_found_by_that_name_or_its_bundles():
    listing = LISTING.replace('"Notes" ASN', '"备忘录" ASN')
    assert running_bundle(listing, "备忘录") == "/System/Applications/Notes.app"
    assert running_bundle(listing, "Notes") == "/System/Applications/Notes.app"


@pytest.mark.parametrize("name", ["loginwindow", "openSkydive", "Calculator", ""],
                         ids=["no-window", "own-bar", "not-running", "empty"])
def test_an_app_with_no_window_openskydive_itself_or_one_not_running_is_not_found(name):
    assert running_bundle(LISTING, name) is None


def test_on_macos_the_running_app_is_brought_forward_by_its_bundle(monkeypatch):
    monkeypatch.setattr(foreground, "_lsappinfo", lambda *args: LISTING if args == ("list",) else "")
    brought = []
    monkeypatch.setattr(foreground.mac_activation, "bring_forward", lambda path, wanted, within: brought.append(path))
    assert MacShow()("Notes")
    assert not MacShow()("Calculator")  # not running: not started here
    assert not MacShow()("Notes", (), lambda: False)  # stopped while it was looked up
    assert brought == ["/System/Applications/Notes.app"]


def test_on_macos_and_windows_something_shows_apps_and_elsewhere_nothing():
    assert isinstance(foreground.app_shower("darwin"), MacShow)
    assert foreground.app_shower("linux") is None


# --- Windows: the app's window restored and made the foreground window --------------------------------------------
# A faked user32: these run on every OS. Checked on a real Windows desktop as the pull request says.

WINDOWS = [(0x10, "openSkydive", "openSkydive"), (0x20, "Untitled - Notepad", "notepad"),
           (0x30, "Calculator", "ApplicationFrameHost"), (0x40, "notes.txt - Notepad", "notepad")]


def test_the_window_is_picked_by_its_program_and_titles_never_by_a_title_that_only_holds_the_name():
    assert pick_window(WINDOWS, "Notepad", ("notes.txt - Notepad",)) == 0x40
    assert pick_window(WINDOWS, "Notepad") == 0x20  # the front-most of its program's windows
    assert pick_window(WINDOWS, "Calculator") == 0x30  # a Store app: titled just its name
    assert pick_window(WINDOWS, "Paint") is None and pick_window(WINDOWS, " ") is None
    others = [(0x50, "Untitled", "winword"), (0x60, "Notes - Google Docs", "chrome"), (0x70, "Untitled", "notes")]
    assert pick_window(others, "Notes") == 0x70  # its own program first, though another's window has the title
    assert pick_window(others[:2], "Notes") is None


REGISTERED = {0x10: ("openSkydive",), 0x20: ("Notepad", "Vendor.Notepad"), 0x30: ("Rechner", "Vendor.Calculator!App"),
              0x50: ("Microsoft Edge", "MSEdge"), 0x51: ("Microsoft Edge", "MSEdge"), 0x60: ("Mail", "Vendor.Mail")}


def test_an_app_is_found_by_the_name_computer_use_gives_it_whatever_its_program_and_its_titles_now():
    windows = [(0x60, "Microsoft Edge", "chrome"), (0x50, "New page", "msedge"), (0x51, "Another page", "msedge"),
               (0x30, "Rechner", "ApplicationFrameHost"), (0x20, "Untitled", "notepad")]

    def pick(name, *titles):
        return pick_window(windows, name, titles, lambda window: REGISTERED[window])

    assert pick("Microsoft Edge", "A page that was there before") == 0x50  # not the page of that title in another app
    assert pick("Microsoft Edge", "Microsoft Edge") == 0x50  # nor a window in front that is titled so
    assert pick("Microsoft Edge", "Another page") == 0x51
    assert pick("vendor.calculator!app") == 0x30 and pick("Notepad") == 0x20
    assert pick("Edge") is None  # only a part of the name


def test_a_title_is_compared_as_computer_use_shortens_it():
    long = "A  long title " + "x" * 80
    windows = [(0x20, "Other", "notepad"), (0x21, long, "notepad")]
    assert pick_window(windows, "Notepad", ("A long title " + "x" * 50 + "…",)) == 0x21


def test_the_windows_names_are_asked_for_only_when_no_program_has_the_name():
    def never(window):
        raise AssertionError("asked")

    assert pick_window(WINDOWS, "Notepad", (), never) == 0x20


def test_on_windows_a_browser_on_another_page_than_when_it_was_listed_is_brought_forward():
    user32 = User32()
    show = WindowsShow(user32, object(), windows=lambda: [(0x50, "New page", "msedge")],
                       names_of=lambda window: REGISTERED[window], ask=NewProcess(user32))
    assert show("Microsoft Edge", ("First page",)) and user32.front == 0x50


@pytest.mark.skipif(sys.platform != "win32", reason="Windows names its windows' apps")
def test_on_windows_a_window_says_the_app_it_belongs_to():

    from openskydive_bridge.window_app import names_of_window

    user32 = ctypes.windll.user32
    user32.CreateWindowExW.restype = user32.GetShellWindow.restype = ctypes.c_void_p
    user32.CreateWindowExW.argtypes = [ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32,
                                       *[ctypes.c_int] * 4, *[ctypes.c_void_p] * 4]
    window = user32.CreateWindowExW(0, "STATIC", "never shown", 0, 0, 0, 0, 0, None, None, None, None)
    assert window
    try:
        assert names_of_window(window) == ()  # none was given
        _give_app_id(window, "Microsoft.Windows.Explorer")
        names = names_of_window(window)
        assert names[-1] == "Microsoft.Windows.Explorer" and all(names)
        _give_app_id(window, "OpenSkydive.Test.NotRegistered")
        assert names_of_window(window) == ("OpenSkydive.Test.NotRegistered",)
    finally:
        user32.DestroyWindow(ctypes.c_void_p(window))
    assert names_of_window(0) == ()


def test_an_apps_id_is_never_looked_up_as_a_path():
    from openskydive_bridge.window_app import _registered_name

    for path in ("C:\\app.exe", "folder/app", "shell:Startup"):
        assert _registered_name(None, None, path) is None  # with no shell to ask, asking would fail


def _give_app_id(window, app):
    from ctypes import byref, c_void_p

    from openskydive_bridge import window_app as w

    ctypes.windll.ole32.CoInitializeEx(None, 0)
    store, value = c_void_p(), w._Value(kind=w._TEXT)
    text = ctypes.create_unicode_buffer(app)
    value.text = ctypes.addressof(text)
    assert ctypes.windll.shell32.SHGetPropertyStoreForWindow(c_void_p(window), byref(w._guid(w._PROPERTY_STORE)), byref(store)) == 0
    with w._given_back(store):
        assert w._call(store, 6, byref(w._Key(w._guid(w._APP_ID), w._APP_ID_PLACE)), byref(value)) == 0  # SetValue
    ctypes.windll.ole32.CoUninitialize()


class User32:
    """The user32 calls WindowsShow makes; any other (a key or click sent, say) is not here and fails the test."""

    def __init__(self, minimized=False, refuses=0):
        self.front, self.minimized, self.refuses, self.calls = 0x99, minimized, refuses, []

    def IsIconic(self, window):  # noqa: N802 - user32's own names
        return self.minimized

    def ShowWindow(self, window, how):  # noqa: N802
        self.calls.append(("ShowWindow", window, how))

    def SetForegroundWindow(self, window):  # noqa: N802
        self.calls.append(("SetForegroundWindow", window))
        if self.refuses:
            self.refuses -= 1
            return False
        self.front = window
        return True

    def GetForegroundWindow(self):  # noqa: N802
        return self.front

    def GetWindowThreadProcessId(self, window, pid):  # noqa: N802
        return 555


class NewProcess:
    """Stands in for the driver's short program: Windows grants it the call, unless ``refused``. ``starts``: whether
    there is such a program, and it could be started."""

    def __init__(self, user32, refused=False, starts=True):
        self.user32, self.refused, self.starts, self.asked = user32, refused, starts, []

    def __call__(self, target, front, wanted):
        if not self.starts:
            return False
        self.asked.append((target, front))
        if not self.refused and self.user32.front == front:
            self.user32.front = target
        return True


def shows(user32, windows=(), refused=False, starts=True):
    ask = NewProcess(user32, refused, starts)
    return WindowsShow(user32, object(), windows=lambda: list(windows), ask=ask, names_of=lambda window: ()), ask


@pytest.fixture(autouse=True)
def short_wait(monkeypatch):
    monkeypatch.setattr(foreground, "_SETTLE_SECONDS", 0.02)


def test_on_windows_a_minimized_window_is_restored_and_then_asked_for():
    user32 = User32(minimized=True)
    show, ask = shows(user32, WINDOWS)
    assert show("Notepad") and ask.asked == [(0x20, 0x99)]
    assert user32.calls == [("ShowWindow", 0x20, foreground.SW_RESTORE)]


def test_on_windows_a_new_process_asks_for_the_window_and_the_bridge_does_not_try_first():
    # A try that Windows refuses can already tell other programs that the window is in front, before it is.
    # The fake has no AttachThreadInput: Windows denies it when a Store app is in front, so it must not be needed.
    for name, window in (("Calculator", 0x30), ("Notepad", 0x20)):
        user32 = User32()
        show, ask = shows(user32, WINDOWS)
        assert show(name) and user32.front == window
        assert ask.asked == [(window, 0x99)] and user32.calls == []


def test_on_windows_a_window_that_is_in_front_is_not_asked_for():
    user32 = User32()
    user32.front = 0x42
    show, ask = shows(user32)
    assert show.bring(0x42) and ask.asked == [] and user32.calls == []


def test_on_windows_a_window_the_person_went_to_meanwhile_stays_in_front():
    user32 = User32(minimized=True)

    def restored(window, how):
        user32.front = 0x77  # the person clicks another window while this one is restored

    user32.ShowWindow = restored
    show, ask = shows(user32)
    assert not show.bring(0x42) and ask.asked == [] and user32.calls == [] and user32.front == 0x77


def test_on_windows_a_granted_window_may_come_a_moment_later(monkeypatch):
    monkeypatch.setattr(foreground, "_SETTLE_SECONDS", 5)
    user32, looks = User32(), []

    def front():
        looks.append(1)
        return 0x42 if len(looks) > 4 else 0x99

    user32.GetForegroundWindow = front
    show, ask = shows(user32, refused=True)
    assert show.bring(0x42) and ask.asked == [(0x42, 0x99)] and user32.calls == []


def test_on_windows_a_new_process_that_was_started_is_not_followed_by_a_second_try():
    user32 = User32()  # it was refused, or ended before it had asked: what it did is not known
    show, ask = shows(user32, refused=True)
    assert not show.bring(0x42) and ask.asked == [(0x42, 0x99)] and user32.calls == []


def test_on_windows_the_bridge_asks_itself_where_no_new_process_can():
    user32 = User32()
    assert shows(user32, starts=False)[0].bring(0x42)
    assert user32.front == 0x42 and user32.calls == [("SetForegroundWindow", 0x42)]
    assert not shows(User32(refuses=1), starts=False)[0].bring(0x42)


@pytest.mark.parametrize("front, wanted", ((0x77, True), (0x99, False)), ids=("another window came", "no longer wanted"))
def test_on_windows_the_bridge_does_not_ask_itself_either_once_that_changed(front, wanted):
    user32, tried = User32(), []

    def not_started(target, before, still):
        tried.append(target)
        user32.front = front
        return False

    show = WindowsShow(user32, object(), windows=list, ask=not_started, names_of=lambda window: ())
    assert not show.bring(0x42, lambda: wanted or not tried)
    assert tried == [0x42] and user32.calls == [] and user32.front == front


def test_on_windows_windows_that_cannot_be_listed_show_nothing():
    def lost():
        raise OSError("no list")

    assert not WindowsShow(User32(), object(), windows=lost)("Notepad")


def test_on_windows_one_window_is_brought_forward_by_its_handle():
    user32 = User32()
    assert shows(user32)[0].bring(0x42) and user32.front == 0x42
    assert not shows(User32(), refused=True)[0].bring(0x42)
    assert not shows(object())[0].bring(0x42)


def test_on_windows_an_app_with_no_window_or_one_windows_keeps_back_is_not_shown():
    assert not shows(User32(), WINDOWS)[0]("Paint")
    assert not shows(User32(), WINDOWS, refused=True)[0]("Notepad")


MAIN, DIALOG, SECOND, OTHER = 0x10, 0x11, 0x12, 0x77


class Dialogs(User32):
    """A window with a modal dialog of its own over it, as user32 tells of the two. ``popup`` is the window of its own
    that was used last, which is the window itself where there is none. ``on_top`` is the one that lies on top, which
    Windows gives for ``GW_ENABLEDPOPUP``, where that is another."""

    def __init__(self, **options):
        super().__init__(**options)
        self.disabled, self.hidden, self.iconic, self.cloaked = {MAIN}, set(), set(), set()
        self.style, self.pids = {}, {}
        self.owners, self.popup, self.on_top = {DIALOG: MAIN}, {MAIN: DIALOG}, {}

    def IsWindowEnabled(self, window):  # noqa: N802
        return window not in self.disabled

    def IsWindowVisible(self, window):  # noqa: N802
        return window not in self.hidden

    def IsIconic(self, window):  # noqa: N802
        return window in self.iconic or (self.minimized and window == MAIN)

    def GetWindow(self, window, which):  # noqa: N802
        if which == foreground.GW_OWNER:
            return self.owners.get(window)
        assert which == 6  # GW_ENABLEDPOPUP
        return self.on_top.get(window, self.popup.get(window, window))

    def GetLastActivePopup(self, window):  # noqa: N802
        return self.popup.get(window, window)

    def GetWindowLongW(self, window, index):  # noqa: N802
        return self.style.get(window, 0)

    def GetWindowThreadProcessId(self, window, pid):  # noqa: N802
        pid._obj.value = self.pids.get(window, 4242)
        return 555


NOTEPAD = [(MAIN, "Untitled - Notepad", "Notepad")]


@pytest.fixture
def desk(monkeypatch):
    user32 = Dialogs()
    monkeypatch.setattr(foreground, "is_cloaked", lambda window: window in user32.cloaked)
    return user32


def test_on_windows_the_dialog_over_the_app_s_disabled_window_is_asked_for_in_its_place(desk):
    # Asked for the disabled window, Windows makes it active even where it refuses, and a press in the dialog is lost.
    show, ask = shows(desk, NOTEPAD)
    assert show("Notepad") and ask.asked == [(DIALOG, 0x99)] and desk.front == DIALOG and desk.calls == []


def test_on_windows_a_refused_request_for_the_dialog_is_one_request_and_no_success(desk):
    show, ask = shows(desk, NOTEPAD, refused=True)
    assert not show("Notepad") and ask.asked == [(DIALOG, 0x99)]


def test_on_windows_the_bridge_asks_for_the_dialog_itself_where_no_new_process_can(desk):
    assert shows(desk, NOTEPAD, starts=False)[0]("Notepad") and desk.calls == [("SetForegroundWindow", DIALOG)]


def test_on_windows_the_second_of_two_dialogs_is_asked_for(desk):
    desk.disabled.add(DIALOG)
    desk.owners[SECOND], desk.popup[MAIN] = DIALOG, SECOND
    show, ask = shows(desk, NOTEPAD)
    assert show("Notepad") and ask.asked == [(SECOND, 0x99)]


@pytest.mark.parametrize("front", (0x99, DIALOG, MAIN), ids=("behind", "the dialog in front", "it is in front"))
def test_on_windows_one_window_brought_by_its_handle_is_never_swapped_for_its_dialog(desk, front):
    # As a step that is sent to that window needs it: a dialog in front of it is not the window in front.
    desk.front = front
    show, ask = shows(desk, refused=True)
    assert show.bring(MAIN) is (front == MAIN) and ask.asked == ([] if front == MAIN else [(MAIN, front)])


def test_on_windows_a_disabled_window_that_is_in_front_is_left_there(desk):
    desk.front = MAIN
    show, ask = shows(desk, NOTEPAD, refused=True)
    assert show("Notepad") and ask.asked == []


def test_on_windows_a_window_that_came_to_the_front_by_itself_is_left_there(desk):
    looks = []

    def front():
        looks.append(1)
        desk.front = MAIN if len(looks) > 1 else desk.front
        return desk.front

    desk.GetForegroundWindow = front
    show, ask = shows(desk, NOTEPAD, refused=True)
    assert show("Notepad") and ask.asked == []


async def test_a_disabled_window_in_front_costs_no_request_and_no_note_at_any_step(desk):
    desk.front = MAIN
    show, ask = shows(desk, [(MAIN, "Shopping", "Notes")], refused=True)
    authorize = authorizer_for(show)
    await listed(authorize)
    for _ in range(2):
        assert await authorize("Read", "computer.app(0).read()") is None and not authorize.not_in_front()
    assert ask.asked == []


@pytest.mark.parametrize("front", (DIALOG, SECOND))
def test_on_windows_a_window_of_the_app_s_own_that_takes_input_in_front_is_not_changed(desk, front):
    # Another window of the same owner, not a modal one, can be the first that Windows names.
    desk.owners[SECOND], desk.popup[MAIN] = MAIN, SECOND
    desk.front = front
    show, ask = shows(desk, NOTEPAD)
    assert show("Notepad") and ask.asked == [] and desk.front == front


@pytest.mark.parametrize("refused", (True, False))
def test_on_windows_with_both_behind_the_window_windows_names_is_asked_for_once(desk, refused):
    # It may not be the modal one: one request, with the result that asking for the disabled window would have.
    desk.owners[SECOND], desk.popup[MAIN] = MAIN, SECOND
    show, ask = shows(desk, NOTEPAD, refused=refused)
    assert show("Notepad") is not refused and ask.asked == [(SECOND, 0x99)]


@pytest.mark.parametrize("front_after, asked", (
    (0x99, [(DIALOG, 0x99)]), (MAIN, []), (DIALOG, []), (OTHER, [])),
    ids=("stays behind", "the window came", "the dialog came", "another came"))
def test_on_windows_a_minimized_window_with_a_dialog_is_restored_first(desk, front_after, asked):
    desk.minimized = True
    desk.hidden.add(DIALOG)  # Windows hides a dialog with its minimized owner

    def restored(window, how):
        desk.calls.append(("ShowWindow", window, how))
        desk.minimized, desk.front = False, front_after
        desk.hidden.clear()

    desk.ShowWindow = restored
    show, ask = shows(desk, NOTEPAD)
    assert show("Notepad") is (front_after != OTHER) and ask.asked == asked
    assert desk.calls == [("ShowWindow", MAIN, foreground.SW_RESTORE)]


def test_on_windows_a_window_restored_by_its_own_program_asks_for_nothing(desk):
    desk.minimized = True
    show, ask = shows(desk, NOTEPAD, refused=True)
    restore = show._restore

    def restored_meanwhile(window, wanted):  # after the first look, before the restore
        desk.minimized, desk.front = False, MAIN
        return restore(window, wanted)

    show._restore = restored_meanwhile
    assert show("Notepad") and ask.asked == [] and desk.calls == []


def test_on_windows_the_dialog_used_last_is_asked_for_not_a_window_that_lies_on_top(desk):
    desk.owners[SECOND], desk.on_top[MAIN] = MAIN, SECOND  # an enabled modeless window over the modal dialog
    show, ask = shows(desk, NOTEPAD)
    assert show("Notepad") and ask.asked == [(DIALOG, 0x99)] and desk.front == DIALOG


@pytest.mark.parametrize("gone", ("hidden", "cloaked"))
def test_on_windows_a_dialog_that_is_not_to_be_seen_after_the_request_is_no_success(desk, gone):
    show, _ = shows(desk, NOTEPAD)
    ask = show._ask

    def goes_while_asked(target, front, wanted):
        ask(target, front, wanted)
        getattr(desk, gone).add(DIALOG)
        return True

    show._ask = goes_while_asked
    assert not show("Notepad")


def _no_popup(user32):
    user32.popup.clear()


def _hidden(user32):
    user32.hidden.add(DIALOG)


def _cloaked(user32):
    user32.cloaked.add(DIALOG)


def _disabled_too(user32):
    user32.disabled.add(DIALOG)


def _minimized_by_itself(user32):
    user32.iconic.add(DIALOG)


def _tool_window(user32):
    user32.style[DIALOG] = foreground.WS_EX_TOOLWINDOW


def _never_activated(user32):
    user32.style[DIALOG] = foreground.WS_EX_NOACTIVATE


def _of_another_program(user32):
    user32.pids[DIALOG] = 7


def _not_its_own(user32):
    user32.owners[DIALOG] = OTHER


def _no_process(user32):
    user32.pids.update({MAIN: 0, DIALOG: 0})


def _cannot_be_read(user32):
    def lost(window, which):
        raise OSError("the window closed")

    user32.GetWindow = lost


def _taken_by_another_program_before_the_request(user32):
    looks = []

    def front():  # the second look at the front is the last before the request
        looks.append(1)
        if len(looks) == 2:
            user32.pids[DIALOG] = 7
        return user32.front

    user32.GetForegroundWindow = front


@pytest.mark.parametrize("change", (
    _no_popup, _hidden, _cloaked, _disabled_too, _minimized_by_itself, _tool_window, _never_activated,
    _of_another_program, _not_its_own, _no_process, _cannot_be_read, _taken_by_another_program_before_the_request))
def test_on_windows_a_disabled_window_without_a_dialog_to_go_to_is_asked_for_as_before(desk, change):
    change(desk)
    show, ask = shows(desk, NOTEPAD)
    assert show("Notepad") and ask.asked == [(MAIN, 0x99)] and desk.front == MAIN


def test_on_windows_a_window_that_takes_input_is_asked_for_though_it_has_a_popup(desk):
    desk.disabled.clear()  # the popup is no dialog that waits for an answer
    show, ask = shows(desk, NOTEPAD)
    assert show("Notepad") and ask.asked == [(MAIN, 0x99)]


def _answers_while_asked(desk, then):
    asked = []

    def ask(target, front, wanted):
        asked.append(target)
        then()
        return True

    return WindowsShow(desk, object(), windows=lambda: NOTEPAD, ask=ask, names_of=lambda window: ()), asked


def test_on_windows_a_dialog_that_closes_and_gives_its_window_the_front_is_success(desk):
    def closed():
        desk.disabled.clear()
        desk.popup.clear()
        desk.front = MAIN

    show, asked = _answers_while_asked(desk, closed)
    assert show("Notepad") and asked == [DIALOG]


def test_on_windows_a_dialog_whose_handle_went_to_another_program_is_no_success(desk):
    def reused():  # the program that asks is on its way: nothing can take the request back
        desk.pids[DIALOG], desk.front = 7, DIALOG

    show, asked = _answers_while_asked(desk, reused)
    assert not show("Notepad") and asked == [DIALOG]


def test_on_windows_a_dialog_whose_handle_is_gone_leaves_the_window_behind(desk):
    show, asked = _answers_while_asked(desk, lambda: None)  # Windows refuses a handle that names no window
    assert not show("Notepad") and asked == [DIALOG] and desk.front == 0x99


# A program that brings the "window" forward (writes a file) when it has started: 0.6 s, longer than a real one takes.
LATE = "import pathlib, sys, time; time.sleep(0.6); pathlib.Path(sys.argv[1]).write_text('in front'); print('accepted')"


@pytest.fixture
def late_program(monkeypatch, tmp_path):
    """The driver's program, as a real process that is slow to start; what it writes once it has asked."""
    shown = tmp_path / "shown"
    monkeypatch.setattr(foreground, "_helper_command", lambda target, front: [sys.executable, "-c", LATE, str(shown)])
    return shown


def test_the_new_process_asks_for_the_window(late_program, monkeypatch, caplog):
    monkeypatch.setattr(foreground, "_HELPER_SECONDS", 20)
    with caplog.at_level("INFO"):
        assert foreground.ask_a_new_process(0x42, 0x99, lambda: True)
    assert late_program.exists() and "asked for the window: accepted" in caplog.text


@pytest.mark.parametrize("seconds, wanted", ((0.1, True), (20, False)), ids=("too slow", "no longer wanted"))
def test_the_new_process_is_ended_in_time_and_once_the_window_is_not_wanted(late_program, monkeypatch, seconds, wanted):
    monkeypatch.setattr(foreground, "_HELPER_SECONDS", seconds)
    started = time.monotonic()
    assert foreground.ask_a_new_process(0x42, 0x99, lambda: wanted or time.monotonic() < started + 0.1)  # started
    assert time.monotonic() - started < 0.6
    time.sleep(0.8)
    assert not late_program.exists()  # ended, not left to ask later


def test_no_process_is_started_by_a_driver_without_the_program(monkeypatch):
    monkeypatch.setattr(foreground, "_helper_command", lambda target, front: None)
    monkeypatch.setattr(foreground.subprocess, "Popen", None)
    assert foreground.ask_a_new_process(0x42, 0x99, lambda: True) is False


def test_a_new_process_that_could_not_be_started_is_said(monkeypatch):
    monkeypatch.setattr(foreground, "_helper_command", lambda target, front: [str(Path(__file__).with_name("no such program"))])
    assert foreground.ask_a_new_process(0x42, 0x99, lambda: True) is False


class LateGrant:
    """The new process asks after 0.3 s, as a real one that is still starting, unless it is ended."""

    def __init__(self, user32):
        self.user32, self.asking, self.over = user32, threading.Event(), threading.Event()

    def __call__(self, target, front, wanted):
        until = time.monotonic() + 0.3
        self.asking.set()
        while wanted():
            if time.monotonic() >= until:
                self.user32.front = target
                break
            time.sleep(0.01)
        self.over.set()
        return True


def the_person_moves(authorize):
    authorize.user_moved()


def the_task_is_paused(authorize):
    authorize._arbiter.signal(pause_signal())


def the_task_is_paused_and_resumed_at_once(authorize):
    authorize._arbiter.signal(pause_signal())
    authorize._arbiter.signal(resume_button())
    assert authorize._arbiter.free  # only the count of holds tells


def the_person_speaks(authorize):
    held = authorize.holds
    authorize._arbiter.signal(voice_soft_hold())
    assert authorize.holds == held  # only the hold itself tells: speaking is not counted


def the_task_is_stopped(authorize):
    authorize._arbiter.signal(stop())


def a_new_instruction_comes(authorize):
    authorize._confirmations.withdraw()


def nothing_is_said(authorize):
    pass


@pytest.mark.parametrize("cancelled, ends", (
    (False, the_person_moves), (False, the_task_is_paused), (False, the_task_is_stopped),
    (False, the_task_is_paused_and_resumed_at_once), (False, the_person_speaks),
    (False, a_new_instruction_comes), (True, the_task_is_stopped), (True, nothing_is_said)))
async def test_on_windows_no_window_comes_forward_once_the_task_was_interrupted(cancelled, ends):
    """The window in front did not change, so only the interruption says that the task's window is not wanted."""
    user32 = User32()
    ask = LateGrant(user32)
    show = WindowsShow(user32, object(), windows=lambda: WINDOWS, ask=ask, names_of=lambda window: ())
    authorize = authorizer_for(show)
    step = asyncio.create_task(authorize("Read", 'computer.app("Notepad").read()'))
    assert await asyncio.to_thread(ask.asking.wait, 5)
    ends(authorize)
    if cancelled:
        step.cancel()
        with pytest.raises(asyncio.CancelledError):
            await step
    else:
        assert await step is not None  # never sent
    assert await asyncio.to_thread(ask.over.wait, 5)
    await asyncio.sleep(0.4)
    assert user32.front == 0x99


def test_on_windows_a_window_not_wanted_any_more_is_not_asked_for():
    user32 = User32(minimized=True)
    show, ask = shows(user32, WINDOWS)
    assert not show("Notepad", (), lambda: False) and user32.calls == [] and ask.asked == []
    looks, (show, ask) = [], shows(User32(minimized=True))
    assert not show.bring(0x42, lambda: looks.append(1) or len(looks) < 3)  # interrupted while it was restored
    assert ask.asked == []


def test_a_driver_without_patch_0075_gives_no_program(monkeypatch):
    monkeypatch.setattr(driver_patches, "offers_bring_forward", lambda: False)
    assert foreground._helper_command(1, 2) is None


# --- the overlay's mode, sent with each task, and the modes that act on no app -----------------------------------


@pytest.mark.parametrize(("fake", "shown"), [(False, True), (True, False)], ids=["agent", "demo"])
def test_the_bridge_can_show_apps_unless_it_is_the_demo(monkeypatch, fake, shown):
    from types import SimpleNamespace

    from openskydive_bridge import __main__ as main

    monkeypatch.setattr(main, "app_shower", lambda: "shower")
    # The old launch-time variable no longer decides anything: the overlay's mode does, per task.
    monkeypatch.setenv("OPENSKYDIVE_WORK_IN_BACKGROUND", "1")
    assert (main._show(SimpleNamespace(fake=fake)) == "shower") is shown


def reads_notes():
    async def run(on_event, authorize):
        assert await authorize("Read", 'computer.app("Notes").read()') is None
        return "done"

    return run


async def test_a_task_started_in_background_mode_leaves_its_app_where_it_is():
    from .test_session import Overlay, Scripted

    overlay = Overlay(Scripted(reads_notes(), reads_notes()), show=(show := Shown()))
    await overlay.start(background=True)
    await overlay.until("done")
    assert show.calls == []
    await overlay.start(task="t2")  # the next task in Act mode is shown again: nothing carries over
    await overlay.until("done", count=2)
    assert show.calls == [("Notes", ())]


async def test_set_mode_carries_background_to_a_follow_up_and_back():
    from .test_session import Overlay, Scripted

    overlay = Overlay(Scripted(reads_notes(), reads_notes(), reads_notes()), show=(show := Shown()))
    await overlay.start()
    await overlay.until("done")
    assert show.calls == [("Notes", ())]
    await overlay.send("set_mode", mode="act", background=True)
    await overlay.send("follow_up", task="t1", text="Again")
    await overlay.until("done", count=2)
    assert show.calls == [("Notes", ())]
    await overlay.send("set_mode", mode="act")  # no background: Act again
    await overlay.send("follow_up", task="t1", text="Once more")
    await overlay.until("done", count=3)
    assert show.calls == [("Notes", ()), ("Notes", ())]


async def test_background_mode_asks_first_as_act_does():
    from .test_session import SEND, Overlay

    from openskydive_bridge.fake_agent import FakeAgent

    overlay = Overlay(FakeAgent([SEND]), show=Shown())
    await overlay.start(background=True)
    await overlay.until("confirm")
    await overlay.session.close()


@pytest.mark.usefixtures("app_input_leaves_your_hands")
async def test_background_mode_never_pauses_for_your_mouse_or_keyboard():
    """In Background you go on using the computer: your hands do not pause the task, before a step or while it thinks."""
    from .test_session import CLICK, READ, Hands, Overlay

    from openskydive_bridge.fake_agent import FakeAgent

    hands = Hands(active=True)
    overlay = Overlay(FakeAgent([READ, CLICK], step_delay=0.02), confirm=False, hands_off=hands, show=Shown())
    await overlay.start(background=True)
    await overlay.until("done")
    assert overlay.of("paused") == [] and len(overlay.of("step")) == 2


@pytest.mark.usefixtures("app_input_leaves_your_hands")
async def test_act_mode_still_pauses_for_your_mouse_or_keyboard_after_a_background_task():
    from .test_session import CLICK, Hands, Overlay

    from openskydive_bridge.fake_agent import FakeAgent

    hands = Hands(active=True)
    overlay = Overlay(FakeAgent([CLICK]), confirm=False, hands_off=hands, show=Shown())
    await overlay.start(background=True)
    await overlay.until("done")
    overlay.session._agent = FakeAgent([CLICK])
    await overlay.start(task="t2")
    await overlay.until("paused")
    assert len(overlay.of("step")) == 1  # the Background task's click only
    await overlay.session.close()


async def test_a_step_that_takes_over_your_mouse_and_keyboard_still_asks_in_background_mode():
    from .test_session import TAKE_OVER, Hands, Overlay

    from openskydive_bridge.fake_agent import FakeAgent

    overlay = Overlay(FakeAgent([TAKE_OVER]), hands_off=Hands(active=True), show=Shown())
    await overlay.start(background=True)
    await overlay.until("confirm")
    assert overlay.of("confirm")[0].fields["allow"] == "Take over"
    assert overlay.of("paused") == []
    await overlay.session.close()


async def test_in_background_mode_your_hands_pause_a_step_that_takes_over_your_mouse_and_keyboard_before_it():
    """Background leaves your hands free only for steps that don't take the real mouse and keyboard (user's decision,
    2026-12-21): a step that does is asked first, and if you are using them, it waits for Resume, as in Act."""
    from .test_session import TAKE_OVER, Hands, Overlay

    from openskydive_bridge.fake_agent import FakeAgent

    hands = Hands(active=True)
    overlay = Overlay(FakeAgent([TAKE_OVER]), hands_off=hands, show=Shown())
    await overlay.start(background=True)
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("paused")
    assert overlay.of("paused")[0].fields["reason"] == "Paused: you used the mouse or keyboard"
    assert overlay.of("step") == []
    hands.active = False
    await overlay.send("resume", task="t1")
    await overlay.until("done")
    await overlay.session.close()


async def test_in_background_mode_your_hands_pause_a_step_that_takes_over_while_it_runs():
    from .test_session import TAKE_OVER, Hands, Overlay, Scripted

    hands = Hands(active=False)

    async def run(on_event, authorize):
        assert await authorize(*TAKE_OVER) is None
        on_event("tool_call", {"name": "computer_use", "arguments": {"code": TAKE_OVER[1], "title": TAKE_OVER[0]}})
        hands.active = True  # you grab the mouse while the agent's step holds it
        await asyncio.sleep(0.1)  # the session's watcher looks every 5 ms
        on_event("tool_result", {"name": "computer_use", "result": {}})
        return "done"

    overlay = Overlay(Scripted(run), hands_off=hands, show=Shown())
    await overlay.start(background=True)
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("paused")
    assert overlay.of("paused")[0].fields["reason"] == "Paused: you used the mouse or keyboard"
    await overlay.session.close()


@pytest.mark.usefixtures("app_input_leaves_your_hands")
async def test_in_background_mode_your_hands_do_not_pause_the_steps_after_a_takeover(monkeypatch):
    from openskydive_bridge import authorizer

    from .test_session import CLICK, TAKE_OVER, Hands, Overlay, Scripted

    monkeypatch.setattr(authorizer, "TAKEOVER_TAIL_S", 0.01)
    hands = Hands(active=False)
    answers: list = []

    async def run(on_event, authorize):
        answers.append(await authorize(*TAKE_OVER))
        on_event("tool_call", {"name": "computer_use", "arguments": {"code": TAKE_OVER[1], "title": TAKE_OVER[0]}})
        on_event("tool_result", {"name": "computer_use", "result": {}})
        await asyncio.sleep(0.05)
        hands.active = True  # the takeover is over: from here your hands are yours again
        await asyncio.sleep(0.05)
        answers.append(await authorize(*CLICK))
        return "done"

    overlay = Overlay(Scripted(run), hands_off=hands, show=Shown())
    await overlay.start(background=True)
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("done")
    assert answers == [None, None] and overlay.of("paused") == []
    await overlay.session.close()


def _real_hands():
    """A real HandsOff over a desktop whose last input the test sets: ``moving`` keeps it current."""
    import time

    last = [float("-inf")]
    hands = HandsOff(lambda: time.monotonic() - last[0])

    async def moving(seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            last[0] = time.monotonic()
            await asyncio.sleep(0.02)

    return hands, moving


@pytest.mark.parametrize("background", [False, True])
async def test_with_a_real_hands_off_your_input_through_a_takeover_step_pauses_the_task(background):
    """Review, 2026-12-21: input during the agent's own step can't be told from its clicks (``HandsOff.acting``), so a
    takeover step is paused by input that goes on past it, in Background as in Act."""
    from .test_session import READ, TAKE_OVER, Overlay, Scripted

    hands, moving = _real_hands()
    answers: list = []

    async def run(on_event, authorize):
        answers.append(await authorize(*TAKE_OVER))
        on_event("tool_call", {"name": "computer_use", "arguments": {"code": TAKE_OVER[1], "title": TAKE_OVER[0]}})
        await asyncio.sleep(0.6)  # a gap: what follows is not the click that answered the card (HandsOff's chain)
        await moving(0.5)  # you grab the mouse during the step
        on_event("tool_result", {"name": "computer_use", "result": {}})
        await moving(1.5)  # and keep going after it
        answers.append(await authorize(*READ))
        return "done"

    overlay = Overlay(Scripted(run), hands_off=hands, show=Shown())
    await overlay.start(background=background)
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("paused")
    assert overlay.of("paused")[0].fields["reason"] == "Paused: you used the mouse or keyboard"
    await overlay.session.close()


@pytest.mark.usefixtures("app_input_leaves_your_hands")
async def test_with_a_real_hands_off_background_steps_long_after_a_takeover_do_not_pause(monkeypatch):
    from openskydive_bridge import authorizer

    from .test_session import CLICK, TAKE_OVER, Overlay, Scripted

    monkeypatch.setattr(authorizer, "TAKEOVER_TAIL_S", 0.2)
    hands, moving = _real_hands()
    answers: list = []

    async def run(on_event, authorize):
        answers.append(await authorize(*TAKE_OVER))
        on_event("tool_call", {"name": "computer_use", "arguments": {"code": TAKE_OVER[1], "title": TAKE_OVER[0]}})
        on_event("tool_result", {"name": "computer_use", "result": {}})
        await asyncio.sleep(0.8)  # past the agent's own slack and the takeover's tail
        await moving(0.3)  # your own work, in Background, while the agent goes on
        answers.append(await authorize(*CLICK))
        return "done"

    overlay = Overlay(Scripted(run), hands_off=hands, show=Shown())
    await overlay.start(background=True)
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("done")
    assert answers == [None, None] and overlay.of("paused") == []
    await overlay.session.close()


async def test_guiding_shows_no_app():
    from .test_session import Overlay, Scripted

    show, answers = Shown(), []

    async def run(on_event, authorize):
        answers.append(await authorize("Read", 'computer.app("Notes").read()'))
        return "done"

    overlay = Overlay(Scripted(run), show=show)
    await overlay.start()
    await overlay.until("done")
    assert show.calls == [("Notes", ())]

    overlay = Overlay(Scripted(run), show=(guided := Shown()))
    await overlay.start(mode="guide")
    await overlay.until("done")
    assert guided.calls == []


async def test_paused_after_you_moved_to_a_third_app_your_focus_is_left_alone():
    import asyncio
    import threading

    class Moving(Front):
        def __init__(self):
            super().__init__(front=7)
            self.reads = iter([7, 42, 55])  # yours, the agent's just brought forward, then the one you went to

        def front(self):
            return next(self.reads, 55)

    front, release, called = Moving(), threading.Event(), asyncio.Event()
    loop = asyncio.get_running_loop()

    def show(name, titles, wanted):
        loop.call_soon_threadsafe(called.set)
        release.wait(2)
        return True

    authorize = authorizer_for(show, front=front)
    step = asyncio.create_task(authorize("Read", 'computer.app("Notes").read()'))
    await called.wait()
    authorize._arbiter.signal(pause_signal())
    release.set()
    assert await step is not None
    assert front.brought == []


@pytest.mark.parametrize("background", [True, False])
@pytest.mark.parametrize("shared", [True, False])
@pytest.mark.parametrize("act", ["app.click(at=(75, 386), window=0)", "app.element(3).click()", "app.element(3).type_text('Ada')"])
async def test_in_background_mode_app_input_asks_where_the_driver_may_use_the_real_mouse_and_keyboard_for_it(
        monkeypatch, background, shared, act):
    """On Linux the driver brings the app forward for typing and for some clicks, and its receipt does not say so."""
    from .test_session import Overlay

    from openskydive_bridge import session
    from openskydive_bridge.fake_agent import FakeAgent

    monkeypatch.setattr(session, "APP_INPUT_TAKES_OVER", shared)
    look = ("Look", 'app = computer.app("Notes")\napp.read()')
    overlay = Overlay(FakeAgent([look, ("Fill in the note", f'app = computer.app("Notes")\n{act}')]), show=Shown())
    await overlay.start(background=background)
    if background and shared:
        await overlay.until("confirm")
        assert overlay.of("confirm")[0].fields["allow"] == "Take over"
        await overlay.send("answer", task="t1", id="c1", allow=False)
    await overlay.until("done")
    assert len(overlay.of("confirm")) == (background and shared)
    await overlay.session.close()


async def test_an_app_bound_by_name_is_shown_with_the_windows_the_app_list_gave():
    """Windows finds a window by its title where its program is not named as the driver names the app."""
    show = Shown()
    authorize = authorizer_for(show)
    await listed(authorize)
    assert await authorize("Read", 'app = computer.app("textedit")\napp.read()') is None
    assert show.calls == [("textedit", ("Untitled", "Bob's letter"))]


class Listing:
    """The bridge's own look at the running apps; ``text`` None: it cannot be made."""

    def __init__(self, text=APPS):
        self.text, self.codes = text, []

    async def __call__(self, code):
        self.codes.append(code)
        return Reply(self.text is not None, self.text or "")


def looking(show, listing, **options):
    authorize = authorizer_for(show, **options)
    authorize.reads_with(listing)
    return authorize


@pytest.mark.parametrize(("number", "shown"), [
    (0, ("Notes", ("Shopping",))), (1, ("TextEdit", ("Untitled", "Bob's letter"))),
])
async def test_a_number_that_came_from_a_list_of_windows_is_brought_forward_too(number, shown):
    """12-27, Windows: the model took the number from ``list_windows``, the window stayed behind, and it said it was in front."""
    show, listing = Shown(), Listing()
    authorize = looking(show, listing)
    assert await authorize("Find the window", 'print(computer.list_windows(app_name="notes"))') is None
    authorize.step_ended("tool_result", result(f"app={number} window=9 'Shopping' (background app)"))
    assert await authorize("Read", f"computer.app({number}).read()") is None
    assert show.calls == [shown]
    assert authorize.not_in_front() is None
    assert await authorize("Read", f"computer.app({number}).read()") is None
    assert len(listing.codes) == 1  # known now


async def test_an_app_listed_before_it_had_a_window_is_brought_forward_once_it_has_one():
    show, listing = Shown(), Listing("app=0 'Notes' (running) · 0 windows")
    authorize = looking(show, listing)
    await listed(authorize, listing.text)
    assert await authorize("Read", "computer.app(0).read()") is None
    assert show.calls == [] and authorize.not_in_front() is None  # there is no window to bring
    listing.text = APPS
    assert await authorize("Read", "computer.app(0).read()") is None
    assert show.calls == [("Notes", ("Shopping",))]


@pytest.mark.parametrize("text", [None, "app=7 'Other' (running) · 1 window 'x'"], ids=["no list", "not in it"])
async def test_a_number_that_stands_for_no_known_app_is_said_not_to_be_in_front_and_the_step_runs(text):
    show = Shown()
    authorize = looking(show, Listing(text))
    assert await authorize("Read", "computer.app(0).read()") is None
    assert show.calls == []
    note = authorize.not_in_front()
    assert "computer.app(0)" in note and "not brought to the front" in note
    assert authorize.not_in_front() is None  # said once


@pytest.mark.parametrize("answer", [False, OSError("gone")])
@pytest.mark.parametrize("bound", ["0", "'Notes'"])
async def test_a_window_that_could_not_be_brought_forward_is_said_not_to_be_in_front(answer, bound):
    show = Shown(answer)
    authorize = authorizer_for(show)
    await listed(authorize)
    assert await authorize("Read", f"computer.app({bound}).read()") is None
    note = authorize.not_in_front()
    assert f"computer.app({bound})" in note and "Shopping" not in note
    show.answer = True
    assert await authorize("Read", f"computer.app({bound}).read()") is None
    assert authorize.not_in_front() is None


async def test_an_app_that_is_not_open_yet_is_not_said_to_be_behind():
    authorize = authorizer_for(Shown(False))
    await listed(authorize)
    for bound in ("2", "'Calculator'", "'Maps'"):
        assert await authorize("Open it", f"computer.app({bound}).read()") is None
        assert authorize.not_in_front() is None


async def test_in_private_mode_a_number_is_not_looked_up():
    show, listing = Shown(), Listing()
    authorize = looking(show, listing, scope=OneApp("Notes"))
    await authorize("Read", "computer.app(1).read()")
    assert show.calls == [] and listing.codes == [] and authorize.not_in_front() is None


async def test_in_background_mode_a_number_is_not_looked_up():
    listing = Listing()
    authorize = looking(None, listing)
    assert await authorize("Read", "computer.app(1).read()") is None
    assert listing.codes == [] and authorize.not_in_front() is None


@pytest.mark.parametrize("bound", ["0", "'Notes'"])
@pytest.mark.parametrize("held", ["pause", "pause and resume", "stop", "new instruction"])
async def test_held_while_the_app_is_looked_up_nothing_more_is_brought_forward_and_the_step_does_not_run(bound, held):
    show, asked, answer = Shown(False), asyncio.Event(), asyncio.Event()

    async def look(code):
        asked.set()
        await answer.wait()
        return Reply(True, APPS)

    authorize = looking(show, look)
    step = asyncio.create_task(authorize("Read", f"computer.app({bound}).read()"))
    await asyncio.wait_for(asked.wait(), 2)
    before = list(show.calls)
    if held == "new instruction":
        authorize._confirmations.withdraw()
    elif held == "stop":
        authorize._arbiter.signal(Signal("button", Action.STOP, 1, "Stopped"))
    else:
        authorize.paused(by_your_input=False)
        authorize._arbiter.signal(pause_signal())
        if held == "pause and resume":
            authorize._arbiter.signal(Signal("button", Action.RESUME, 1, "Resumed"))
    answer.set()
    try:
        assert await asyncio.wait_for(step, 2) is not None
    except asyncio.CancelledError:
        assert held == "stop"
    assert show.calls == before and authorize.not_in_front() is None


@pytest.mark.parametrize("ends", (the_task_is_paused_and_resumed_at_once, the_person_speaks, a_new_instruction_comes))
@pytest.mark.parametrize("bound", ["0", "'Notes'"])
async def test_the_window_looked_up_is_not_brought_forward_either_once_the_task_was_interrupted(bound, ends):
    """The second try, with the titles just listed, is told as the first one is."""
    trying, told = threading.Event(), []

    def show(name, titles, wanted):
        if titles:
            before = wanted()
            trying.set()
            until = time.monotonic() + 2
            while wanted() and time.monotonic() < until:
                time.sleep(0.01)
            told.append((before, wanted()))
        return False

    authorize = looking(show, Listing())
    step = asyncio.create_task(authorize("Read", f"computer.app({bound}).read()"))
    assert await asyncio.to_thread(trying.wait, 5)
    ends(authorize)
    assert await step is not None  # never sent
    assert told == [(True, False)] and authorize.not_in_front() is None


class ShownByTitle(Shown):
    """As on Windows for an app whose program has another name: found only by a window's title."""

    def __call__(self, name, titles=(), wanted=lambda: True):
        super().__call__(name, titles, wanted)
        return self.answer and bool(titles)


@pytest.mark.parametrize("bound", ["Notes", "notes"])
async def test_an_app_bound_by_a_name_never_listed_is_looked_up_only_when_it_stayed_behind(bound):
    show, listing = ShownByTitle(), Listing()
    authorize = looking(show, listing)
    for _ in range(2):
        assert await authorize("Read", f"computer.app({bound!r}).read()") is None
        assert authorize.not_in_front() is None
    assert show.calls == [(bound, ()), ("Notes", ("Shopping",))] and len(listing.codes) == 1
    show, listing = Shown(), Listing()
    assert await looking(show, listing)("Read", f"computer.app({bound!r}).read()") is None
    assert len(show.calls) == 1 and listing.codes == []


async def test_an_app_bound_by_a_name_never_listed_that_stays_behind_is_said_not_to_be_in_front():
    authorize = looking(Shown(False), Listing())
    assert await authorize("Read", "computer.app('Notes').read()") is None
    assert "computer.app('Notes') was not brought to the front" in authorize.not_in_front()


@pytest.mark.parametrize("text", [None, "app=0 'Notes' (running) · 0 windows", "app=0 'Notes'", "app=7 'Other' (running) · 1 window 'x'"])
async def test_an_app_bound_by_a_name_that_shows_no_window_is_not_said_to_be_behind(text):
    authorize = looking(Shown(False), Listing(text))
    assert await authorize("Open it", "computer.app('Notes').read()") is None
    assert authorize.not_in_front() is None


async def test_an_app_listed_without_a_window_is_not_said_to_be_behind_when_it_cannot_be_looked_up():
    authorize = looking(Shown(), Listing(None))
    await listed(authorize, "app=0 'Notes' (running) · 0 windows")
    assert await authorize("Read", "computer.app(0).read()") is None
    assert authorize.not_in_front() is None


async def test_what_a_step_that_never_ran_left_is_not_said_with_the_next_steps_result():
    authorize = looking(Shown(False), Listing())
    code = "computer.app(0).read()"
    assert await authorize("Read", code) is None
    assert await authorize("List", "print(computer.list_apps())") is None
    assert authorize.not_in_front("print(computer.list_apps())") is None and authorize.not_in_front() is None
    assert await authorize("Read", code) is None
    assert authorize.not_in_front(code) is not None


async def test_a_plan_is_told_of_every_app_that_stayed_behind_in_its_steps():
    show = Shown(False)
    authorize = looking(show, Listing())
    await listed(authorize)
    for app in (0, 1):
        assert await authorize("Read", f"computer.app({app}).read()") is None
    said = authorize.not_in_front()
    assert "computer.app(0) was not" in said and "computer.app(1) was not" in said
    assert authorize.not_in_front() is None


async def test_only_the_shared_app_is_brought_forward_or_looked_up_in_private_mode():
    show, listing = Shown(False), Listing()
    authorize = looking(show, listing, scope=OneApp("TextEdit"))
    await authorize("Read", "computer.app('Notes').read()")
    assert show.calls == [] and listing.codes == [] and authorize.not_in_front() is None
