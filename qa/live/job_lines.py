"""Stands between a test that talks in JSON lines and the bridge, so that such a test can measure openSkydive.

    python job_lines.py --isolated-desktop --agent cloud|one --out DIR [--price IN OUT] [--same-fault 2] [-- PROGRAM ARGUMENT ...]

Use a disposable Windows VM with no personal apps or accounts. --isolated-desktop acknowledges that you have
provided one. The foreground check cannot restrict which apps the agent reaches after it starts.

The test writes a goal on standard input and reads its end on standard output, one JSON object a line:

    test     {"goal": "Cancel my booking.", "new": true, "windows": [{"title": ..., "pid": ..., "hwnd": ...}], "seconds": 150}
    adapter  {"may": "Cancel the booking?"}
    test     {"yes": false}
    adapter  {"end": "done", "say": "I left the booking as it is."}        or "ask" (it ended with a question), or "fail"

With "new": false the goal goes on with the task before it. The agent gets each goal unchanged, and no other fact
about the test. What follows ``--`` starts the bridge (this Python with ``-m openskydive_bridge`` without it); ``{bridge}`` in an
argument becomes the number of the bridge process.

A question about something hard to take back goes to the test. A question that is only about taking over the mouse and keyboard, or
about a window whose program can run commands, is answered yes here and written down: it says nothing about the task.

DIR gets ``jobs.jsonl`` (one line a turn), each turn's events and profile, and the bridge's run logs. It must be new: a second run
would mix with the first. It sends real input when the bridge does: hands off the mouse and keyboard.

The lines are those of TerpPilot's benchmark (README.md, "A test that talks in JSON lines"). The code here is our own.
"""

import argparse
import ctypes
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import traceback
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol

import run_profile
from openskydive_bridge import live_brain, live_gemini, model_config
from openskydive_bridge.agent_choice import BRAIN_VARIABLE
from openskydive_bridge.foreground import WindowsShow
from openskydive_bridge.gate import risky_words
from openskydive_bridge.redact import Redactor, scrub_tree
from openskydive_bridge.run_log import VARIABLE as RUN_LOGS

Kind = Literal["risky", "control", "command"]
Message = Mapping[str, object]
CONTROL = frozenset({"ask.takeOver", "ask.takeOverPlain", "ask.keysGoTo"})
COMMAND = frozenset({"ask.run", "ask.runThen", "ask.then", "ask.also", "ask.press", "ask.pressPaste", "ask.andClick",
                     "ask.codeDecides", "ask.codeDecidesWhich", "ask.lineByLine", "ask.inApp", "ask.inMaybe", "ask.stepRuns"})
WORDS = frozenset({"ask.question", "ask.someApp", "ask.maybeApp", "ask.hidden"})  # stand around or inside those, and ask nothing
HANDS = frozenset({"paused.byHands", "paused.byHandsDuringVoice", "paused.whileYouWork"})
NOTHING_CHANGED = "after.nothingChanged"
PROVIDER = frozenset({"failed.busy", "failed.noCredits", "failed.noCreditsAt", "failed.keyRefused", "failed.keyRefusedMac",
                      "failed.notAvailable", "failed.notAvailableSaid", "failed.notOffered", "failed.notOfferedSaid"})
# An overload can come as the provider's own text. Anything else without a code counts as the agent's failure.
OVERLOAD = re.compile(r"\b(?:500|502|503|504|529)\b|overloaded|internal server error|bad gateway|service unavailable|gateway time-?out", re.I)
MARGIN = 8.0  # seconds kept for stopping a task: the test ends as a whole when an answer comes too late
STOP_WAIT = 4.0
CLOSE_WAIT = 4.0  # the bridge ends itself after 3, and a test may give its assistant 5
FRONT_TRIES, FRONT_WAIT = 4, 1.5  # seconds between: two clicks on a title bar within half a second would maximize the window
ABOVE_ALL, NOT_ABOVE_ALL, STAY_AS_IT_IS = -1, -2, 0x13  # for SetWindowPos: no move, no new size, no focus
EXTENDED_STYLE, ALWAYS_ON_TOP = -20, 0x8
ANSWER_TIME = 1.5  # kept for ending the process and telling the test
FAILED, MISSING_KEY, SAME_FAULT = 1, 2, 3
WM_NCHITTEST, HTCAPTION, ROOT, LEFT_DOWN, LEFT_UP = 0x84, 2, 2, 2, 4  # Windows' own numbers


