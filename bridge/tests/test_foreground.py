import pytest

from openskydive_bridge import foreground
from openskydive_bridge.foreground import MacForeground, desktop_foreground


def test_off_macos_nothing_is_brought_back(monkeypatch):
    monkeypatch.setattr(foreground.sys, "platform", "linux")
    assert desktop_foreground() is None


def test_the_front_app_is_read_from_launch_services(monkeypatch):
    answers = {("front",): "ASN:0x0-0x1a01a:\n",
               ("info", "-only", "pid", "-only", "bundleid", "ASN:0x0-0x1a01a:"):
                   '"pid"=4242\n"CFBundleIdentifier"="com.apple.Notes"\n'}
    monkeypatch.setattr(foreground, "_lsappinfo", lambda *args: answers[args])
    assert MacForeground().front() == 4242


def test_openskydives_own_bar_in_front_is_not_an_app_to_type_into_or_bring_back(monkeypatch):
    answers = {("front",): "ASN:0x0-0x1b01b:\n",
               ("info", "-only", "pid", "-only", "bundleid", "ASN:0x0-0x1b01b:"):
                   f'"pid"=5151\n"CFBundleIdentifier"="{foreground.OWN_BUNDLE_ID}"\n'}
    monkeypatch.setattr(foreground, "_lsappinfo", lambda *args: answers[args])
    assert MacForeground().front() is None


@pytest.mark.parametrize("front", ["", "\n"])
def test_no_front_app_is_none(monkeypatch, front):
    monkeypatch.setattr(foreground, "_lsappinfo", lambda *args: front)
    assert MacForeground().front() is None


def test_an_app_whose_pid_cannot_be_read_is_none_as_before(monkeypatch):
    answers = {("front",): "ASN:0x0-0x1c01c:\n",
               ("info", "-only", "pid", "-only", "bundleid", "ASN:0x0-0x1c01c:"): '"CFBundleIdentifier"="x.y"\n'}
    monkeypatch.setattr(foreground, "_lsappinfo", lambda *args: answers[args])
    assert MacForeground().front() is None


@pytest.mark.skipif(foreground.sys.platform != "darwin", reason="Launch Services is macOS only")
def test_the_real_front_app_reads_the_same_as_the_three_call_way():
    asn = foreground._lsappinfo("front").strip()
    pid = foreground._value(foreground._PID.search(foreground._lsappinfo("info", "-only", "pid", asn)))
    bundle = foreground._value(foreground._BUNDLE_ID.search(foreground._lsappinfo("info", "-only", "bundleid", asn)))
    before = None if not pid or bundle == foreground.OWN_BUNDLE_ID else int(pid)
    assert MacForeground().front() == before


def test_an_app_is_brought_back_by_its_bundle(monkeypatch):
    answers = {("find", "pid=4242"): "ASN:0x0-0x1a01a-\"Notes\":\n",
               ("info", "-only", "bundlepath", 'ASN:0x0-0x1a01a-"Notes":'): '"LSBundlePath"="/System/Applications/Notes.app"\n'}
    monkeypatch.setattr(foreground, "_lsappinfo", lambda *args: answers[args])
    brought = []
    monkeypatch.setattr(foreground.mac_activation, "bring_back", brought.append)
    assert MacForeground().bring_back(4242)
    assert brought == ["/System/Applications/Notes.app"]


def test_an_app_that_has_quit_is_not_brought_back(monkeypatch):
    monkeypatch.setattr(foreground, "_lsappinfo", lambda *args: "")
    assert not MacForeground().bring_back(4242)


def test_the_name_of_an_app_is_read_from_launch_services(monkeypatch):
    answers = {("find", "pid=4242"): "ASN:0x0-0x1a01a:\n",
               ("info", "-only", "name", "ASN:0x0-0x1a01a:"): '"LSDisplayName"="Notes"\n'}
    monkeypatch.setattr(foreground, "_lsappinfo", lambda *args: answers[args])
    assert MacForeground().name(4242) == "Notes"


def test_an_app_that_has_quit_has_no_name(monkeypatch):
    monkeypatch.setattr(foreground, "_lsappinfo", lambda *args: "")
    assert MacForeground().name(4242) is None


# --- Windows: the app in front, read through user32 (R5) ---------------------------------------------------------
# A faked ctypes layer: these run on every OS. Not yet run against a real Windows desktop.


