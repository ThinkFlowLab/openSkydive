"""You keep moving the mouse while the agent's own step is under way: the pointer's position tells you from the agent.

The time of the last input cannot (``HandsOff``: everything during a step is taken for the agent's). A click of the
agent's moves the pointer in one jump; a hand keeps it moving. The session tests run the real Session, Authorizer,
arbiter and HandsOff on an event loop with simulated time; the desktop is a stand-in, so they say nothing of a real
driver or a real mouse.
"""

import asyncio
import ctypes
import math
from types import SimpleNamespace

import pytest

from openskydive_bridge import __main__ as bridge_main, desk_input, session, x11
from openskydive_bridge.hands_off import (GRACE, MOVING_ON, OWN_SLACK, POINTER_EVERY, WAVE_MOVED, HandsOff, PointerMotion,
                                          may_drag)
from openskydive_bridge.session import WATCH_EVERY, Session

from .test_session import Overlay, Scripted

REASON = "Paused: you used the mouse or keyboard"
CLICK = "app.element(3).click()"
DRAG = "computer.drag(computer.point((1, 1)), computer.point((9, 9)))"


def shaking(size=80, period=0.5):
    """To and fro along a line, ``size`` px each way, whole pixels."""
    return lambda t: (round(500 + size * math.sin(2 * math.pi * t / period)), 300)


def clicking(every):
    """The agent's clicks, each at another place, ``every`` s apart."""
    return lambda t: (400 + 60 * (int(t / every + 1e-6) % 5), 300)


def first_seen(place, seconds=5.0, every=POINTER_EVERY):
    motion = PointerMotion()
    for n in range(int(seconds / every)):
        if motion.look(n * every, place(n * every)):
            return n * every
    return None


@pytest.mark.parametrize("size, period", [(20, 0.37), (80, 0.5), (300, 1.0)])
def test_shaking_the_mouse_is_seen_within_a_second(size, period):
    assert first_seen(shaking(size, period)) <= 1.0


@pytest.mark.parametrize("lasts", [0.05, 0.1, 0.3])
def test_a_knock_or_one_short_move_is_not(lasts):
    assert first_seen(lambda t: (500 + round(200 * min(t / lasts, 1)), 300)) is None


def test_a_trembling_pointer_is_not():
    assert first_seen(lambda t: (500 + int(t / POINTER_EVERY + 1e-6) % 9, 300)) is None


@pytest.mark.parametrize("every", [0.1, 0.12, 0.15, 0.3, 1.0])
def test_the_agents_clicks_at_other_places_are_not(every):
    assert first_seen(clicking(every), 20) is None


def test_looks_that_come_late_on_a_busy_computer_do_not_turn_clicks_into_a_hand():
    assert first_seen(clicking(0.1), 30, every=0.13) is None


def test_an_unreadable_pointer_starts_the_count_again():
    motion, place = PointerMotion(), shaking()
    for n in range(100):
        assert not motion.look(n * POINTER_EVERY, None if n % 8 == 0 else place(n * POINTER_EVERY))


class Desk:
    def __init__(self):
        self.now, self.place = 100.0, shaking()

    def hands(self):
        return HandsOff(lambda: None, lambda: self.now, pointer=lambda: self.place(self.now))

    def seen_in(self, hands, seconds):
        for _ in range(round(seconds / POINTER_EVERY)):
            self.now += POINTER_EVERY
            if hands.waving():
                return True
        return False


def test_the_move_that_goes_on_from_the_start_or_resume_button_does_not_count_for_a_while():
    desk = Desk()
    hands = desk.hands()
    hands.started()
    assert not desk.seen_in(hands, MOVING_ON)
    assert desk.seen_in(hands, 0.2)


def test_a_new_move_after_the_hand_stopped_counts_at_once():
    desk = Desk()
    hands = desk.hands()
    hands.started()
    assert not desk.seen_in(hands, 2.5)
    desk.place = lambda now: (1.0, 1.0)
    assert not desk.seen_in(hands, 0.8)
    desk.place = shaking()
    assert desk.seen_in(hands, 0.7)