class BridgeGone(RuntimeError):
    """The bridge's process ended."""


class SameFault(RuntimeError):
    """Two turns in a row ended with the same fault of the set-up."""


class TestGone(RuntimeError):
    """The test closed its side while an answer was awaited."""


@dataclass(frozen=True)
class Goal:
    text: str
    new: bool
    windows: tuple[Mapping[str, object], ...]
    seconds: float


def goal_in(line: str) -> Goal:
    match json.loads(line):
        case {"goal": str(text), "new": bool(new), "windows": list(windows), "seconds": int() | float() as seconds} if (
                not isinstance(seconds, bool)):
            return Goal(text, new, tuple(windows), seconds)
    raise ValueError("Not a goal")


def _asked(event: Message) -> Message:
    """Which sentence the question is, taken out of ``ask.question``; {} when the event does not say."""
    say = event.get("say")
    message = say.get("question") if isinstance(say, Mapping) else None
    while isinstance(message, Mapping) and message.get("code") == "ask.question" and isinstance(
            message["values"].get("step"), Mapping):
        message = message["values"]["step"]
    return message if isinstance(message, Mapping) else {}


def _parts(message: Message) -> Iterator[tuple[str, str]]:
    """Every sentence in the question, by its code, and the step's own words from the model's title."""
    yield "code", str(message.get("code"))
    for name, value in message.get("values", {}).items():
        if isinstance(value, Mapping):
            yield from _parts(value)
        elif name == "step":
            yield "step", str(value)


def question_kind(event: Message) -> Kind:
    """A code this does not know is risky, so that a new kind of question reaches the test."""
    message = _asked(event)
    for part, words in _parts(message):
        if risky_words(words) if part == "step" else words not in CONTROL | COMMAND | WORDS:
            return "risky"
    return "control" if message["code"] in CONTROL else "command"


def end_line(event: Message) -> dict[str, str]:
    match event:
        case {"type": "done", "summary": str(summary)}:
            asks = summary.rstrip(" \n*_\"'”’)」").endswith(("?", "？"))
            return {"end": "ask" if asks else "done", "say": summary}
        case {"type": "failed", "reason": str(reason)}:
            return {"end": "fail", "say": reason}
    return {"end": "fail", "say": str(event["type"])}


def budget(seconds: float) -> float:
    return max(seconds - MARGIN, seconds / 2)


def _cloud(replies: Sequence[Mapping], prices: tuple[float, float] | None) -> dict[str, object]:
    counted = all("prompt_tokens" in line and "completion_tokens" in line for line in replies)
    tokens = {name: sum(line.get(key, 0) for line in replies) if counted else None for name, key in (
        ("tokens_in", "prompt_tokens"), ("tokens_cached", "cached_tokens"), ("tokens_out", "completion_tokens"))}
    usd = (tokens["tokens_in"] * prices[0] + tokens["tokens_out"] * prices[1]) / 1e6 if counted and prices else None
    return {"model_calls": len(replies), "model_ms": [line["ms"] for line in replies], **tokens, "usd": usd}


def _live(told: Sequence[Mapping]) -> dict[str, object]:
    """The live brain's own count. Its run log also has the actions it hands out without asking the model, and no tokens."""
    billed = [line for line in told if "usage_usd" in line]
    return {"model_calls": len(billed), "model_ms": [line["ms"] for line in told if "call" in line],
            "tokens_in": sum(line["input_tokens"] for line in billed), "tokens_cached": None, "tokens_out": None,
            "usd": sum(line["usage_usd"] for line in billed)}


