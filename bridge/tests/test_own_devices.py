"""You press a key, click or turn the wheel while the agent's own step is under way, on X11: your devices are told from
the synthetic ones the driver's input comes from (``x11.OwnDevices``), and one press pauses.

libX11, libXi and libXext are faked at the C level, with the server's own behaviour for the times it keeps; the real
server is checked separately. The session tests run the real Session, arbiter and HandsOff with simulated time.
"""

import asyncio
import ctypes
from types import SimpleNamespace

import pytest

from openskydive_bridge import __main__ as bridge_main, desk_input, session, x11
from openskydive_bridge.hands_off import GRACE, POINTER_EVERY, HandsOff
from openskydive_bridge.session import WATCH_EVERY

from .test_pointer_motion import CLICK, DRAG, REASON, _SimulatedLoop
from .test_session import Overlay, Scripted

SENT_MOUSE, SENT_KEYS, MOUSE, KEYS, KEYS_2 = 4, 5, 6, 7, 8


class Server:
    """An X server with its two synthetic devices, a mouse with a wheel, and two keyboards."""

    def __init__(self):
        self.now, self.kept, self.freed, self.closed = 1000.0, [], [], []
        self.used = dict.fromkeys((2, 3, SENT_MOUSE, SENT_KEYS, MOUSE, KEYS, KEYS_2), 900.0)
        self.names = {2: b"Virtual core pointer", 3: b"Virtual core keyboard", SENT_MOUSE: b"Virtual core XTEST pointer",
                      SENT_KEYS: b"Virtual core XTEST keyboard", MOUSE: b"A mouse", KEYS: b"A keyboard",
                      KEYS_2: b"Another keyboard"}
        self.down, self.wheel, self.counters, self.slow = {MOUSE: set(), SENT_MOUSE: set()}, 0.0, True, 0.0
        self.on_list, self.off = lambda: None, set()
        self.handler = None

    def clock(self):
        return self.now

    def use(self, *devices):
        for device in devices:
            self.used[device] = self.now

    def keep_screen_on(self):
        self.use(*(device for device in self.used if device not in self.off))

    def reader(self):
        return x11.OwnDevices(self, self, self, clock=self.clock)

    def looks(self, reader, seconds=1.0):
        found = []
        for _ in range(round(seconds / POINTER_EVERY)):
            self.now += POINTER_EVERY
            found.append(reader.last())
        return [at for at in found if at is not None]

    # libX11
    def XInitThreads(self):  # noqa: N802
        return 1

    def XSetErrorHandler(self, handler):  # noqa: N802
        self.handler = handler

    def XOpenDisplay(self, name):  # noqa: N802
        return 0xD15

    def XCloseDisplay(self, display):  # noqa: N802
        self.closed.append(display)

    def XQueryExtension(self, display, name, opcode, event, error):  # noqa: N802
        return 1

    # libXi
    def XIQueryVersion(self, display, major, minor):  # noqa: N802
        return 0

    def XIQueryDevice(self, display, which, count):  # noqa: N802
        assert which == x11.XI_ALL_DEVICES
        infos = []
        for number, name in self.names.items():
            uses = {2: 1, 3: 2, SENT_MOUSE: 3, MOUSE: 3}
            classes = []
            if number in self.down:
                bits = (ctypes.c_ubyte * 2)()
                for button in self.down[number]:
                    bits[button >> 3] |= 1 << (button & 7)
                classes = [x11._ButtonClass(x11.XI_BUTTON_CLASS, number, 9, None, 2, bits),
                           x11._ValuatorClass(x11.XI_VALUATOR_CLASS, number, 0, 0, 0, 0, self.now),  # x: moves alone
                           x11._ValuatorClass(x11.XI_VALUATOR_CLASS, number, 3, 0, 0, 0,
                                              self.wheel if number == MOUSE else 0.0),
                           x11._ScrollClass(x11.XI_SCROLL_CLASS, number, 3, 1, 15.0, 0)]
            pointers = (ctypes.POINTER(x11._AnyClass) * max(1, len(classes)))(
                *(ctypes.cast(ctypes.pointer(c), ctypes.POINTER(x11._AnyClass)) for c in classes))
            infos.append(x11._DeviceInfo(number, name, uses.get(number, 4), 2, number not in self.off, len(classes),
                                         pointers))
            self.kept += [classes, pointers]
        found = (x11._DeviceInfo * len(infos))(*infos)
        self.kept.append(found)
        count._obj.value = len(infos)
        return ctypes.cast(found, ctypes.POINTER(x11._DeviceInfo))

    def XIFreeDeviceInfo(self, found):  # noqa: N802
        self.freed.append("devices")

    # libXext
    def XSyncQueryExtension(self, display, event, error):  # noqa: N802
        return 1

    def XSyncInitialize(self, display, major, minor):  # noqa: N802
        return 1

    def XSyncListSystemCounters(self, display, count):  # noqa: N802
        self.on_list()
        names = [b"SERVERTIME", b"IDLETIME"] + [b"DEVICEIDLETIME %d" % n for n in self.used if self.counters]
        found = (x11._SystemCounter * len(names))(*(x11._SystemCounter(name, 100 + i) for i, name in enumerate(names)))
        self.listed = names
        self.kept.append(found)
        count._obj.value = len(names)
        return ctypes.cast(found, ctypes.POINTER(x11._SystemCounter))

    def XSyncFreeSystemCounterList(self, found):  # noqa: N802
        self.freed.append("counters")

    def XSyncQueryCounter(self, display, counter, value):  # noqa: N802
        self.now += self.slow
        device = int(self.listed[counter - 100].split()[1])
        if device not in self.names:
            self.handler(display, None)  # unplugged: BadCounter
            return 0
        value._obj.hi, value._obj.lo = 0, int((self.now - self.used[device]) * 1000)
        return 1