def test_a_move_that_begins_after_the_start_is_no_part_of_it():
    desk = Desk()
    desk.place = lambda now: (1.0, 1.0)
    hands = desk.hands()
    hands.started()
    assert not desk.seen_in(hands, GRACE)
    desk.place = shaking()
    assert desk.seen_in(hands, 0.7)


class ExactDesk:
    """Looks every 1/16 s, a time that adds up without rounding. The hand moves in these spans, in seconds since the start."""

    def __init__(self, *moves):
        self.now, self.last, self.moves, self.reads = 100.0, 100.0, moves, []
        self.hands = HandsOff(lambda: self.now - self.last, lambda: self.now, pointer=self.pointer)

    def pointer(self):
        self.reads.append(self.now)
        begun = [min(max(self.now - 100 - start, 0), end - start) for start, end in self.moves]
        return (sum(begun) * 1000, 0.0)

    def seen_until(self, end):
        """When the hand was seen as yours, in seconds since the start."""
        seen = []
        while self.now < 100 + end:
            self.now += 1 / 16
            if any(start < self.now - 100 <= stop for start, stop in self.moves):
                self.last = self.now
            if self.hands.waving():
                seen.append(self.now - 100)
        return seen


def test_the_starts_move_is_forgiven_up_to_its_limit_and_not_a_look_longer():
    desk = ExactDesk((0, 9))
    desk.hands.started()
    assert desk.seen_until(MOVING_ON + 1 / 16) == [MOVING_ON + 1 / 16]


def test_a_later_move_counts_from_the_end_of_the_grace_on():
    desk = ExactDesk((1.25, 9))
    desk.hands.started()
    assert desk.seen_until(GRACE + 1 / 16) == [GRACE + 1 / 16]


def test_input_belongs_to_the_starts_move_until_half_a_second_after_the_pointer_last_showed_it():
    desk = ExactDesk((0, 3))
    desk.hands.started()
    assert desk.seen_until(3) == []
    ends = desk.hands._move_ends  # noqa: SLF001
    for at, yours in ((ends, False), (ends + 1 / 16, True)):
        desk.now = desk.last = at
        assert desk.hands.user_active() is yours


def test_the_pointer_is_not_read_until_a_drag_is_over():
    desk = ExactDesk((0, 9))
    desk.hands.acting()
    desk.hands.may_drag()
    desk.hands.acted()
    desk.seen_until(OWN_SLACK)
    assert desk.reads == []
    desk.seen_until(OWN_SLACK + 1 / 16)
    assert len(desk.reads) == 1


def test_the_wave_that_paused_it_does_not_count_again_after_a_spoken_resume():
    desk = Desk()
    hands = desk.hands()
    assert desk.seen_in(hands, 1.0)
    hands.resumed_by_voice()
    assert not desk.seen_in(hands, 0.4)
    assert desk.seen_in(hands, 0.6)


def test_a_step_that_may_drag_is_left_to_the_time_alone():
    desk = Desk()
    hands = desk.hands()
    hands.acting()
    hands.may_drag()
    assert not desk.seen_in(hands, 5)
    hands.acted()
    assert not desk.seen_in(hands, OWN_SLACK)
    assert desk.seen_in(hands, 1.0)
    hands.acting()  # the next step, which does not drag
    assert desk.seen_in(hands, 1.0)


@pytest.mark.parametrize("code, drags", [
    (CLICK, False), ("computer.click(target=app.point((1, 2)))", False), ("app.type_text('hi')", False),
    (DRAG, True), ("g = computer.begin_drag(p)", True), ("g.move_to(p)", True), ("g.release()", True),
    ("getattr(computer, 'drag')(a, b)", True),
])
def test_which_steps_may_drag(code, drags):
    assert may_drag(code) is drags


class FakeX:
    closed = False

    def __init__(self, at=(3, 4, 0)):
        self.at = at

    def pointer(self):
        return self.at

    def close(self):
        self.closed = True


def test_linux_reads_the_place_and_listens_to_no_device(monkeypatch):
    def listens(*_):
        raise AssertionError("listened to the devices")

    monkeypatch.setattr(x11, "RawInput", listens)
    monkeypatch.setattr(x11, "open_display", FakeX)
    assert desk_input.desk_pointer("linux")() == (3.0, 4.0)