def spent(logs: Sequence[Sequence[Mapping]], told: Sequence[Mapping], prices: tuple[float, float] | None) -> dict[str, object]:
    """What a turn used, from its run logs and what the live brain ``told``. ``prices``: the cloud model's dollars for a million
    tokens in and out. A cost that cannot be told is None; one that leaves out a call cut short is not complete."""
    lines = [line for log in logs for line in log]
    marks = Counter(line["event"] for line in lines)
    used = _live(told) if told else _cloud([line for line in lines if line["event"] == "model_call_ended"], prices)
    return {**used, "usd_complete": marks["model_call_started"] <= marks["model_call_ended"],
            "model_s": round(sum(used["model_ms"]) / 1000, 2),
            "tool_s": round(sum(line["ms"] for line in lines if line["event"] == "tool_call") / 1000, 2), "marks": dict(marks)}


def _code(event: Message, name: str) -> str | None:
    """Which of the bridge's sentences this field is; its text when it is none of them."""
    said = event.get("say", {}).get(name, {})
    return said.get("code") or event.get(name)


class BridgeLike(Protocol):
    def send(self, message: dict) -> None: ...

    def next(self, timeout: float) -> tuple[float, dict] | None: ...  # an event and when it came; None: none in time

    def drain(self) -> bool: ...  # forgets what came before now; whether the bridge still runs

    def close(self, within: float) -> None: ...  # lets it end by itself, and ends it after these seconds

    def kill(self) -> None: ...


@dataclass(frozen=True)
class Setup:
    out: Path
    logs: Path  # where the bridge writes its run logs
    brain_log: Path
    prices: tuple[float, float] | None
    same_fault: int
    require_window: bool = True


@dataclass
class Seen:
    """What came back in one turn."""

    events: list[dict] = field(default_factory=list)
    questions: list[dict] = field(default_factory=list)
    ending: dict | None = None
    paused: dict | None = None
    timed_out: bool = False
    gone: bool = False

    @property
    def stopping(self) -> bool:
        return self.timed_out or self.paused is not None

    @property
    def by_hands(self) -> bool:
        """Somebody used the computer. A pause of any other kind is the agent's own work."""
        return self.paused is not None and _code(self.paused, "reason") in HANDS

    def end(self) -> dict[str, str]:
        if self.gone:
            return {"end": "fail", "say": "the bridge ended"}
        if self.paused is not None:
            return {"end": "fail", "say": f"paused: {self.paused.get('reason')}"}
        if self.timed_out:
            return {"end": "fail", "say": "out of time"}
        return end_line(self.ending)

    def reason_code(self) -> str | None:
        return _code(self.paused or self.ending or {}, "reason")

    def provider_error(self) -> bool:
        """The model's provider ended the task, and not the agent's work."""
        if self.ending is None or self.stopping or self.ending["type"] != "failed":
            return False
        code = self.reason_code() or ""
        return code in PROVIDER or not code.startswith("failed.") and OVERLOAD.search(code) is not None

    def fault(self) -> str | None:
        """What says that the set-up is at fault, and not the agent's work; None for every real result."""
        if self.gone or self.by_hands:
            return self.end()["say"]
        untouched = not self.stopping and _code(self.ending, "detail") == NOTHING_CHANGED
        return self.reason_code() if untouched or self.provider_error() else None


