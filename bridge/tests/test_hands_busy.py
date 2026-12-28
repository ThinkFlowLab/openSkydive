"""The area mode's ``hands`` busy and free, and telling your input apart from its own clicks by kind.

The core's half (protocol/fixtures.jsonl, src-tauri/src/hands.rs) takes these lines as they are written here.
"""

import asyncio

import pytest

from openskydive_bridge.authorizer import REPEAT_ENDED, Agreement
from openskydive_bridge.desk_input import LATE, POINTER_TOLERANCE, AreaInput, Keys, MacDesk, desk_input
from openskydive_bridge.hands import NO_ANSWER, READY_TIMEOUT, REFUSED, HandsHold
from openskydive_bridge.protocol import Event, encode_event, parse_command
from openskydive_bridge.session import Session
from openskydive_bridge.watch_area import GRACE, TO_STOP, WORST_EXTRA_CLICKS, worst_stop_after
from openskydive_bridge.watch_click import WatchAndClick

from .desk_fakes import StillDesk, overlay_freed, overlay_ready
from .test_always_ask import authorizer_for
from .test_session import Overlay, Scripted
from .test_watch_area import REGION, Desk, Hands, Model, inline, moving

BUSY_LINE = '{"dir":"event","type":"hands","task":"t1","state":"busy","agreement":"a1","until_ms":1765900030000}'
FREE_LINE = '{"dir":"event","type":"hands","task":"t1","state":"free","agreement":"a1"}'
READY_LINE = '{"dir":"command","type":"hands_ready","task":"t1","agreement":"a1","ok":true}'
CLICK = 'computer.click(target=computer.app("Wizard").point((195, 214), window=0))'


# --- the wire: exactly the core's lines ---------------------------------------------------------------------------

def test_the_lines_are_the_cores():
    busy = Event("hands", {"task": "t1", "state": "busy", "agreement": "a1", "until_ms": 1765900030000})
    free = Event("hands", {"task": "t1", "state": "free", "agreement": "a1"})
    assert encode_event(busy, lambda text: text) == BUSY_LINE
    assert encode_event(free, lambda text: text) == FREE_LINE
    ready = parse_command(READY_LINE)
    assert ready.type == "hands_ready" and (ready.task, ready.agreement, ready.ok) == ("t1", "a1", True)
    assert parse_command(READY_LINE.replace("true", "false")).ok is False
    for broken in ('{"dir":"command","type":"hands_ready","task":"t1","agreement":"a1"}',
                   '{"dir":"command","type":"hands_ready","task":"t1","agreement":"a1","ok":1}',
                   '{"dir":"command","type":"hands_ready","task":"t1","ok":true}'):
        assert parse_command(broken) is None, broken


def test_it_waits_one_second_by_default():
    import inspect

    assert READY_TIMEOUT == 1.0
    assert inspect.signature(Session).parameters["hands_timeout"].default == READY_TIMEOUT


def test_each_agreement_has_its_own_id():
    one = Agreement("Wizard", (0, 0, 9, 9), 3, 1e9, window=0)
    two = Agreement("Wizard", (0, 0, 9, 9), 3, 1e9, window=0)
    assert one.id and one.id != two.id


# --- through the session, with the real Authorizer ----------------------------------------------------------------

def hands_of(overlay):
    return [dict(e.fields) for e in overlay.events if e.type == "hands"]


def overlay_for(run, timeout=0.05, safe=True):
    overlay = Overlay(Scripted(run), confirm=safe)
    overlay.session._hands_timeout = timeout  # noqa: SLF001
    return overlay


def agreed_then(after):
    """A run that agrees to repeated clicking, then asks the overlay to step aside and does ``after``."""
    results = {}

    async def run(on_event, authorize):
        token = Agreement("Wizard", (150, 180, 250, 260), 10, 1e9, window=0)
        results["token"] = token
        assert await authorize("Click Next repeatedly", CLICK, always_ask=True, repeat=token) is None
        try:
            results["busy"] = await authorize.hands_busy(token, 5)
            results["click"] = await authorize("Click Next", CLICK, repeat=token)
            await after(results)
        finally:
            authorize.hands_free(token)
        return "done"

    return run, results