def test_without_a_readable_pointer_there_is_no_reader(monkeypatch):
    gone = FakeX(None)
    monkeypatch.setattr(x11, "open_display", lambda: gone)
    assert desk_input.desk_pointer("linux") is None and gone.closed
    monkeypatch.setattr(x11, "open_display", lambda: None)  # Wayland
    assert desk_input.desk_pointer("linux") is None
    assert desk_input.desk_pointer("sunos5") is None


def test_windows_reads_the_place(monkeypatch):
    class User32:
        @staticmethod
        def GetAsyncKeyState(key):
            return 0

        @staticmethod
        def GetCursorPos(point):
            point._obj.x, point._obj.y = 7, 8
            return 1

    monkeypatch.setattr(ctypes, "WinDLL", lambda name: User32(), raising=False)
    assert desk_input.desk_pointer("win32")() == (7.0, 8.0)
    assert User32.GetCursorPos.restype is ctypes.c_int
    assert User32.GetAsyncKeyState.restype is ctypes.c_short


# --- In a task -----------------------------------------------------------------------------------------------------


class _SimulatedLoop(asyncio.SelectorEventLoop):
    """An event loop that jumps to the next timer instead of waiting for it."""

    def __init__(self):
        super().__init__()
        self._now = 1000.0
        select = self._selector.select

        def jump(timeout=None):
            ready = select(0 if timeout is not None else None)
            if not ready and timeout:
                self._now += timeout
            return ready

        self._selector.select = jump

    def time(self):
        return self._now


def simulate(steps, *, wave=None, code=CLICK, background=False, first=None):
    """A task whose steps are lists of waits, one before each click of the agent's, all at other places. ``wave``: when
    you begin to shake the mouse and when you end, in seconds since the start. ``first``: the code of a step before them
    that clicks nothing. Returns when it paused and why, and how
    many of its clicks followed the beginning of the wave."""
    found = {"paused": None, "reason": None, "after": 0, "reads": 0}

    async def go():
        loop = asyncio.get_running_loop()
        born, last, at = loop.time(), [loop.time() - 100], [(400, 300)]
        since = lambda: loop.time() - born  # noqa: E731
        waving = lambda: wave is not None and wave[0] <= since() <= wave[1]  # noqa: E731

        def pointer():
            found["reads"] += 1
            return shaking()(since()) if waving() else at[0]

        async def run(on_event, authorize):
            await asyncio.sleep(3)
            for waits, text in ([([], first)] if first else []) + [(waits, code) for waits in steps]:
                assert await authorize("Clicking Export", text) is None
                on_event("tool_call", {"name": "computer_use", "arguments": {"title": "t", "code": text}})
                for n, wait in enumerate(waits):
                    await asyncio.sleep(wait)
                    last[0], at[0] = loop.time(), (400 + 60 * (n % 5), 300)
                    found["after"] += wave is not None and since() > wave[0]
                on_event("tool_result", {"name": "computer_use", "result": {}})
                await asyncio.sleep(0.05)
            return "done"

        hands = HandsOff(lambda: 0.0 if waving() else loop.time() - last[0], loop.time, pointer=pointer)
        overlay = Overlay(Scripted(run), confirm=False, watch_every=WATCH_EVERY, hands_off=hands)
        await overlay.start(**({"background": True} if background else {}))
        while since() < 60 and not overlay.of("paused") and not overlay.of("done"):
            await asyncio.sleep(0.01)
            assert not overlay.of("failed"), overlay.of("failed")
        if overlay.of("paused"):
            found.update(paused=since(), reason=overlay.of("paused")[0].fields["reason"])
            await overlay.send("stop", task="t1")
        await asyncio.sleep(1)

    with asyncio.Runner(loop_factory=_SimulatedLoop) as runner:
        runner.run(go())
    return found


@pytest.mark.parametrize("steps", [[[0.2] * 50], [[0.3, 0.4]] * 14], ids=["one long call", "steps close together"])
def test_shaking_the_mouse_during_the_agents_own_steps_pauses_within_a_second(steps):
    found = simulate(steps, wave=(4.0, 6.0))
    assert found["reason"] == REASON and found["paused"] - 4.0 <= 1.0, found