@pytest.fixture
def server():
    return Server()


def test_a_key_on_your_keyboard_counts_once_and_the_drivers_keys_do_not(server):
    reader = server.reader()
    assert server.looks(reader) == []
    for _ in range(20):
        server.use(SENT_KEYS, SENT_MOUSE)
        assert server.looks(reader, POINTER_EVERY) == []
    server.now += 0.02
    at = server.now
    server.use(KEYS, SENT_KEYS)
    assert server.looks(reader) == [pytest.approx(at, abs=0.003)]


def test_a_button_and_the_wheel_count_and_a_knock_of_the_mouse_does_not(server):
    reader = server.reader()
    server.looks(reader)
    server.use(MOUSE)  # it moved: x changes on every look
    assert server.looks(reader) == []
    server.down[MOUSE] = {3}
    assert len(server.looks(reader)) == 1, "the press, once, however long it is held"
    server.down[MOUSE] = set()
    assert server.looks(reader) == []
    server.wheel = 15.0
    assert len(server.looks(reader)) == 1
    server.down[SENT_MOUSE] = {1}
    assert server.looks(reader) == [], "the driver's button"


@pytest.mark.parametrize("off", [(), (KEYS_2,)], ids=["all on", "a keyboard turned off"])
def test_a_program_that_keeps_the_screen_on_is_not_you(server, off):
    server.off = set(off)
    reader = server.reader()
    server.looks(reader)
    for _ in range(10):
        server.keep_screen_on()
        server.now += 0.01
        server.use(SENT_KEYS)  # the agent types on
        assert server.looks(reader, 0.5) == []
    server.keep_screen_on()
    server.now += 0.02
    server.use(KEYS)  # your key in the same look
    assert len(server.looks(reader)) == 1


def test_the_screen_kept_on_between_two_answers_is_not_you(server):
    reader = server.reader()
    server.looks(reader)
    ask = server.XSyncQueryCounter

    def in_the_middle(display, counter, value):
        if server.listed[counter - 100].endswith(b" %d" % KEYS):
            server.XSyncQueryCounter = ask
            server.keep_screen_on()  # the devices before this one have answered already
        return ask(display, counter, value)

    server.XSyncQueryCounter = in_the_middle
    assert server.looks(reader) == []