async def nothing(results):
    return None


@pytest.mark.parametrize("safe", [True, False], ids=["safe mode", "normal mode"])
async def test_busy_then_ok_lets_the_clicks_run_and_free_follows_once(safe):
    run, results = agreed_then(nothing)
    overlay = overlay_for(run, timeout=2, safe=safe)
    await overlay.start()
    if safe:
        await overlay.until("confirm")
        await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("hands")
    busy, = hands_of(overlay)
    agreement = results["token"].id
    assert busy["state"] == "busy" and busy["agreement"] == agreement and isinstance(busy["until_ms"], int)
    await overlay.send("hands_ready", task="t1", agreement=agreement, ok=True)
    await overlay.until("done")
    assert results["busy"] is None and results["click"] is None
    assert hands_of(overlay) == [busy, {"task": "t1", "state": "free", "agreement": agreement}]
    kinds = [e.type for e in overlay.events]
    assert ("confirm" in kinds) == safe
    assert not safe or kinds.index("hands") > kinds.index("confirm")  # never busy over a question


async def test_no_answer_within_the_time_clicks_nothing_and_ends_the_agreement():
    run, results = agreed_then(nothing)
    overlay = overlay_for(run)
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("done")
    assert results["busy"] == NO_ANSWER.format(timeout=0.05) and results["click"] == REPEAT_ENDED
    assert [h["state"] for h in hands_of(overlay)] == ["busy", "free"]


async def test_ok_false_clicks_nothing():
    run, results = agreed_then(nothing)
    overlay = overlay_for(run, timeout=2)
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("hands")
    await overlay.send("hands_ready", task="t1", agreement=results["token"].id, ok=False)
    await overlay.until("done")
    assert results["busy"] == REFUSED and results["click"] == REPEAT_ENDED
    assert [h["state"] for h in hands_of(overlay)] == ["busy", "free"]


async def test_an_answer_for_another_agreement_or_task_is_ignored():
    run, results = agreed_then(nothing)
    overlay = overlay_for(run, timeout=0.2)
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("hands")
    await overlay.send("hands_ready", task="t1", agreement="a-stale", ok=True)
    await overlay.send("hands_ready", task="t9", agreement=results["token"].id, ok=True)
    await overlay.until("done")
    assert results["busy"] == NO_ANSWER.format(timeout=0.2) and results["click"] == REPEAT_ENDED


async def test_a_ready_with_nothing_waiting_does_nothing():
    said = []
    hold = HandsHold("t1", said.append, lambda: True, timeout=0.05)
    hold.ready("a1", True)  # nothing pending: no effect, no error
    assert await hold.busy("a1", 3) == NO_ANSWER.format(timeout=0.05)  # the earlier ready did not count
    hold.free("a1")
    hold.free("a1")
    hold.free("never-busy")
    assert [e.fields["state"] for e in said] == ["busy", "free"]


async def test_stop_while_busy_says_free_once_after_stopped():
    async def hang(results):
        await asyncio.Event().wait()

    run, results = agreed_then(hang)
    overlay = overlay_for(run, timeout=2)
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("hands")
    await overlay.send("hands_ready", task="t1", agreement=results["token"].id, ok=True)
    await asyncio.sleep(0.01)
    await overlay.send("stop", task="t1")
    assert [h["state"] for h in hands_of(overlay)] == ["busy", "free"]
    kinds = [e.type for e in overlay.events]
    assert kinds.index("stopped") < len(kinds) - 1 - kinds[::-1].index("hands")  # free is said even after it


# --- the area mode's end paths, with the real Authorizer ------------------------------------------------------------

