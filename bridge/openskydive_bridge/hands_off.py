"""Tells whether you are using the mouse or keyboard, so the agent can pause before it acts.

The desktop says how long it has been since its last input, from anyone. Input that came from
sending the task or pressing Resume, or from the agent's own clicks, is not yours to count.

Every one of the agent's own input spans that recent input could still fall in is kept, not only the
last one: the desktop's last input may come from a step before the one that just ended (a step that
sends no input of its own, such as a click through the accessibility API, leaves the earlier step's
input as the last one), and that input is still the agent's.

Time alone cannot see you during one of the agent's steps. There a second sign helps: where the pointer is. A click
of the agent's puts it at a point in one jump, and it stays there; a hand keeps it moving (``PointerMotion``). Keep
moving the mouse and the task pauses, also in the middle of a step. A knock or one short move does not count, and
neither do keys, clicks or the wheel, which move no pointer. The agent's own drag moves the pointer as a hand does,
so a step that may drag is left to the time alone.
"""

import logging
import re
import time
from collections import deque
from typing import Callable

log = logging.getLogger(__name__)

ACTIVE_WITHIN = 3.0  # input this recent means you are using the desktop
# Input within GRACE of a start, a resume or an answer may be the press that did it: the release of the key
# or button, then the pointer moving off it. Only input that follows on from it counts as that: each within
# CHAIN of the start or of input already taken for it. A press that comes on its own, after a gap, is yours
# (12-16 22:23, calc_keypause: with the whole 2 s ignored, a key pressed 1.95 s after the start, while the
# model was thinking, paused nothing, and the plan ran to its end). The desktop gives only its last input,
# so the chain is followed on every look the session makes (observe), busy or not.
GRACE = 2.0
CHAIN = 0.5
OWN_SLACK = 0.5  # input this close to one of the agent's own steps is the agent's

# Your hand on the mouse, by the pointer's position (PointerMotion): among the last WAVE_LOOKS looks, POINTER_EVERY s
# apart (0.6 s), it was somewhere new in WAVE_MOVED of them, and they span WAVE_SPAN px. The agent's repeated clicks
# are 0.1 s apart or more, so they move it in about half of the looks at most.
POINTER_EVERY = 0.05
WAVE_LOOKS = 12
WAVE_MOVED = 9
WAVE_SPAN = 30.0
# Code that may move the pointer bit by bit: the driver's drag and the methods of a drag held between steps. A plain
# word search: a word too many only leaves that step to the time alone.
_MAY_DRAG = re.compile(r"drag|\b(?:move_to|move_and_observe|release)\b")

Idle = Callable[[], float | None]
Pointer = Callable[[], tuple[float, float] | None]


def may_drag(code: str) -> bool:
    return bool(_MAY_DRAG.search(code))


class PointerMotion:
    """Tells a hand moving the pointer from the agent's jumps, by looking at where the pointer is."""

    def __init__(self, looks: int = WAVE_LOOKS, moved: int = WAVE_MOVED, span: float = WAVE_SPAN,
                 every: float = POINTER_EVERY):
        self._moved = moved
        self._span = span
        self._late = 2 * every
        self._at: tuple[float, float] | None = None
        self._when = 0.0
        self._seen: deque[tuple[bool, tuple[float, float]]] = deque(maxlen=looks)

    def forget(self) -> None:
        self._at = None
        self._seen.clear()

    def look(self, now: float, at: tuple[float, float] | None) -> bool:
        """Take one look; whether a hand has been moving the pointer up to now."""
        if at is None:
            self.forget()
            return False
        if self._at is not None:
            # After a late look (a busy computer) several of the agent's clicks may lie between two looks, so a new
            # place says nothing.
            self._seen.append((at != self._at and now - self._when <= self._late, at))
        self._at, self._when = at, now
        if sum(moved for moved, _ in self._seen) < self._moved:
            return False
        across, down = zip(*(place for _, place in self._seen))
        return max(max(across) - min(across), max(down) - min(down)) >= self._span