class User32:
    """user32's two calls as ctypes makes them: the foreground window, and the process that owns a window."""

    def __init__(self, window=0x1A2B, pids=None, fails=None):
        self.window, self.fails = window, fails
        self.pids = {0x1A2B: 4242} if pids is None else pids
        self.asked = []

    def GetForegroundWindow(self):  # noqa: N802 - user32's own name
        if self.fails:
            raise self.fails
        return self.window

    def GetWindowThreadProcessId(self, window, pid):  # noqa: N802
        self.asked.append(window)
        pid._obj.value = self.pids.get(window, 0)  # what byref() points at, written as the API does
        return 77  # the thread id, not used


def test_on_windows_the_front_app_is_the_process_of_the_foreground_window():
    from openskydive_bridge.foreground import WindowsFront

    user32 = User32()
    assert WindowsFront(user32).front() == 4242 and user32.asked == [0x1A2B]


@pytest.mark.parametrize("user32", [User32(window=0), User32(window=None), User32(pids={}), User32(fails=OSError(5)),
                                    User32(fails=ValueError("x"))], ids=["no-window", "null", "no-pid", "os", "value"])
def test_on_windows_no_foreground_window_or_a_failing_call_is_none(user32):
    from openskydive_bridge.foreground import WindowsFront

    assert WindowsFront(user32).front() is None


def test_the_reader_watch_and_click_uses_is_offered_on_macos_windows_and_linux_x11(monkeypatch):
    from openskydive_bridge.foreground import X11Front, front_reader

    monkeypatch.delenv("DISPLAY", raising=False)
    assert front_reader("win32", user32=User32())() == 4242
    assert front_reader("darwin").__self__.__class__ is MacForeground
    assert front_reader("linux") is None and front_reader("linux", user32=User32()) is None  # no X display
    reader = front_reader("linux", display=_x11(WM_CLIENT_MACHINE=None))
    assert reader() == 4242 and reader.__self__.__class__ is X11Front
    assert front_reader("freebsd") is None


def test_off_windows_the_windows_reader_imports_and_loads_nothing(monkeypatch):
    import ctypes

    from openskydive_bridge.foreground import front_reader

    monkeypatch.delattr(ctypes, "WinDLL", raising=False)  # as on macOS and Linux
    assert front_reader("win32") is None


def test_on_windows_nothing_is_brought_back_by_the_bridge(monkeypatch):
    monkeypatch.setattr(foreground.sys, "platform", "win32")
    assert desktop_foreground() is None  # only read for watch_and_click; the Authorizer's keys rule is unchanged


# --- Linux on X11: the app in front, read from the window manager's _NET_ACTIVE_WINDOW -----------------------------
# A faked X display: these run on every OS. Not yet run against a real X server.

ACTIVE = 0x3C00007


class FakeX:
    """``x11.Display``'s reads: the root window's and each window's properties, as the X server would give them."""

    root = 0x1E3

    def __init__(self, props=None, supported=True, fails=None):
        self.props = {
            (self.root, "_NET_ACTIVE_WINDOW"): [ACTIVE],
            (ACTIVE, "_NET_WM_PID"): [4242],
            (ACTIVE, "WM_CLIENT_MACHINE"): "desk",
        } if props is None else props
        if supported:
            self.props.setdefault((self.root, "_NET_SUPPORTED"), [self.atom("_NET_WM_PID"),
                                                                  self.atom("_NET_ACTIVE_WINDOW")])
        self.fails, self.closed = fails, False

    @staticmethod
    def atom(name):
        return {"_NET_ACTIVE_WINDOW": 330, "_NET_WM_PID": 331, "_NET_SUPPORTED": 332}.get(name, 0)

    def cardinals(self, window, name):
        if self.fails and name in self.fails:
            raise self.fails[name]
        found = self.props.get((window, name))
        return None if found is None or isinstance(found, str) else list(found)

    def text(self, window, name):
        if self.fails and name in self.fails:
            raise self.fails[name]
        found = self.props.get((window, name))
        return found if isinstance(found, str) else None

    def close(self):
        self.closed = True


    def texts(self, window, name):
        found = self.text(window, name)
        return found.split("\0") if found else []