class TimedDesk(Desk):
    """The board, and a desk whose input begins at ``at`` (on the board's clock; seen by any read after it):
    ``what`` is ``pointer``
    (moving on from then), ``key``, ``scroll``, ``other_button``, ``left`` (held), or None.
    ``driver``: where a click leaves the pointer: ``"point"`` (at the click's point), ``"back"`` (where it was)."""

    def __init__(self, scenes, what=None, at=float("inf"), driver="back", **keywords):
        super().__init__(scenes, **keywords)
        self.what, self.at, self.driver = what, at, driver
        self.base = (300.0, 200.0)
        self.sent = []  # the clock when each click was sent

    def pointer(self):
        if self.what == "pointer" and self.now > self.at:
            return self.base[0] + (self.now - self.at) * 1000, self.base[1]
        return self.base

    def since(self, kind):
        return self.now - self.at if self.what == kind and self.now > self.at else 1e9

    def left_down(self):
        return self.what == "left" and self.now > self.at

    def keys(self):
        return None

    async def step(self, name, arguments):  # the toolkit's call yields to the loop, as a real one does
        await asyncio.sleep(0)
        self.sent.append(self.now)
        if self.driver == "point":
            self.base = (500.0 + len(self.sent), 400.0)  # left where the click landed
        return await super().step(name, arguments)


def area_loop(desk, *, answer=True, timeout=None, step=None, idle=None):
    """watch_and_click on the board with the bridge's own Authorizer; the core answers ``hands`` busy with
    ``answer`` (True, False, "other" for another agreement's id, None for no answer)."""
    authorizer, arbiter, _ = authorizer_for()
    run = authorizer._run  # noqa: SLF001
    said, shown = [], run._emit  # noqa: SLF001

    def emit(event):
        shown(event)
        if event.type == "hands":
            said.append(dict(event.fields))
            if event.fields["state"] == "busy" and answer is not None:
                agreement = "other" if answer == "other" else event.fields["agreement"]
                run.hands.ready(agreement, answer is True)

    run._emit = emit  # noqa: SLF001
    if timeout is not None:
        run.hands._timeout = timeout  # noqa: SLF001
    desk.authorize = authorizer

    async def nap(seconds):
        desk.now += seconds

    clicker = WatchAndClick(desk.read, Model(desk), step or desk.step, authorizer, watch=idle or Hands(),
                            holds=lambda: authorizer.holds, sleep=nap, clock=desk.clock, run=inline, front=lambda: 5,
                            revoke=authorizer.revoke, user_moved=authorizer.user_moved, desk=desk,
                            hands_busy=authorizer.hands_busy, hands_free=authorizer.hands_free,
                            system="darwin")  # on Linux the area mode also needs a screen stream: not this file's
    return clicker, authorizer, arbiter, said


def arguments(seconds=30, most=20):
    return {"app": 7, "target": "the lit cell", "max_seconds": seconds, "max_clicks": most, "region": REGION}


def once_each(said):
    assert [h["state"] for h in said] == ["busy", "free"]
    assert said[0]["agreement"] == said[1]["agreement"]


def test_after_ok_it_clicks_and_says_free_once_when_done():
    desk = TimedDesk(moving(12))
    clicker, authorizer, _, said = area_loop(desk)
    done = asyncio.run(clicker(arguments(most=5)))
    assert done.ended == "limit_clicks" and done.clicks == 5
    once_each(said)
    assert not authorizer._repeats  # noqa: SLF001 - revoked at the end


@pytest.mark.parametrize("answer", [None, False, "other"], ids=["no-answer", "ok-false", "another-agreement"])
def test_without_ok_nothing_is_clicked_and_the_agreement_is_revoked(answer):
    desk = TimedDesk(moving(12))
    clicker, authorizer, _, said = area_loop(desk, answer=answer, timeout=0.05)
    done = asyncio.run(clicker(arguments()))
    assert done.ended == "no_stop_key" and done.clicks == 0 and not desk.log
    assert "could not step aside and hold the stop key" in done.text
    assert ("did not answer" in done.text) == (answer != False)  # noqa: E712
    once_each(said)
    assert not authorizer._repeats  # noqa: SLF001