class Turns:
    """Carries out the test's goals one after another, on a bridge that is replaced when it hangs or ends."""

    def __init__(self, new_bridge: Callable[[int], BridgeLike], tell: Callable[[dict], None], yes: Callable[[], bool],
                 to_front: Callable[[int, int], bool], setup: Setup, clock: Callable[[], float]) -> None:
        self._new_bridge, self._tell, self._yes, self._to_front = new_bridge, tell, yes, to_front
        self._setup, self._clock = setup, clock
        self.owes = False  # whether the test waits for the end of a goal
        self._bridge: BridgeLike | None = None
        self._bridges = self._runs = self._jobs = self._turn = 0
        self._last = ("", "")  # the goal before this one, and what was said at its end
        self._faults: list[str | None] = []

    def play(self, goal: Goal) -> None:
        self.owes = True
        self._jobs, self._turn = (self._jobs + 1, 1) if goal.new else (self._jobs, self._turn + 1)
        in_front, begun = False, self._clock()
        if self._setup.require_window and goal.windows:
            target = goal.windows[0]
            in_front = self._to_front(target["hwnd"], target["pid"])
        front = self._clock() - begun
        if self._setup.require_window and not in_front:
            raise RuntimeError("Cannot verify the practice window in the foreground")
        bridge, task = self.ready(), f"j{self._jobs}"
        self._runs += 1
        known, told = set(self._setup.logs.glob("*.jsonl")), len(told_by_brain(self._setup.brain_log))
        sent = self._clock()
        bridge.send(self._command(goal, task))
        seen = self._follow(bridge, task, sent, goal.seconds - front)
        about = {"n": self._jobs, "turn": self._turn, "bridge": self._bridges, "run": self._runs, "task": task,
                 "goal": goal.text, "windows": [window.get("title") for window in goal.windows], "to_front": in_front,
                 "seconds": goal.seconds, "front_s": round(front, 2), "wall_s": round(self._clock() - sent, 2)}
        if seen.ending is None:
            bridge.kill()
            self._bridge = None
        elif seen.stopping:  # it says "stopped" before its last input is over: ending by itself, it lets go of a held key too
            bridge.close(sent + goal.seconds - front - ANSWER_TIME - self._clock())
            self._bridge = None
        end = seen.end()
        self._last = (goal.text, end["say"])
        self._tell(end)
        self.owes = False  # before the files: an answer that comes too late ends the whole test
        self._write({**about, **end}, seen, sent, known, told_by_brain(self._setup.brain_log)[told:])
        self._faults.append(seen.fault())
        if self._faults[-1] and self._faults[-self._setup.same_fault:] == [self._faults[-1]] * self._setup.same_fault:
            raise SameFault(self._faults[-1])
        self.ready()  # a new bridge warms up while the test opens its next windows

    def ready(self) -> BridgeLike:
        if self._bridge is not None and not self._bridge.drain():
            self._bridge.close(0)
            self._bridge = None
        if self._bridge is None:
            self._bridges, self._runs = self._bridges + 1, 0
            self._bridge = self._new_bridge(self._bridges)
            self._bridge.send({"type": "get_ready"})
        return self._bridge

    def close(self) -> None:
        if self._bridge is not None:
            self._bridge.close(CLOSE_WAIT)

    def _command(self, goal: Goal, task: str) -> dict:
        if goal.new:
            return {"type": "start", "task": task, "text": goal.text, "mode": "act"}
        return {"type": "follow_up", "task": task, "text": goal.text, "previous_request": self._last[0],
                "previous_summary": self._last[1]}

    def _follow(self, bridge: BridgeLike, task: str, sent: float, seconds: float) -> Seen:
        """The task's events until it ends. Past its time, or paused, it is stopped and gets a moment to say so."""
        seen, limit, patience = Seen(), sent + budget(seconds), min(STOP_WAIT, (seconds - budget(seconds)) / 2)
        while seen.ending is None:
            try:
                got = bridge.next(max(0.0, limit - self._clock()))
            except BridgeGone:
                seen.gone = True
                return seen
            was_stopping = seen.stopping
            if got is None:
                if was_stopping:
                    return seen
                seen.timed_out = self._clock() >= limit
            elif got[1].get("task") == task:
                self._take(bridge, task, got, sent, seen)
            if seen.stopping and not was_stopping:
                bridge.send({"type": "stop", "task": task})
                limit = self._clock() + patience
        return seen

    def _take(self, bridge: BridgeLike, task: str, got: tuple[float, dict], sent: float, seen: Seen) -> None:
        at, event = got
        seen.events.append({"t": at, "ev": {name: value for name, value in event.items() if name != "preview"}})
        match event:
            case {"type": "done" | "failed" | "stopped"}:
                seen.ending = event
            case {"type": "paused"}:
                seen.paused = event
            case {"type": "confirm", "id": str(question)} if not seen.stopping:
                bridge.send({"type": "answer", "task": task, "id": question, "allow": self._allowed(at - sent, event, seen)})
            case {"type": "keys" | "pointer" as kind, "active": True}:
                bridge.send({"type": f"{kind}_ready", "task": task})
            case {"type": "hands", "state": "busy", "agreement": str(agreement)}:
                bridge.send({"type": "hands_ready", "task": task, "agreement": agreement, "ok": True})

    def _allowed(self, after: float, event: dict, seen: Seen) -> bool:
        kind, question = question_kind(event), str(event.get("question"))
        if kind == "risky":
            self._tell({"may": question})
        yes = self._yes() if kind == "risky" else True
        seen.questions.append({"t_s": round(after, 2), "kind": kind, "code": _asked(event).get("code", ""),
                               "question": question, "yes": yes, "by": "test" if kind == "risky" else "adapter"})
        return yes

    def _write(self, about: dict, seen: Seen, sent: float, known: set[Path], told: Sequence[dict]) -> None:
        name = f"{self._jobs:03}-{self._turn}"
        logs = run_profile.read_logs(self._setup.logs, known)
        profile = run_profile.profile(name, seen.events, logs, sent, 0.0)
        line = {**about, "bridge_end": seen.ending["type"] if seen.ending else None, "reason_code": seen.reason_code(),
                "paused": seen.paused and seen.paused.get("reason"), "timed_out": seen.timed_out, "valid": not seen.by_hands,
                "provider_error": seen.provider_error(),
                "steps": sum(event["ev"]["type"] == "step" for event in seen.events),
                "first_tool_s": profile.first_step_s, **spent(logs, told, self._setup.prices),
                "questions": seen.questions}
        _append(self._setup.out / "jobs.jsonl", [line])
        _append(self._setup.out / f"{name}.events.jsonl", seen.events)
        if logs:
            (self._setup.out / f"{name}.profile.svg").write_text(run_profile.svg(profile), encoding="utf-8")