def test_the_hand_that_pressed_run_may_move_on_without_pausing_the_task():
    assert simulate([[0.2] * 20], wave=(0.0, 4.0))["paused"] is None


def test_a_hand_that_never_stops_after_run_pauses_the_task():
    found = simulate([[0.2] * 50], wave=(0.0, 20.0))
    assert found["reason"] == REASON and MOVING_ON <= found["paused"] <= MOVING_ON + 0.5, found


@pytest.mark.parametrize("wait", [0.1, 0.2, 0.5])
def test_the_agents_own_clicks_pause_nothing(wait):
    assert simulate([[wait] * 60])["paused"] is None


def test_the_agents_own_drag_pauses_nothing():
    assert simulate([[0.012] * 400], code=DRAG)["paused"] is None


@pytest.mark.parametrize("first, code", [
    ("def draw(a, b):\n    computer.drag(a, b)", "draw((1, 1), (9, 9))"),
    ("go = app.drag", "go((1, 1), (9, 9))"),
])
def test_the_agents_drag_by_a_name_an_earlier_step_left_pauses_nothing(first, code):
    assert simulate([[0.012] * 400], first=first, code=code)["paused"] is None


def test_shaking_the_mouse_pauses_a_step_that_uses_another_name_an_earlier_step_left():
    found = simulate([[0.2] * 50], first="press = app.element(3).click", code="press()", wave=(4.0, 6.0))
    assert found["reason"] == REASON and found["paused"] - 4.0 <= 1.0, found


def test_shaking_the_mouse_pauses_a_plain_click_after_a_step_that_kept_a_drag():
    found = simulate([[0.2] * 50], first='app = computer.app("Mail")\ngo = app.drag', wave=(4.0, 6.0))
    assert found["reason"] == REASON and found["paused"] - 4.0 <= 1.0, found


def test_moving_the_mouse_while_it_pauses_nothing_does_not_count_afterwards():
    """A question is open, say, for one look among those in which you move the mouse."""
    async def go():
        loop = asyncio.get_running_loop()
        born, run, looks, paused = loop.time(), SimpleNamespace(ended=False), [], []
        since = lambda: loop.time() - born  # noqa: E731

        def counts(_run):
            looks.append(since())
            return len(looks) != WAVE_MOVED

        def pause():
            paused.append(since())
            run.ended = True

        watch = HandsOff(lambda: 0.0, loop.time, pointer=lambda: shaking()(since()))
        await Session._watch_pointer(SimpleNamespace(_pointer_watch=watch, _hands_count=counts, _pause_for_hands=pause), run)
        return paused[0] - looks[WAVE_MOVED - 1]

    with asyncio.Runner(loop_factory=_SimulatedLoop) as runner:
        assert runner.run(go()) >= WAVE_MOVED * POINTER_EVERY - 1e-6


def test_a_background_task_goes_on_while_you_use_the_mouse(monkeypatch):
    monkeypatch.setattr(session, "APP_INPUT_TAKES_OVER", False)  # macOS and Windows: the app's input is its own
    found = simulate([[0.2] * 40], wave=(4.0, 20.0), background=True)
    assert found["paused"] is None and found["reads"] == 0, "nor is the pointer read where it can pause nothing"


def test_a_background_step_that_uses_your_mouse_pauses_when_you_shake_it(monkeypatch):
    monkeypatch.setattr(session, "APP_INPUT_TAKES_OVER", True)  # Linux: the driver may use the real one
    found = simulate([[0.2] * 40], wave=(4.0, 20.0), background=True)
    assert found["reason"] == REASON and found["paused"] - 4.0 <= 1.0, found


def test_the_bridge_watches_the_pointer(monkeypatch):
    monkeypatch.delenv(bridge_main.PAUSE_VARIABLE, raising=False)
    monkeypatch.setattr(bridge_main, "desktop_idle", lambda: lambda: 0.0)
    monkeypatch.setattr(bridge_main, "desk_pointer", lambda: lambda: (1.0, 2.0))
    assert bridge_main._hands_off(SimpleNamespace(fake=False)).sees_pointer