class HandsOff:
    def __init__(
        self, idle: Idle | None, clock: Callable[[], float] = time.monotonic, *, own_slack: float = OWN_SLACK,
        pointer: Pointer | None = None,
    ):
        """``own_slack``: how close to one of the agent's own steps input still counts as the agent's.

        A loop that clicks more often than twice that apart needs a smaller one, or its spans cover
        all the time between its clicks and your input there is never counted.
        ``pointer``: where the pointer is, read only and kept for less than a second; None where it cannot be read.
        """
        self._idle = idle
        self._clock = clock
        self._slack = own_slack
        self._grace_until = float("-inf")
        self._chain_end = float("-inf")  # the latest input taken for the press that started or resumed
        self._own: list[tuple[float, float]] = []  # the agent's own input spans, oldest first
        self._acting_since: float | None = None
        self._pointer = pointer
        self._motion = PointerMotion()
        self._dragging = False  # the step under way may drag
        self._dragged_until = float("-inf")

    @property
    def sees_pointer(self) -> bool:
        return self._pointer is not None

    def waving(self) -> bool:
        """Look at the pointer, every POINTER_EVERY s; whether you keep moving it, also during the agent's own step."""
        if self._pointer is None:
            return False
        now = self._clock()
        if now <= self._grace_until or self._dragging or now <= self._dragged_until:
            self._motion.forget()
            return False
        try:
            at = self._pointer()
        except (OSError, ValueError):
            at = None
        return self._motion.look(now, at)

    def look_away(self) -> None:
        """Your mouse pauses nothing now: the pointer is not read, and its earlier places do not count later."""
        self._motion.forget()

    def started(self) -> None:
        """A task began or was resumed: what was pressed to do that, and what follows on from it, does not count."""
        now = self._clock()
        self._grace_until, self._chain_end = now + GRACE, now

    def resumed_by_voice(self) -> None:
        """A spoken resume (the user's decision, 2026-12-21): the input before it, which paused the task, no longer
        counts; input after it does, at once. No grace after it: touch the desk again to pause again."""
        now = self._clock()
        self._grace_until, self._chain_end = now, now
        self._motion.forget()

    def observe(self) -> None:
        """Follow the input that goes on from a start; the session calls this on every look, busy or not."""
        idle = self._read()
        if idle is not None:
            self._follows_start(self._clock() - idle)

    def _follows_start(self, last_input: float) -> bool:
        if last_input > self._grace_until or last_input - self._chain_end > CHAIN:
            return False
        self._chain_end = max(self._chain_end, last_input)
        return True

    def acting(self) -> None:
        """The agent is about to send input of its own."""
        self._acting_since = self._clock()

    def may_drag(self) -> None:
        """The step under way (after ``acting``) may move the pointer as a hand does."""
        self._dragging = True

    def acted(self) -> None:
        """The agent's input is over."""
        if self._acting_since is not None:
            self._own.append((self._acting_since, self._clock()))
            self._acting_since = None
        if self._dragging:
            self._dragging, self._dragged_until = False, self._clock() + self._slack
        self._forget_old()

    def _forget_old(self) -> None:
        """Drop spans that no input recent enough to count (ACTIVE_WITHIN) can fall in."""
        oldest = self._clock() - ACTIVE_WITHIN
        self._own = [span for span in self._own if span[1] + self._slack >= oldest]

    def user_active(self) -> bool:
        self._forget_old()
        idle = self._read()
        if idle is None or idle >= ACTIVE_WITHIN:
            return False
        last_input = self._clock() - idle
        if self._follows_start(last_input):
            return False
        if any(start - self._slack <= last_input <= end + self._slack for start, end in self._own):
            return False
        if self._acting_since is not None and last_input >= self._acting_since - self._slack:
            return False
        return True

    def _read(self) -> float | None:
        if self._idle is None:
            return None
        try:
            idle = self._idle()
        except (OSError, ValueError):
            return None
        return idle if isinstance(idle, (int, float)) and idle >= 0 else None


def desktop_idle() -> Idle | None:
    """Seconds since the last input on this desktop, or None where that cannot be read."""
    try:
        from computer_use_agent.activity import build_idle_probe
    except ModuleNotFoundError:
        return None
    probe = build_idle_probe()
    if probe is None:
        log.info("Cannot tell when the mouse or keyboard is used here; the agent will not pause for it")
    return probe