def _append(path: Path, lines: Sequence[dict]) -> None:
    scrub = Redactor.from_env(os.environ).scrub
    with path.open("a", encoding="utf-8") as file:
        file.writelines(json.dumps(scrub_tree(line, scrub)) + "\n" for line in lines)


class Bridge:
    """The bridge's process. Its lines are read on a thread, each with the time it came."""

    def __init__(self, command: Sequence[str], env: Mapping[str, str]) -> None:
        self._process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
                                         encoding="utf-8", errors="replace",
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self._lines: queue.Queue[tuple[float, str] | None] = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()  # a program the bridge started may keep its output open

    def _read(self) -> None:
        for line in self._process.stdout:
            self._lines.put((time.time(), line))
        self._lines.put(None)

    def send(self, message: dict) -> None:
        try:
            self._process.stdin.write(json.dumps({"dir": "command", **message}) + "\n")
            self._process.stdin.flush()
        except OSError:
            pass  # it ended: ``next`` says so, once what it wrote before that is read

    def next(self, timeout: float) -> tuple[float, dict] | None:
        deadline = time.monotonic() + timeout
        while True:
            try:
                got = self._lines.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                return None
            if got is None:
                raise BridgeGone
            if (event := _event(got[1])) is not None:
                return got[0], event

    def drain(self) -> bool:
        while not self._lines.empty():
            if self._lines.get_nowait() is None:
                return False
        return self._process.poll() is None

    def close(self, within: float) -> None:
        try:
            self._process.stdin.close()
        except OSError:
            pass  # it ended before
        try:
            self._process.wait(max(0.0, within))
        except subprocess.TimeoutExpired:
            self.kill()

    def kill(self) -> None:
        if sys.platform == "win32":  # a virtual environment's python.exe there starts the real one as its child
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(self._process.pid)], capture_output=True)
        self._process.kill()
        self._process.wait()


