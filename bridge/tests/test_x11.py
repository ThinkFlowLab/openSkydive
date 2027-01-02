"""x11.Display over a faked libX11: the property reads as XGetWindowProperty hands them back (format 32 as C longs,
8 as bytes), freeing what it returned, and an X error that the error handler counted. These run on every OS; not yet
run against a real X server."""

import ctypes
import math
import time

import pytest

from openskydive_bridge import x11

ROOT, WINDOW = 0x1E3, 0x3C00007
ATOMS = {b"_NET_ACTIVE_WINDOW": 330, b"_NET_WM_PID": 331, b"WM_CLIENT_MACHINE": 36, b"CARDINAL": 6, b"STRING": 31}


class FakeLib:
    """libX11's calls the Display makes, writing through byref() as Xlib does."""

    def __init__(self, props=None, refuse=(), opens=True):
        # (window, atom) -> (type atom, format, items)
        self.props = props if props is not None else {
            (ROOT, 330): (33, 32, [WINDOW]),
            (WINDOW, 331): (6, 32, [4242]),
            (WINDOW, 36): (31, 8, b"desk\0"),
        }
        self.refuse, self.opens = set(refuse), opens
        self.kept, self.freed, self.closed, self.handler = [], [], [], None

    def XInitThreads(self):  # noqa: N802 - libX11's own names
        return 1

    def XSetErrorHandler(self, handler):  # noqa: N802
        self.handler = handler
        return None

    def XOpenDisplay(self, name):  # noqa: N802
        return 0xD15 if self.opens else None

    def XDefaultRootWindow(self, display):  # noqa: N802
        return ROOT

    def XInternAtom(self, display, name, only_if_exists):  # noqa: N802
        assert only_if_exists == 1
        return ATOMS.get(name, 0)

    def XGetWindowProperty(self, display, window, atom, offset, length, delete, kind, actual, fmt, count,  # noqa: N802
                           after, data):
        if (window, atom) in self.refuse:
            self.handler(display, None)  # BadWindow: the server's error goes to the handler, the call returns
            return 0
        found = self.props.get((window, atom))
        if found is None:
            actual._obj.value = 0
            fmt._obj.value = 0
            count._obj.value = 0
            data._obj.value = None
            return 0
        kind_atom, form, items = found
        if form == 32:
            buffer = (ctypes.c_long * len(items))(*items)
        else:
            buffer = ctypes.create_string_buffer(bytes(items), len(items))
        self.kept.append(buffer)
        actual._obj.value, fmt._obj.value, count._obj.value = kind_atom, form, len(items)
        after._obj.value = 0
        data._obj.value = ctypes.addressof(buffer)
        return 0

    def XFree(self, data):  # noqa: N802
        self.freed.append(data.value)
        return 1

    def XCloseDisplay(self, display):  # noqa: N802
        self.closed.append(display)
        return 0


def test_properties_are_read_as_libx11_gives_them_and_freed():
    lib = FakeLib()
    display = x11.Display(lib)
    assert display.root == ROOT and lib.handler is x11._count_error
    assert display.cardinals(ROOT, "_NET_ACTIVE_WINDOW") == [WINDOW]
    assert display.cardinals(WINDOW, "_NET_WM_PID") == [4242]
    assert display.text(WINDOW, "WM_CLIENT_MACHINE") == "desk"
    assert len(lib.freed) == 3 and None not in lib.freed


def test_a_missing_property_or_atom_is_none_and_the_wrong_format_too():
    lib = FakeLib()
    display = x11.Display(lib)
    assert display.cardinals(ROOT, "_NET_WM_PID") is None  # the root has no pid
    assert display.cardinals(WINDOW, "_NOT_AN_ATOM") is None  # no such atom: no window has it
    assert display.text(WINDOW, "_NET_WM_PID") is None  # a number is not text
    assert display.cardinals(WINDOW, "WM_CLIENT_MACHINE") is None


def test_an_x_error_on_a_closed_window_raises_rather_than_ending_the_process():
    lib = FakeLib(refuse={(WINDOW, 331)})
    display = x11.Display(lib)
    with pytest.raises(x11.X11Error):
        display.cardinals(WINDOW, "_NET_WM_PID")
    assert display.cardinals(ROOT, "_NET_ACTIVE_WINDOW") == [WINDOW]  # the next read is not blamed for it


def test_no_display_raises_and_closing_twice_is_safe():
    with pytest.raises(x11.X11Error):
        x11.Display(FakeLib(opens=False))
    lib = FakeLib()
    display = x11.Display(lib)
    display.close()
    display.close()
    assert lib.closed == [0xD15]


def test_open_display_gives_none_where_the_library_or_display_is_missing(monkeypatch):
    monkeypatch.setenv("DISPLAY", ":99")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    assert x11.open_display(FakeLib(opens=False)) is None
    assert isinstance(x11.open_display(FakeLib()), x11.Display)