@pytest.mark.parametrize("how", ["revoke", "revoke_all", "pause"])
def test_a_refusal_a_new_instruction_or_a_pause_after_busy_says_free_once(how):
    desk = TimedDesk(moving(12))
    sent = desk.step

    async def step(name, payload):
        result = await sent(name, payload)
        if len(desk.log) == 2:
            if how == "revoke":
                authorizer.revoke(next(iter(authorizer._repeats.values()))[0])  # noqa: SLF001
            elif how == "revoke_all":
                authorizer.revoke_all()
            else:
                from openskydive_bridge.arbiter import pause_button

                arbiter.signal(pause_button("Paused"))
        return result

    clicker, authorizer, arbiter, said = area_loop(desk, step=step)
    done = asyncio.run(clicker(arguments()))
    assert done.clicks == 2 and done.ended == ("paused" if how == "pause" else "held")
    once_each(said)


def test_the_time_limit_says_free_once():
    desk = TimedDesk(moving(40))
    clicker, _, _, said = area_loop(desk)
    done = asyncio.run(clicker(arguments(seconds=1, most=100)))
    assert done.ended == "limit_seconds"
    once_each(said)


def test_an_exception_says_free_once():
    desk = TimedDesk(moving(12))

    async def step(name, payload):
        raise RuntimeError("the driver broke")

    clicker, _, _, said = area_loop(desk, step=step)
    with pytest.raises(RuntimeError):
        asyncio.run(clicker(arguments()))
    once_each(said)


def test_a_stop_while_it_clicks_says_free_once():
    desk = TimedDesk(moving(12))
    sent = desk.step
    reached = None

    async def step(name, payload):
        result = await sent(name, payload)
        if len(desk.log) == 2:
            reached.set()
            await asyncio.Event().wait()
        return result

    clicker, _, _, said = area_loop(desk, step=step)

    async def main():
        nonlocal reached
        reached = asyncio.Event()
        task = asyncio.create_task(clicker(arguments()))
        async with asyncio.timeout(5):
            await reached.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(main())
    once_each(said)


def test_your_input_says_free_once_and_pauses_the_run():
    desk = TimedDesk(moving(12), what="key", at=0.3)
    clicker, _, arbiter, said = area_loop(desk)
    done = asyncio.run(clicker(arguments()))
    assert done.ended == "user_input" and "a key was pressed" in done.text
    once_each(said)
    assert arbiter.paused


# --- your input, by kind ------------------------------------------------------------------------------------------

def clicks_after(desk):
    return [t for t in desk.sent if t >= desk.at]


@pytest.mark.parametrize("what, said", [("pointer", "the pointer moved"), ("key", "a key was pressed"),
                                        ("scroll", "the scroll wheel turned"),
                                        ("other_button", "the right or another mouse button was pressed"),
                                        ("left", "the left mouse button is held down")])
def test_each_kind_of_input_stops_it_with_at_most_one_click_after_it(what, said):
    desk = TimedDesk(moving(30), what=what, at=0.41)
    clicker, _, _, _ = area_loop(desk)
    done = asyncio.run(clicker(arguments(most=30)))
    assert done.ended == "user_input" and said in done.text
    assert 0 < done.clicks and len(clicks_after(desk)) <= WORST_EXTRA_CLICKS


@pytest.mark.parametrize("driver", ["point", "back"])
def test_its_own_clicks_alone_never_stop_it(driver):
    desk = TimedDesk(moving(30), driver=driver)
    clicker, _, _, _ = area_loop(desk)
    done = asyncio.run(clicker(arguments(most=12)))
    assert done.ended == "limit_clicks" and done.clicks == 12


def test_a_pointer_that_moves_before_the_first_click_stops_it_before_any():
    desk = TimedDesk(moving(12), what="pointer", at=0.0)
    clicker, _, _, said = area_loop(desk)
    done = asyncio.run(clicker(arguments()))
    assert done.ended == "user_input" and done.clicks == 0 and not desk.log
    once_each(said)