def _x11(**changes):
    display = FakeX()
    for key, value in changes.items():
        window, name = (FakeX.root, key) if key.startswith("_NET_ACTIVE") else (ACTIVE, key)
        if value is None:
            display.props.pop((window, name), None)
        else:
            display.props[(window, name)] = value
    return display


def test_on_x11_the_front_app_is_the_process_of_the_active_window():
    from openskydive_bridge.foreground import X11Front

    assert X11Front(FakeX(), host="desk").front() == 4242
    assert X11Front(FakeX(), host="desk.example.org").front() == 4242  # the short name is compared
    assert X11Front(_x11(WM_CLIENT_MACHINE=None), host="desk").front() == 4242  # not set: this machine's


def test_on_x11_each_open_window_is_told_with_its_process_title_and_class():
    from openskydive_bridge.foreground import X11Front

    display = _x11(_NET_WM_NAME="Shop - Browser", WM_CLASS="browser\0Browser")
    display.props |= {(FakeX.root, "_NET_CLIENT_LIST"): [ACTIVE, 7, 8], (7, "WM_NAME"): "no process", (8, "_NET_WM_PID"): [9]}
    assert X11Front(display, host="desk").windows() == [(4242, ("Shop - Browser", "browser", "Browser")), (9, ("",))]
    for broken in (FakeX(), FakeX(fails={"_NET_CLIENT_LIST": OSError("refused")})):
        assert X11Front(broken, host="desk").windows() == []


@pytest.mark.parametrize("display", [
    _x11(_NET_ACTIVE_WINDOW=None),  # nothing active, or the window manager does not say
    _x11(_NET_ACTIVE_WINDOW=[0]),
    _x11(_NET_ACTIVE_WINDOW=[]),
    _x11(_NET_WM_PID=None),  # the app does not set its pid
    _x11(_NET_WM_PID=[0]),
    _x11(_NET_WM_PID=[2 ** 32 - 1]),
    _x11(WM_CLIENT_MACHINE="other-host"),  # an app of another machine shown here: its pid is not one of ours
    FakeX(fails={"_NET_ACTIVE_WINDOW": OSError("refused")}),
    FakeX(fails={"_NET_WM_PID": OSError("the window closed")}),
    FakeX(fails={"WM_CLIENT_MACHINE": ValueError("x")}),
], ids=["no-active", "active-0", "active-empty", "no-pid", "pid-0", "pid-huge", "other-machine", "refused",
        "closed", "value"])
def test_on_x11_what_cannot_be_told_is_none_never_a_guess(display):
    from openskydive_bridge.foreground import X11Front

    assert X11Front(display, host="desk").front() is None


def test_on_x11_a_window_manager_that_does_not_name_the_active_window_offers_no_reader():
    from openskydive_bridge.foreground import front_reader

    display = FakeX(props={(FakeX.root, "_NET_SUPPORTED"): [331]})
    assert front_reader("linux", display=display) is None and display.closed
    display = FakeX(fails={"_NET_SUPPORTED": OSError("refused")})
    assert front_reader("linux", display=display) is None and display.closed