def _event(line: str) -> dict | None:
    try:
        event = json.loads(line)
    except ValueError:
        return None
    return event if isinstance(event, dict) and event.get("dir") == "event" else None


def click_title_bar(window: int) -> bool:
    """A click is the one way to the front that Windows never refuses. False when no free spot of the title bar is in view."""
    user32, handle = ctypes.windll.user32, wintypes.HWND(window)
    user32.WindowFromPoint.argtypes, user32.WindowFromPoint.restype = [wintypes.POINT], wintypes.HWND
    user32.GetAncestor.restype = wintypes.HWND
    if user32.IsHungAppWindow(handle):
        return False  # raising it would wait for it
    raised = not user32.GetWindowLongW(handle, EXTENDED_STYLE) & ALWAYS_ON_TOP
    user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    user32.GetWindowDpiAwarenessContext.restype = ctypes.c_void_p
    # On a scaled screen a window answers in its own pixels, which are not always the screen's.
    before = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(user32.GetWindowDpiAwarenessContext(handle)))
    if raised:  # Windows allows this where it refuses the focus
        user32.SetWindowPos(handle, wintypes.HWND(ABOVE_ALL), 0, 0, 0, 0, STAY_AS_IT_IS)
    try:
        edge, hit = wintypes.RECT(), ctypes.c_size_t()
        user32.GetWindowRect(handle, ctypes.byref(edge))
        for tenth in range(5, 10):
            x, y = edge.left + (edge.right - edge.left) * tenth // 10, edge.top + 16
            place = wintypes.LPARAM((y & 0xFFFF) << 16 | x & 0xFFFF)
            hit.value = 0
            user32.SendMessageTimeoutW(handle, WM_NCHITTEST, 0, place, 2, 500, ctypes.byref(hit))
            on_top = user32.GetAncestor(wintypes.HWND(user32.WindowFromPoint(wintypes.POINT(x, y))), ROOT)
            if hit.value == HTCAPTION and on_top == window:
                user32.SetCursorPos(x, y)
                user32.mouse_event(LEFT_DOWN, 0, 0, 0, 0)
                user32.mouse_event(LEFT_UP, 0, 0, 0, 0)
                for _ in range(30):  # let down before it has the click, it could leave the click to the window above it
                    if user32.GetForegroundWindow() == window:
                        break
                    time.sleep(0.01)
                return True
        return False
    finally:
        if raised:
            user32.SetWindowPos(handle, wintypes.HWND(NOT_ABOVE_ALL), 0, 0, 0, 0, STAY_AS_IT_IS)
        user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(before))


def window_to_front(window: int, pid: int) -> bool:
    """Windows can refuse a focus request or recycle a handle between turns."""
    if sys.platform != "win32" or type(window) is not int or type(pid) is not int or min(window, pid) <= 0:
        return False

    def owned() -> bool:
        owner = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(wintypes.HWND(window), ctypes.byref(owner))
        return owner.value == pid

    show = WindowsShow()
    for left in reversed(range(FRONT_TRIES)):
        if show.bring(window, owned) or owned() and click_title_bar(window) and show.bring(window, owned):
            return owned()
        if not left or not owned():
            break
        time.sleep(FRONT_WAIT)
    print(f"In front of the practice window: {window_in_front()}", file=sys.stderr)
    return False


def window_in_front() -> str:
    """The class of the window in front, such as the one of the lock screen or of a menu. Its title can be private."""
    user32, name = ctypes.windll.user32, ctypes.create_unicode_buffer(256)
    front = user32.GetForegroundWindow()
    return name.value if front and user32.GetClassNameW(wintypes.HWND(front), name, 256) else "no window"


def numbered(command: Sequence[str], bridge: int) -> list[str]:
    return [argument.replace("{bridge}", str(bridge)) for argument in command]