@pytest.mark.parametrize("what", ["pointer", "key", "left"])
def test_the_worst_case_holds_wherever_in_a_cycle_the_input_begins(what):
    """Input that begins anywhere in the first cycles: at most one click after it, and stopped within
    ``worst_stop_after(click, read)`` of it (on the board's clock)."""
    read_takes, click_takes = 0.05, 0.02
    worst = worst_stop_after(click_takes, read_takes)
    seen_extra = 0
    for tick in range(90):
        at = 0.1 + tick * 0.005  # the loop begins at 0.05, after the first look
        desk = TimedDesk(moving(40), what=what, at=at, read_takes=read_takes, click_takes=click_takes)
        clicker, _, _, _ = area_loop(desk)
        done = asyncio.run(clicker(arguments(most=40)))
        assert done.ended == "user_input", at
        extra = len(clicks_after(desk))
        assert extra <= WORST_EXTRA_CLICKS, at
        assert desk.now - at <= worst + 1e-9, (at, desk.now - at)
        seen_extra = max(seen_extra, extra)
    assert seen_extra == WORST_EXTRA_CLICKS  # the worst case is reached, not only bounded


def test_the_question_says_how_to_stop():
    desk = TimedDesk(moving(3))
    clicker, _, _, _ = area_loop(desk)
    asked = []
    authorize = clicker._area._authorize  # noqa: SLF001

    async def asking(title, code, **keywords):
        if keywords.get("always_ask"):
            asked.append(title)
            return "Not run: the user said no."
        return await authorize(title, code, **keywords)

    clicker._area._authorize = asking  # noqa: SLF001
    done = asyncio.run(clicker(arguments()))
    assert done.ended == "refused" and asked and asked[0].endswith(TO_STOP)
    assert TO_STOP == "To stop: press Esc, or move the mouse."


def test_without_the_input_by_kind_or_the_overlay_it_does_not_run():
    for options in ({"desk": None}, {"hands_busy": None}):
        desk = Desk(moving(3))

        async def nap(seconds):
            desk.now += seconds

        keywords = {"desk": StillDesk(), "hands_busy": overlay_ready, "hands_free": overlay_freed, **options}
        clicker = WatchAndClick(desk.read, Model(desk), desk.step, desk.authorize, watch=Hands(), holds=lambda: 0,
                                sleep=nap, clock=desk.clock, run=inline, front=lambda: 5, **keywords)
        done = asyncio.run(clicker(arguments()))
        assert done.ended == "unsafe" and not desk.log and not [a for a in desk.asked if a[2].get("always_ask")]


# --- AreaInput on its own -----------------------------------------------------------------------------------------

class Idle:
    def __init__(self, active=False):
        self.active = active

    def started(self, grace=None):
        pass

    def acting(self):
        pass

    def acted(self):
        pass

    def user_active(self):
        return self.active

    def readable(self):
        return True


class Board:
    def __init__(self):
        self.now, self.at, self.idle, self.left = 0.0, (10.0, 10.0), {}, False

    def pointer(self):
        return self.at

    def since(self, kind):
        return self.idle.get(kind)

    def left_down(self):
        return self.left

    def keys(self):
        return None


def test_area_input_reads_each_kind_against_the_loops_start():
    board = Board()
    watch = AreaInput(Idle(), board, clock=lambda: board.now)
    board.idle = {"key": 4.0}  # a key 4 s before the loop began: not counted
    board.now = 100.0
    watch.started()
    board.now = 103.0
    assert watch.why() is None
    board.idle = {"key": 3.0}  # the press that began it
    assert watch.why() is None
    board.idle = {"key": 2.9}
    assert watch.why() == "a key was pressed"
    board.idle = {"scroll": None, "key": None}  # cannot be read here (Windows): left to the third line
    assert watch.why() is None
    watch._idle.active = True  # noqa: SLF001
    assert watch.why() == "the mouse or keyboard was used"