def test_a_slow_answer_does_not_hide_a_key(server):
    reader = server.reader()
    server.looks(reader)
    server.slow = 0.05
    server.use(KEYS)
    reader.last()
    server.slow = 0.0
    server.now += 0.01
    server.use(KEYS_2)
    assert len(server.looks(reader)) >= 1


def test_what_came_before_it_looks_or_with_a_new_device_does_not_count(server):
    reader = server.reader()
    server.looks(reader)
    server.use(KEYS)
    server.down[MOUSE] = {1}
    reader.forget()
    assert server.looks(reader) == []
    server.names[9], server.used[9] = b"Plugged in now", server.now
    assert server.looks(reader) == []
    server.use(9)
    assert len(server.looks(reader)) == 1
    del server.names[9]  # its counter is still listed: the server refuses it
    server.use(KEYS)
    assert len(server.looks(reader)) == 1
    assert server.freed.count("devices") and server.freed.count("counters")


def test_a_server_that_cannot_tell_them_apart_is_refused_and_its_connection_closed(server):
    server.counters = False
    with pytest.raises(x11.X11Error):
        server.reader()
    assert server.closed == [0xD15]


def test_only_x11_has_this_and_it_listens_to_nothing(monkeypatch):
    def listens(*_):
        raise AssertionError("listened to the devices")

    monkeypatch.setattr(x11, "RawInput", listens)
    monkeypatch.setattr(x11, "OwnDevices", lambda: "reader")
    monkeypatch.setenv("DISPLAY", ":1")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("XDG_SESSION_TYPE", raising=False)
    assert desk_input.own_devices("linux") == "reader"
    assert desk_input.own_devices("darwin") is None and desk_input.own_devices("win32") is None
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    assert desk_input.own_devices("linux") is None
    monkeypatch.delenv("WAYLAND_DISPLAY")

    def refuses():
        raise x11.X11Error("no")

    monkeypatch.setattr(x11, "OwnDevices", refuses)
    assert desk_input.own_devices("linux") is None


# --- In a task -----------------------------------------------------------------------------------------------------


class Pressing:
    """``OwnDevices``, of someone who uses the keyboard at these times."""

    def __init__(self, clock, times=()):
        self.clock, self.times, self.looked = clock, list(times), clock()
        self.reads = 0

    def last(self):
        self.reads += 1
        since, self.looked = self.looked, self.clock()
        return max((t for t in self.times if since < t <= self.looked), default=None)

    def forget(self):
        self.looked = self.clock()


def simulate(presses=(), *, code=CLICK, background=False, ask=False):
    """One long step of the agent's that clicks every 0.2 s from the third second on. Returns when it paused, and why."""
    found = {}

    async def go():
        loop = asyncio.get_running_loop()
        born = loop.time()

        async def run(on_event, authorize):
            await asyncio.sleep(3)
            assert await authorize("Clicking Export", code) is None
            on_event("tool_call", {"name": "computer_use", "arguments": {"title": "t", "code": code}})
            await asyncio.sleep(10)
            on_event("tool_result", {"name": "computer_use", "result": {}})
            return "done"

        def idle():  # the agent's own input, every 0.2 s of its step
            return 100.0 if loop.time() < born + 3.1 else loop.time() % 0.2 + max(0.0, loop.time() - born - 13)

        own = Pressing(loop.time, [born + t for t in presses])
        hands = HandsOff(idle, loop.time, pointer=lambda: (1, 1), own=own)
        overlay = Overlay(Scripted(run), confirm=ask, watch_every=WATCH_EVERY, hands_off=hands)
        await overlay.start(**({"background": True} if background else {}))
        while loop.time() - born < 30 and not overlay.of("paused") and not overlay.of("done"):
            await asyncio.sleep(0.01)
            assert not overlay.of("failed"), overlay.of("failed")
        paused = overlay.of("paused")
        found.update(paused=loop.time() - born if paused else None, reads=own.reads,
                     reason=paused[0].fields["reason"] if paused else None)
        if paused:
            await overlay.send("stop", task="t1")
        await asyncio.sleep(1)

    with asyncio.Runner(loop_factory=_SimulatedLoop) as runner:
        runner.run(go())
    return found