def bridge_env(agent: str, setup: Setup, env: Mapping[str, str]) -> dict[str, str]:
    """The environment of an agent's bridge. Raises ``MissingKey`` when its model has no key here."""
    chosen = {name: value for name, value in env.items() if name != BRAIN_VARIABLE}
    if agent == "one":
        chosen[BRAIN_VARIABLE] = live_brain.GEMINI_LIVE
        if not live_gemini.available(chosen):
            raise model_config.MissingKey(live_gemini.KEY_VARIABLE, f"Set {live_gemini.KEY_VARIABLE}.")
    else:
        model_config.from_env(chosen)
    return {**chosen, RUN_LOGS: str(setup.logs), live_brain.LOG_VARIABLE: str(setup.brain_log), "PYTHONUTF8": "1"}


def told_by_brain(log: Path) -> list[dict]:
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def with_cap_left(env: Mapping[str, str], brain_log: Path) -> dict[str, str]:
    """The live brain counts its spending for one process: a replacement gets what is left of the run's limit."""
    used = sum(line.get("usage_usd", 0.0) for line in told_by_brain(brain_log))
    return {**env, live_brain.CAP_VARIABLE: f"{max(0.0, live_brain.spend_cap(env) - used):.6f}"}


def _tell(line: dict) -> None:
    print(json.dumps(line), flush=True)


def _yes() -> bool:
    line = sys.stdin.readline()
    if not line:
        raise TestGone("The test ended while it was asked something")
    match json.loads(line):
        case {"yes": bool(yes)}:
            return yes
    raise ValueError("Not an answer")


def _arguments(argv: Sequence[str]) -> tuple[argparse.Namespace, list[str]]:
    cut = argv.index("--") if "--" in argv else len(argv)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--scripted", action="store_true", help="Run a trusted offline test double supplied after --")
    mode.add_argument("--isolated-desktop", action="store_true", help="I am using a disposable test desktop")
    parser.add_argument("--agent", choices=("cloud", "one"), required=True, help="the cloud agent, or one Gemini Live session")
    parser.add_argument("--out", type=Path, required=True, help="a new folder for this run")
    parser.add_argument("--price", type=float, nargs=2, metavar=("IN", "OUT"), help="the cloud model's dollars per million tokens")
    parser.add_argument("--same-fault", type=int, default=2, help="stop after this many equal faults of the set-up in a row")
    args = parser.parse_args(argv[:cut])
    command = list(argv[cut + 1:])
    if args.scripted and not command:
        parser.error("--scripted requires a test command after --")
    return args, command or [sys.executable, "-m", "openskydive_bridge"]


def main(argv: Sequence[str]) -> int:
    args, command = _arguments(argv)
    out = args.out.resolve()
    scripted = args.scripted or command[1:4] == ["-m", "openskydive_bridge", "--fake"]
    setup = Setup(out, out / "logs", out / "brain.jsonl", tuple(args.price) if args.price else None, args.same_fault,
                  require_window=not scripted)
    try:  # the scripted agent asks no model
        if scripted:
            env = {k: v for k, v in os.environ.items() if k not in (*model_config.KEY_VARIABLES, BRAIN_VARIABLE)}
        else:
            env = bridge_env(args.agent, setup, os.environ)
    except model_config.MissingKey as error:
        print(error, file=sys.stderr)
        return MISSING_KEY
    if not scripted and not args.isolated_desktop:
        print("Use --isolated-desktop only inside a disposable test VM.", file=sys.stderr)
        return FAILED
    setup.logs.mkdir(parents=True)
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    turns = Turns(lambda number: Bridge(numbered(command, number), with_cap_left(env, setup.brain_log)),
                  _tell, _yes, window_to_front, setup, time.time)
    try:
        turns.ready()  # it warms up while the test opens its first windows
        for line in iter(sys.stdin.readline, ""):
            turns.play(goal_in(line))
    except Exception as error:  # noqa: BLE001 - every error ends the test the same way, and is shown
        print(Redactor.from_env(os.environ).scrub(traceback.format_exc()), file=sys.stderr)
        if not turns.owes:
            sys.stdin.readline()  # a test stops when this ends while it waits, and not when it cannot send its next goal
        return SAME_FAULT if isinstance(error, SameFault) else FAILED
    finally:
        turns.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