CMD, SHIFT, CAPS, ENTER, SPACE = 55, 56, 57, 36, 49
RELEASED = [(0.09, ENTER, False), (0.3, CMD, False)]


class Keyboard:
    """macOS's keyboard on a board's clock: Cmd+Enter is down at the yes (0 s), then ``events`` (time, key, down)."""

    def __init__(self, clock, events, down=(CMD, ENTER)):
        self._clock, self._events, self._down = clock, events, down

    def _past(self):
        return [event for event in self._events if event[0] <= self._clock()]

    def since(self, kind):
        return self._clock() - max((at for at, _, _ in self._past()), default=-5.0) if kind == "key" else 1e9

    def keys(self):
        down, counts = set(self._down), {"downs": 7, "ups": 5, "modifiers": 9}
        for _, key, pressed in self._past():
            counts["modifiers" if key in (CMD, SHIFT, CAPS) else "downs" if pressed else "ups"] += 1
            (down.add if pressed else down.discard)(key)
        return Keys(**counts, down=frozenset(down))


@pytest.mark.parametrize(("events", "at", "mine"), [
    (RELEASED, 0.1, True), (RELEASED, 0.4, True), (RELEASED, 9.0, True),  # the shortcut comes up, and nothing after it
    ([(0.1, CMD, False), (0.2, ENTER, False)], 0.3, True),  # the other order
    ([], 9.0, True), ([(0.1, ENTER, False)], 9.0, True),  # a key that never comes up
    ([(4.0, ENTER, False), (5.0, CMD, False)], 9.0, True),  # the state decides, not the time
    ([(0.1, ENTER, False), (0.2, SPACE, True)], 0.3, False),  # another key while Cmd is still down
    ([(0.1, ENTER, False), (0.2, SPACE, True), (0.3, SPACE, False), (0.4, CMD, False)], 0.5, False),
    ([(0.1, CMD, False), (0.2, CMD, True)], 0.3, False), ([(0.1, SHIFT, True), *RELEASED], 0.4, False),
    ([*RELEASED, (0.35, SPACE, True)], 0.36, False),
    ([*RELEASED, (0.35, SPACE, True), (0.4, SPACE, False)], 0.45, False),  # pressed and let go between two looks
    ([(0.05, SPACE, True), *RELEASED, (0.32, SPACE, False)], 0.4, False),
    ([(0.1, SHIFT, True)], 0.2, False),  # a modifier alone
    ([(0.1, SHIFT, True), (0.15, SHIFT, False)], 0.2, False),
    ([*RELEASED, (0.35, CMD, True), (0.4, CMD, False)], 0.45, False),  # the shortcut's own key again
    ([*RELEASED, (0.35, ENTER, True)], 0.36, False),
    ([(0.3, ENTER, True)], 0.31, False),  # held until it repeats
    ([*RELEASED, (3.0, SPACE, True)], 3.1, False),
])
def test_only_the_keys_that_said_yes_may_come_up(events, at, mine):
    board = Board()
    keyboard = Keyboard(lambda: board.now, events)
    board.since, board.keys = keyboard.since, keyboard.keys
    watch = AreaInput(Idle(), board, clock=lambda: board.now)
    watch.started(grace=GRACE)
    board.now = at
    assert watch.why() == (None if mine else "a key was pressed")


@pytest.mark.parametrize(("events", "mine"), [
    (RELEASED, True),  # the lock stays on
    ([(0.1, CAPS, False)], False),  # turned off: a press
    ([*RELEASED, (0.35, CAPS, False)], False),
])
def test_caps_lock_that_is_on_is_no_key_of_the_answer(events, mine):
    board = Board()
    keyboard = Keyboard(lambda: board.now, events, down=(CMD, ENTER, CAPS))
    board.since, board.keys = keyboard.since, keyboard.keys
    watch = AreaInput(Idle(), board, clock=lambda: board.now)
    watch.started(grace=GRACE)
    board.now = 0.4
    assert watch.why() == (None if mine else "a key was pressed")