@pytest.mark.parametrize("code", [CLICK, DRAG], ids=["a click", "a drag"])
def test_one_key_of_yours_during_the_agents_own_step_pauses_at_once(code):
    found = simulate([5.0], code=code)
    assert found["reason"] == REASON and 5.0 <= found["paused"] <= 5.2, found


def test_the_agents_own_input_alone_pauses_nothing():
    assert simulate()["paused"] is None


def test_a_background_task_goes_on_while_you_type(monkeypatch):
    monkeypatch.setattr(session, "APP_INPUT_TAKES_OVER", False)  # macOS and Windows: the app's input is its own
    found = simulate([5.0, 6.0], background=True)
    assert found["paused"] is None and found["reads"] == 0


def test_a_background_step_that_uses_your_mouse_and_keyboard_pauses_when_you_type(monkeypatch):
    monkeypatch.setattr(session, "APP_INPUT_TAKES_OVER", True)  # Linux: the driver may use the real ones
    found = simulate([5.0], background=True)
    assert found["reason"] == REASON and 5.0 <= found["paused"] <= 5.2, found


def _hands(times):
    desk = SimpleNamespace(now=100.0)
    return desk, HandsOff(lambda: None, lambda: desk.now, own=Pressing(lambda: desk.now, times))


def _pressed_at(desk, hands, seconds):
    for _ in range(round(seconds / POINTER_EVERY)):
        desk.now += POINTER_EVERY
        if hands.pressed():
            return desk.now
    return None


def test_letting_go_of_the_key_that_started_it_does_not_count_and_a_press_after_a_gap_does():
    desk, hands = _hands([100.1, 100.4, 101.5])
    hands.started()
    assert _pressed_at(desk, hands, GRACE) == pytest.approx(101.5, abs=2 * POINTER_EVERY)


def _first_pause(presses, own):
    """When the two watches together pause: the desktop's time every 0.25 s, your devices every POINTER_EVERY."""
    desk = SimpleNamespace(now=100.0)
    hands = HandsOff(lambda: desk.now - max((t for t in presses if t <= desk.now), default=0.0), lambda: desk.now, own=own(desk))
    hands.started()
    for look in range(1, 100):
        desk.now = 100.0 + look * POINTER_EVERY
        if hands.pressed():
            return desk.now
        if look % 5 == 0:
            hands.observe()
            if hands.user_active():
                return desk.now
    return None


def test_looking_at_your_devices_loses_no_pause_that_the_desktops_time_gives():
    # A button and the wheel are told at the time of the look, up to POINTER_EVERY after they were used.
    presses = [100.373, 100.877]

    class Late(Pressing):
        def last(self):
            return None if super().last() is None else self.clock()

    before = _first_pause(presses, lambda desk: None)
    assert before is not None
    for own in (Pressing, Late):
        after = _first_pause(presses, lambda desk: own(lambda: desk.now, presses))
        assert after is not None and after <= before


def test_a_slow_desktop_is_asked_less_often():
    desk = SimpleNamespace(now=100.0, asked=0)

    def slow():
        desk.asked, desk.now = desk.asked + 1, desk.now + 0.1

    hands = HandsOff(lambda: None, lambda: desk.now, own=SimpleNamespace(last=slow, forget=lambda: None))
    while desk.now < 110:
        hands.pressed()
        desk.now += POINTER_EVERY
    assert desk.asked <= 11  # a tenth of the time