@pytest.mark.parametrize("env", [
    {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"},  # XWayland: X clients see only X clients
    {"DISPLAY": ":0", "XDG_SESSION_TYPE": "wayland"},
    {"DISPLAY": ":0", "XDG_SESSION_TYPE": "Wayland"},
    {},
    {"DISPLAY": ""},
], ids=["wayland-display", "session-type", "session-type-case", "no-display", "empty-display"])
def test_on_linux_only_an_x11_session_is_read(env):
    from openskydive_bridge import x11

    assert x11.session_problem(env) is not None


def test_an_x11_session_is_read():
    from openskydive_bridge import x11

    assert x11.session_problem({"DISPLAY": ":99", "XDG_SESSION_TYPE": "x11"}) is None


def test_on_wayland_no_x_display_is_opened(monkeypatch):
    from openskydive_bridge import x11

    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    opened = []
    monkeypatch.setattr(x11, "Display", lambda *a: opened.append(a))
    assert x11.open_display() is None and opened == []


# lsappinfo on macOS 27.0 (26A425) prints a record for -only queries, never "key"="value" lines.
def _record_27(name: str, asn: str, bundle_id: str, path: str, pid: int | None) -> str:
    quoted = lambda value: f'"{value}"' if value else "[ NULL ] "
    pid_line = f"    pid = {pid} " if pid is not None else " "
    return (f"{quoted(name)} {asn} (in front) \n    bundleID={quoted(bundle_id)}\n    bundle path={quoted(path)}\n"
            f"    executable path=[ NULL ] \n{pid_line}!cgsConnection !signalled type=[ NULL ]  flavor=[ NULL ]  "
            "Version=[ NULL ]  Arch=!!none \n")


@pytest.mark.parametrize(("pid", "bundle_id"), [(64569, "com.apple.calculator"), (49021, "com.apple.systempreferences")])
def test_the_front_app_is_read_from_the_macos_27_record(monkeypatch, pid, bundle_id):
    answers = {("front",): "ASN:0x0-0xcbecbe:\n",
               ("info", "-only", "pid", "-only", "bundleid", "ASN:0x0-0xcbecbe:"):
                   _record_27("", "ASN:0x0-0xcbecbe:", bundle_id, "", pid)}
    monkeypatch.setattr(foreground, "_lsappinfo", lambda *args: answers[args])
    assert MacForeground().front() == pid


def test_openskydives_own_bar_in_front_is_skipped_in_the_macos_27_record(monkeypatch):
    answers = {("front",): "ASN:0x0-0x1b01b:\n",
               ("info", "-only", "pid", "-only", "bundleid", "ASN:0x0-0x1b01b:"):
                   _record_27("", "ASN:0x0-0x1b01b:", foreground.OWN_BUNDLE_ID, "", 5151)}
    monkeypatch.setattr(foreground, "_lsappinfo", lambda *args: answers[args])
    assert MacForeground().front() is None


def test_a_macos_27_record_without_a_pid_is_none(monkeypatch):
    answers = {("front",): "ASN:0x0-0xb96b96:\n",
               ("info", "-only", "pid", "-only", "bundleid", "ASN:0x0-0xb96b96:"):
                   _record_27("", "ASN:0x0-0xb96b96:", "", "", None)}
    monkeypatch.setattr(foreground, "_lsappinfo", lambda *args: answers[args])
    assert MacForeground().front() is None


@pytest.mark.parametrize(("name", "path"), [("Calculator", "/System/Applications/Calculator.app"),
                                            ("System Settings", "/System/Applications/System Settings.app")])
def test_name_and_bundle_path_are_read_from_the_macos_27_record(monkeypatch, name, path):
    asn = f'ASN:0x0-0xcbecbe-"{name}":'
    answers = {("find", "pid=64569"): asn + "\n",
               ("info", "-only", "name", asn): _record_27(name, "ASN:0x0-0xcbecbe:", "", "", None),
               ("info", "-only", "bundlepath", asn): _record_27("", "ASN:0x0-0xcbecbe:", "", path, None)}
    monkeypatch.setattr(foreground, "_lsappinfo", lambda *args: answers[args])
    brought = []
    monkeypatch.setattr(foreground.mac_activation, "bring_back", brought.append)
    assert MacForeground().name(64569) == name
    assert MacForeground().bring_back(64569) is True
    assert brought == [path]


@pytest.mark.skipif(foreground.sys.platform != "darwin", reason="Launch Services is macOS only")
def test_the_real_front_app_is_read_on_this_mac():
    assert MacForeground().front() is not None


class Program:
    """kernel32's calls that name a process's program file."""

    def __init__(self, path):
        self.path = path

    def OpenProcess(self, access, inherit, pid):  # noqa: N802
        return 1

    def QueryFullProcessImageNameW(self, process, flags, path, size):  # noqa: N802
        path.value = self.path
        return True

    def CloseHandle(self, process):  # noqa: N802
        pass


@pytest.mark.parametrize(("path", "options", "expected"), [
    ("C:\\Program Files\\openSkydive\\openskydive.exe", {}, True),
    ("C:\\Word\\winword.exe", {}, False),
    ("C:\\openskydive.exe", {"window": 0}, False),
    ("C:\\openskydive.exe", {"fails": OSError(5)}, False),
])
def test_on_windows_the_bar_is_known_by_its_program(path, options, expected):
    assert foreground.WindowsBarInFront(User32(**options), Program(path))() is expected


@pytest.mark.parametrize("missing", ["_user32", "_kernel32"])
def test_nothing_tells_where_a_windows_library_is_missing(monkeypatch, missing):
    monkeypatch.setattr(foreground, "_user32", object)
    monkeypatch.setattr(foreground, "_kernel32", object)
    monkeypatch.setattr(foreground, missing, lambda: None)
    assert foreground.bar_in_front_reader(lambda: 1, "win32") is None


@pytest.mark.parametrize(("own", "expected"), [(4242, True), (7, False)])
def test_on_x11_the_bar_is_known_by_the_apps_process(monkeypatch, own, expected):
    monkeypatch.setattr(foreground, "front_reader", lambda system: foreground.X11Front(_x11(), host="desk").front)
    assert foreground.bar_in_front_reader(lambda: own, "linux")() is expected


def test_nothing_tells_on_wayland_without_the_apps_process_or_on_a_mac(monkeypatch):
    monkeypatch.setattr(foreground, "front_reader", lambda system: None)
    assert foreground.bar_in_front_reader(lambda: 4242, "linux") is None
    monkeypatch.setattr(foreground, "front_reader", lambda system: lambda: 4242)
    assert foreground.bar_in_front_reader(lambda: None, "linux") is None
    assert foreground.bar_in_front_reader(lambda: 4242, "darwin") is None


@pytest.mark.parametrize("name,window,expected", [
    ("chrome", 0x1A2B, ("chrome", "4242:6699")), ("chrome", 12, None), ("openSkydive", 0x1A2B, None),
    ("", 0x1A2B, None), ("chrome", 0, None)])
def test_shortcut_reads_the_same_window_before_and_after_the_executable_name(monkeypatch, name, window, expected):
    user = User32(pids={0x1A2B: 4242, 12: 4242})

    def program(show, handle):
        assert handle == 0x1A2B
        user.window = window
        return name

    monkeypatch.setattr(foreground, "_user32", lambda: user)
    monkeypatch.setattr(foreground, "_kernel32", object)
    monkeypatch.setattr(foreground, "_declare_show", lambda user, kernel: None)
    monkeypatch.setattr(foreground.WindowsShow, "_program", program)
    assert foreground.shortcut_window() == expected


@pytest.mark.parametrize("library", ["_user32", "_kernel32"])
def test_shortcut_reads_nothing_without_both_windows_libraries(monkeypatch, library):
    monkeypatch.setattr(foreground, "_user32", object)
    monkeypatch.setattr(foreground, "_kernel32", object)
    monkeypatch.setattr(foreground, library, lambda: None)
    assert foreground.shortcut_window() is None


class Desk:
    """user32 for ``title_in_front``: windows front-most first, as (handle, title, program, extended style, minimized)."""

    def __init__(self, front, windows):
        self.front, self.windows = front, {one[0]: one for one in windows}

    def GetForegroundWindow(self):
        return self.front

    def GetWindowLongW(self, window, which):
        return self.windows[window][3]

    def GetWindowTextLengthW(self, window):
        return len(self.windows[window][1])

    def GetWindowTextW(self, window, text, length):
        text.value = self.windows[window][1]
        return len(text.value)

    def IsIconic(self, window):
        return self.windows[window][4]


BAR, TOPMOST = (9, "openSkydive", foreground.OWN_PROGRAM, 8, False), (5, "Clock", "clock", 8, False)
LETTER, NOTES, SMALL = (1, "Letter", "editor", 0, False), (2, "Notes", "notepad", 0, False), (3, "Mail", "mail", 0, True)


@pytest.mark.parametrize("front, order, title", [
    (1, [LETTER, NOTES], "Letter"),
    (2, [TOPMOST, NOTES, LETTER], "Notes"),
    (9, [BAR, TOPMOST, LETTER, NOTES], "Letter"),  # typing in openSkydive's bar: the window behind it
    (9, [BAR, SMALL, NOTES], "Notes"),
    (5, [TOPMOST, LETTER], "Clock"),
    (9, [BAR, SMALL], None),
    (77, [LETTER], None),  # a window that is no app's, such as a warning of Windows
])
def test_the_title_of_the_window_the_person_used_last(monkeypatch, front, order, title):
    monkeypatch.setattr(foreground, "is_cloaked", lambda window: False)
    show = foreground.WindowsShow(Desk(front, order), object(), lambda: [(one[0], one[1], one[2]) for one in order])
    assert show.title_in_front() == title