def test_a_key_event_that_the_counts_do_not_show_ends_the_mode():
    board = Board()
    board.keys = lambda: Keys(7, 5, 9, frozenset({CMD, ENTER}))
    watch = AreaInput(Idle(), board, clock=lambda: board.now)
    watch.started(grace=GRACE)
    board.now, board.idle = 0.2, {"key": 0.1}
    assert watch.why() == "a key was pressed"


def test_a_shortcut_held_too_long_is_named_when_the_idle_time_ends_the_mode():
    board = Board()
    keyboard = Keyboard(lambda: board.now, [(0.8, ENTER, False), (0.8, CMD, False)])
    board.since, board.keys = keyboard.since, keyboard.keys
    watch = AreaInput(Idle(active=True), board, clock=lambda: board.now)
    watch.started(grace=GRACE)
    board.now = 0.9
    assert watch.why() == LATE


def test_any_key_event_counts_where_keys_cannot_be_told_apart():
    for readable_from in (None, 0.05):  # never, or only after the start
        board = Board()
        keyboard = Keyboard(lambda: board.now, RELEASED)
        board.since = keyboard.since
        board.keys = lambda: keyboard.keys() if readable_from is not None and board.now > readable_from else None
        watch = AreaInput(Idle(), board, clock=lambda: board.now)
        watch.started(grace=GRACE)
        board.now = 0.1
        assert watch.why() == "a key was pressed"


@pytest.mark.parametrize(("events", "clicks"), [(RELEASED, 5), ([(0.2, SHIFT, True), (0.25, SHIFT, False)], None)])
def test_a_yes_by_shortcut_lets_the_area_mode_click(events, clicks):
    desk = TimedDesk(moving(30))
    keyboard = Keyboard(lambda: desk.now, [(desk.now + at, key, down) for at, key, down in events])
    desk.since, desk.keys = keyboard.since, keyboard.keys
    clicker, _, arbiter, _ = area_loop(desk)
    done = asyncio.run(clicker(arguments(most=5)))
    if clicks is None:
        assert done.ended == "user_input" and arbiter.paused
    else:
        assert done.ended == "limit_clicks" and done.clicks == clicks and not arbiter.paused


def test_macos_tells_key_events_by_kind_and_the_keys_that_are_down():
    class Graphics:
        def CGEventSourceCounterForEventType(self, state, event):
            return {10: 7, 11: 5, 12: 9}[event] if state == 1 else 0

        def CGEventSourceKeyState(self, state, key):
            return state == 1 and key in (CMD, ENTER, 127)

    desk = MacDesk.__new__(MacDesk)
    desk._cg = Graphics()  # noqa: SLF001
    assert desk.keys() == Keys(downs=7, ups=5, modifiers=9, down=frozenset({CMD, ENTER, 127}))


def test_area_input_takes_the_pointer_where_each_click_left_it_and_the_left_button_outside_its_click():
    board = Board()
    watch = AreaInput(Idle(), board, clock=lambda: board.now)
    watch.started()
    watch.acting()
    board.left, board.at = True, (50.0, 60.0)  # the click, under way
    assert watch.why() == "the pointer moved"  # never checked inside the click; the pointer is not its yet
    board.left = False
    watch.acted()
    assert watch.why() is None
    board.at = (50.0, 60.0 + POINTER_TOLERANCE + 1)
    assert watch.why() == "the pointer moved"
    board.at = (50.0, 60.0)
    board.left = True
    assert watch.why() == "the left mouse button is held down"
    board.at = None
    assert watch.why() == "the pointer could not be read"


def test_the_pointer_tolerance_is_the_strictest_until_measured():
    assert POINTER_TOLERANCE == 0


def test_desk_input_is_none_where_it_cannot_be_read(monkeypatch):
    monkeypatch.delenv("DISPLAY", raising=False)  # Linux with no X display, or a Wayland session
    assert desk_input("linux") is None
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    assert desk_input("linux") is None
    assert desk_input("freebsd") is None