class FakeLibWithExit(FakeLib):
    """libX11 1.7 and later: an exit handler per connection; a lost connection calls both handlers, then returns."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.io_handler = self.exit_handler = None
        self.dead = False

    def XSetIOErrorHandler(self, handler):  # noqa: N802
        self.io_handler = handler

    def XSetIOExitHandler(self, display, handler, data):  # noqa: N802
        self.exit_handler = handler

    def XGetWindowProperty(self, display, *args):  # noqa: N802
        if self.dead:
            self.io_handler(display)
            self.exit_handler(display, None)
            return 1  # BadRequest-ish: whatever it returns, the connection is gone
        return super().XGetWindowProperty(display, *args)


def test_a_lost_x_server_raises_on_every_read_and_does_not_end_the_process():
    lib = FakeLibWithExit()
    display = x11.Display(lib)
    assert lib.io_handler is x11._lost_connection and lib.exit_handler is x11._stay
    assert display.cardinals(ROOT, "_NET_ACTIVE_WINDOW") == [WINDOW]
    lib.dead = True
    with pytest.raises(x11.X11Error):
        display.cardinals(ROOT, "_NET_ACTIVE_WINDOW")
    lib.dead = False  # even were the fake to answer again, the connection stays lost
    with pytest.raises(x11.X11Error):
        display.cardinals(ROOT, "_NET_ACTIVE_WINDOW")
    display.close()
    assert lib.closed == []  # Xlib cannot close a lost connection cleanly
    x11._lost.discard(0xD15)


class Switch(FakeLib):
    def __init__(self) -> None:
        super().__init__()
        self.masks: list[int] = []

    def XSelectInput(self, display: int, window: int, mask: int) -> int:
        assert window == ROOT
        self.masks.append(mask)
        return 1

    def XPending(self, display: int) -> int:
        return 0

    def XConnectionNumber(self, display: int) -> int:
        return 27

    def XSync(self, display: int, discard: int) -> int:
        assert discard
        return 1


@pytest.mark.parametrize("changed", ["before", "after", "unrelated", "gap", "timeout", "lost"])
def test_active_window_notifications(monkeypatch, changed: str) -> None:
    lib = Switch()
    calls = []

    def wait(read, write, errors, remaining):
        calls.append(read)
        # While a coarse clock has not ticked, (now + 0.2) - now can round to one float step above 0.2.
        assert read == [27] and 0 < remaining <= 0.2 + math.ulp(time.monotonic() + 0.2)
        if changed == "lost":
            raise x11.X11Error("lost display")
        if changed == "timeout":
            return [], [], []
        if changed == "gap":
            lib.props[ROOT, 330] = (33, 32, [0])
        if changed == "after" or len(calls) == 2:
            lib.props[ROOT, 330] = (33, 32, [88])
        return read, [], []

    monkeypatch.setattr(x11.select, "select", wait)
    display = x11.Display(lib)
    if changed == "before":
        lib.props[ROOT, 330] = (33, 32, [31])
    if changed == "lost":
        with pytest.raises(x11.X11Error):
            display.wait_for_switch(WINDOW, 0.2)
    else:
        assert display.wait_for_switch(WINDOW, 0.2) == (changed != "timeout")
    assert len(calls) == {"before": 0, "unrelated": 2, "gap": 2}.get(changed, 1)
    assert lib.masks == [1 << 22, 0]


@pytest.mark.parametrize("times", [(0.0, 0.2, 0.3), (0.0, 0.1, 0.2)])
def test_focus_change_expires_at_the_deadline(monkeypatch: pytest.MonkeyPatch, times: tuple[float, ...]) -> None:
    lib = Switch()
    timestamps = iter(times)
    display = x11.Display(lib)
    monkeypatch.setattr(x11.time, "monotonic", lambda: next(timestamps))
    monkeypatch.setattr(x11.select, "select", lambda *args: pytest.fail("wait began after the deadline"))
    assert not display.wait_for_switch(WINDOW, 0.2)
    assert bool(lib.freed) == (times[1] < 0.2)


def test_first_focus_can_arrive_after_the_window_manager_starts(monkeypatch: pytest.MonkeyPatch) -> None:
    lib = Switch()
    del lib.props[ROOT, 330]
    display = x11.Display(lib)

    def publish(read, write, errors, remaining):
        lib.props[ROOT, 330] = (33, 32, [88])
        return read, [], []

    monkeypatch.setattr(x11.select, "select", publish)
    assert display.wait_for_switch(0, 0.2)
    assert lib.masks == [1 << 22, 0]


@pytest.mark.parametrize("problem", ["", "no atom", "not sent", "lost"])
def test_a_request_goes_to_the_window_manager_through_the_root_window(monkeypatch, problem):
    lib, sent = FakeLib(), []

    def send(display, window, propagate, mask, event):
        message = event._obj.message
        sent.append((display, window, propagate, mask, message.kind, message.window, message.message, message.format, list(message.values)))
        return int(problem != "not sent")

    synced = []
    lib.XSendEvent, lib.XSync = send, lambda display, discard: synced.append(discard)
    display = x11.Display(lib)
    if problem == "lost":
        display.atom("_NET_WM_PID")
        monkeypatch.setattr(x11, "lost", lambda display: True)
    if problem:
        with pytest.raises(x11.X11Error):
            display.ask(WINDOW, "_NET_WM_STATE" if problem == "no atom" else "_NET_WM_PID", (1, 7))
    else:
        display.ask(WINDOW, "_NET_WM_PID", (1, 7))
        assert synced == [0]
    expected = (0xD15, ROOT, 0, 0x180000, 33, WINDOW, 331, 32, [1, 7, 0, 0, 0])
    assert sent == ([] if problem in ("no atom", "lost") else [expected])