def test_a_desktop_that_hung_once_is_asked_again_within_a_second():
    desk = SimpleNamespace(now=100.0, asked=[])

    def hangs_once():
        desk.asked.append(desk.now)
        desk.now += 10 if len(desk.asked) == 1 else 0

    hands = HandsOff(lambda: None, lambda: desk.now, own=SimpleNamespace(last=hangs_once, forget=lambda: None))
    while desk.now < 112:
        hands.pressed()
        desk.now += POINTER_EVERY
    assert desk.asked[1] <= 111 + 2 * POINTER_EVERY


def test_your_devices_that_cannot_be_read_are_told_of_once(caplog):
    def fails():
        raise x11.X11Error("lost")

    hands = HandsOff(lambda: None, own=SimpleNamespace(last=fails, forget=lambda: None))
    for _ in range(3):
        hands.pressed()
    assert [r.getMessage() for r in caplog.records] == ["Cannot read when your keyboard and mouse were used: X11Error"]


def test_the_key_that_paused_it_does_not_count_again_after_a_spoken_resume():
    desk, hands = _hands([100.42, 100.9])
    desk.now = 100.45
    hands.resumed_by_voice()
    assert _pressed_at(desk, hands, 1.0) == pytest.approx(100.9, abs=2 * POINTER_EVERY)


@pytest.mark.parametrize("error", [x11.X11Error("lost"), RuntimeError("odd")])
def test_a_look_that_fails_pauses_nothing_and_does_not_end_the_watch(error):
    def fails():
        raise error

    hands = HandsOff(lambda: None, pointer=fails, own=SimpleNamespace(last=fails, forget=lambda: None))
    assert not hands.pressed() and not hands.waving()


def test_your_devices_are_watched_where_the_pointer_cannot_be_read():
    assert HandsOff(lambda: None, own=Pressing(lambda: 0.0)).sees_pointer
    assert not HandsOff(lambda: None).sees_pointer


def test_a_drag_whose_end_was_never_told_does_not_hide_your_hand_in_the_next_step():
    desk = SimpleNamespace(now=100.0)
    hands = HandsOff(lambda: None, lambda: desk.now, pointer=lambda: (desk.now * 1000 % 700, 5))
    hands.acting()
    hands.may_drag()
    hands.acting()
    seen = False
    for _ in range(20):
        desk.now += POINTER_EVERY
        seen = seen or hands.waving()
    assert seen


def test_the_bridge_watches_your_devices(monkeypatch):
    monkeypatch.delenv(bridge_main.PAUSE_VARIABLE, raising=False)
    monkeypatch.setattr(bridge_main, "desktop_idle", lambda: lambda: 0.0)
    monkeypatch.setattr(bridge_main, "desk_pointer", lambda: lambda: (1.0, 2.0))
    monkeypatch.setattr(bridge_main, "own_devices", lambda: SimpleNamespace(last=lambda: 1e12, forget=lambda: None))
    assert bridge_main._hands_off(SimpleNamespace(fake=False)).pressed()


def test_pause_pressed_once_its_own_key_had_paused_the_task_holds_as_the_buttons_pause():
    """Ctrl+P: Ctrl pauses the task as a key of yours, and the app then sends Pause for the P."""
    found = {}

    async def go():
        loop = asyncio.get_running_loop()

        async def run(on_event, authorize):
            assert await authorize("Clicking Export", CLICK) is None
            await asyncio.sleep(60)
            return "done"

        own = Pressing(loop.time, [loop.time() + t for t in (5.0, 5.12, 5.2)])
        overlay = Overlay(Scripted(run), confirm=False, watch_every=WATCH_EVERY,
                          hands_off=HandsOff(lambda: None, loop.time, own=own))
        await overlay.start()
        await asyncio.sleep(5.13)
        found["by"] = [overlay.session._arbiter.holder]
        await overlay.send("pause", task="t1")
        await asyncio.sleep(3)
        found["by"].append(overlay.session._arbiter.holder)
        found["went on"] = bool(overlay.of("resumed"))
        await overlay.send("stop", task="t1")
        await asyncio.sleep(1)

    with asyncio.Runner(loop_factory=_SimulatedLoop) as runner:
        runner.run(go())
    assert found == {"by": ["user_input", "pause_button"], "went on": False}
