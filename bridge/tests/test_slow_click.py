"""qa/live/slow_click.py: a click that an app answers late or loses, with the real brain and a pretend window."""

import asyncio
import base64
import io
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("httpx", reason="httpx comes with the agent and the mcp and gpt-live extras")
pytest.importorskip("numpy", reason="qa/live's scripts need it")

from PIL import Image  # noqa: E402

from openskydive_bridge import live_brain  # noqa: E402
from openskydive_bridge.preamble import _PREAMBLES  # noqa: E402

from . import live_path  # noqa: E402, F401 - makes qa/live importable
from .test_live_brain import SYSTEM, TOOLS, result  # noqa: E402
import slow_click  # noqa: E402
from slow_click import LATE_S, TASK, TITLE, Shop, Shopper, decide, first_look_s, judge, trials  # noqa: E402

THINKS_S = 0.6  # how long the model takes to answer
LISTS_S, PICTURES_S = 0.8, 0.2  # how long the driver takes for the window's list and then for its picture
FOCUS = "(reports focus) "


GREEN = (32, 192, 64)


def picture(mugs: int, under_the_pointer: bool = False, note: bool = False) -> str:
    """The page as the driver pictures it: green once a mug shows, its button in another colour under the pointer. ``note``:
    a small green one below the button."""
    out, page = io.BytesIO(), Image.new("RGB", (100, 100), GREEN if mugs else (250, 250, 250))
    if note:
        page.paste(GREEN, (40, 70, 60, 90))
    page.paste((180, 200, 220) if under_the_pointer else (238, 238, 238), (10, 40, 40, 55))
    page.putpixel((99, 99), (mugs, 0, 0))
    page.save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode()


class Window:
    """The mug shop as the driver shows it, on a clock of its own that only sleeps, reads and answers move.

    ``windows``: a click ends with a picture of its own there, half a second after it. The driver sends it with the read's
    when the two differ. ``note_until``: all that ever shows is a note, until so long after the first click."""

    def __init__(self, counts: bool, after: float, windows: bool = False, reacts: bool = False, note_until: float = 0.0) -> None:
        self.now, self.mugs, self.reacts, self.note_until = 0.0, 0, reacts, note_until
        self.first_counts, self.after, self.windows = counts, after, windows
        self.clicked: list[float] = []
        self.listed: dict[int, str] = {}  # what the last read listed
        self.pictures: list[str] = []  # those of the call that runs

    def _shown(self) -> int:
        return self.mugs if self.clicked and self.now >= self.clicked[0] + self.after and not self.note_until else 0

    def _click(self) -> str:
        self.mugs += bool(self.clicked) or self.first_counts
        self.clicked.append(self.now)
        if self.windows:
            self.now += 0.5
            self._take_picture()
        return "Action [dispatched]: #1 Window 0 / click.\n"

    def _read(self, full: bool) -> str:
        clicked = bool(self.clicked)
        listed = {3: f"web area {'' if clicked else FOCUS}Slow mug shop", 4: f"text Mugs: {self._shown()}",
                  5: f"button {FOCUS if clicked else ''}Add a mug"}
        self.now += LISTS_S
        before, self.listed = self.listed, listed
        self._take_picture()
        if full or not before:
            return "Tree: full\n" + "\n".join(f"\t{number} {words}" for number, words in listed.items())
        changed = [f"~\t{number} {words}" for number, words in listed.items() if before.get(number) != words]
        return "\n".join(["Tree: diff", *changed]) if changed else "Tree: unchanged"

    def _take_picture(self) -> None:
        self.now += PICTURES_S
        noted = bool(self.clicked) and self.now < self.clicked[0] + self.note_until
        taken = picture(self._shown(), self.reacts and bool(self.clicked), noted)
        self.pictures = [*(p for p in self.pictures if p != taken), taken]

    def run(self, code: str) -> tuple[str, list[str]]:
        """What the driver answers to this code: its text and the pictures it took."""
        if "list_apps" in code:
            return f"app=2 'chrome' (running) · 1 window '{TITLE}'", []
        said, self.pictures = "", []
        for line in code.splitlines():
            if re.search(r"\.click\(|perform_action", line):
                said += self._click()
            elif line.startswith("time.sleep("):
                self.now += float(line[11:-1])
            elif line.strip().startswith("app.read(") and "Tree:" not in said:
                if 'view="image"' in line:
                    self._take_picture()
                    said += "Image: window 100x100 px"
                else:
                    said += self._read("full=True" in line)
        return said, self.pictures


def answered(call_id: str, text: str, pictures: list[str]) -> list[dict]:
    """The agent's history after a call, with all its pictures in one message."""
    history = result(call_id, text)
    if pictures:
        head = "Image loaded from mcp: Image 1.1" if len(pictures) == 1 else "Images loaded by tool results:\n1. Image 1.1"
        images = [{"type": "image_url", "image_url": {"url": "data:image/png;base64," + p}} for p in pictures]
        history.append({"role": "user", "content": [{"type": "text", "text": head}, *images]})
    return history


async def shop(window: Window, at: list[int] | None) -> list[str]:
    """Runs the task to its end. Returns all that the model was told in words."""
    model, told = Shopper(), []
    model.at = at
    brain = live_brain.LiveBrain(model.env, live_brain.wires(model.env, None))
    history, asked = [SYSTEM, {"role": "user", "content": _PREAMBLES["act"] + "\n\n" + TASK}], 0
    try:
        while calls := (await brain.ask(history, TOOLS)).calls:
            window.now += THINKS_S * (len(model.asked) - asked)
            asked = len(model.asked)
            for call in calls:
                history += answered(call["id"], *window.run(call["args"]["code"]))
            told = [m["content"] for m in getattr(brain._wire, "_messages", []) if isinstance(m["content"], str)]
            assert len(history) < 90, "the task does not end"
    finally:
        await brain.close()
        model.close()
    return told


@pytest.mark.parametrize("windows", [False, True])
@pytest.mark.parametrize("at", [None, [500, 500]], ids=["element", "point"])
@pytest.mark.parametrize("after", [step / 5 for step in range(0, 16)])
def test_one_mug_is_added_however_late_the_page_shows_it(after, at, windows):
    window = Window(True, after, windows, reacts=at is None)
    told = asyncio.run(shop(window, at))
    assert window.mugs == 1 and len(window.clicked) == 1
    assert not any(live_brain.NO_EFFECT in words for words in told)


@pytest.mark.parametrize("windows", [False, True])
@pytest.mark.parametrize("at", [None, [500, 500]], ids=["element", "point"])
def test_one_mug_is_added_when_the_page_says_so_only_for_two_seconds(at, windows):
    window = Window(True, 0.0, windows, note_until=2.2)
    asyncio.run(shop(window, at))
    assert window.mugs == 1


@pytest.mark.parametrize("at", [None, [500, 500]], ids=["element", "point"])
@pytest.mark.parametrize("windows", [False, True])
def test_a_lost_click_is_retried_within_one_extra_second(at, windows: bool) -> None:
    window = Window(False, 0.0, windows)
    told = asyncio.run(shop(window, at))
    first, second = window.clicked
    baseline = live_brain.SETTLE + LISTS_S + PICTURES_S + THINKS_S + (0.5 + PICTURES_S) * windows
    assert window.mugs == 1 and baseline < second - first <= baseline + 1
    assert any(live_brain.UNCHANGED_CLICK in words for words in told) is (at is not None)


@pytest.mark.parametrize("windows", [False, True])
def test_a_click_that_shows_at_once_costs_no_further_read(windows):
    window = Window(True, 0.0, windows, reacts=True)
    asyncio.run(shop(window, None))
    look, click = LISTS_S + PICTURES_S, live_brain.SETTLE + LISTS_S + PICTURES_S + (0.5 + PICTURES_S) * windows
    assert window.now == pytest.approx(look + THINKS_S + click)


LISTED = {"role": "user", "content": f"app=2 'chrome' (running) · 1 window '{TITLE}'"}
LOOKED = {"role": "tool", "content": "Tree: full\n\t4 text Mugs: 0\n\t5 button (focusable) Add a mug"}
CLICK = {"app": 2, "title": "Add a mug", "element": 5}


def pictured(mugs: int) -> dict:
    return {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "data:image/png;base64," + picture(mugs)}}]}


def clicked(times: int) -> dict:
    return {"role": "assistant", "content": None, "tool_calls": [{"function": {"name": "click"}}] * times}


@pytest.mark.parametrize("told, at, action", [
    ([], None, ("apps", {})),
    ([LISTED], None, ("look", {"app": 2})),
    ([LISTED, LOOKED, pictured(0)], None, ("click", CLICK)),
    ([LISTED, LOOKED, pictured(0)], [5, 6], ("click", {"app": 2, "title": "Press here", "at": [5, 6]})),
    ([LISTED, LOOKED, pictured(0), clicked(1), pictured(0)], None, ("click", CLICK)),
    ([LISTED, LOOKED, pictured(0), clicked(1), pictured(1)], None, ("finish", {"answer": "The mug is added."})),
    ([LISTED, LOOKED, pictured(0), clicked(1), LOOKED], None, ("look", {"app": 2})),
    ([LISTED, LOOKED, pictured(0), clicked(1), pictured(1), clicked(1)], None, ("look", {"app": 2})),
    ([LISTED, LOOKED, pictured(0), {"role": "tool", "content": "~\t7 button Add a mug"}], None, ("click", {**CLICK, "element": 7})),
    ([LISTED, LOOKED, pictured(0), clicked(3), pictured(0)], None, ("click", CLICK)),
    ([LISTED, LOOKED, pictured(0), clicked(4), pictured(0)], None, ("finish", {"answer": "The mug is added."})),
])
def test_the_stand_in_clicks_until_the_latest_picture_shows_a_mug(told, at, action):
    assert decide([{"role": "system", "content": f"app=9 {TITLE}"}, *told], at) == action


@pytest.mark.parametrize("colour, green", [((100, 161, 100), True), ((100, 160, 100), False), ((101, 161, 100), False), ((100, 161, 101), False)])
def test_a_mug_shows_in_the_colour_of_the_page_below_its_button(colour, green):
    page = Image.new("RGB", (100, 200))
    page.putpixel((50, 160), colour)
    page.save(out := io.BytesIO(), "PNG")
    assert slow_click.shows_a_mug("data:image/png;base64," + base64.b64encode(out.getvalue()).decode()) is green


@pytest.mark.parametrize("ended, counted, came", [
    ("done", [True], "right"), ("done", [False, True], "right"), ("done", [True, True], "too many"), ("done", [False], "none"),
    ("done", [], "broken"), ("paused", [True], "broken"),
])
def test_a_trial_is_judged_by_what_the_page_counted(ended, counted, came):
    assert slow_click.result(ended, [{"counted": c} for c in counted]) == came


@pytest.mark.parametrize("results, code", [(["right", "right"], 0), (["right", "too many"], 1), (["none"], 1),
                                           (["too many", "broken"], 2), ([], 2)])
def test_a_run_with_a_broken_trial_says_nothing(results, code):
    assert judge([{"result": r} for r in results]) == code


def test_the_first_look_ends_when_the_model_is_asked_next_after_the_click():
    assert first_look_s([{"at": 10.0}, {"at": 14.0}], [8.0, 10.0, 11.5, 13.0]) == 1.5


class Played:
    """The browser and the bridge: each task clicks once, or again when the first click was lost, and asks the model once."""

    def __init__(self, page: Shop, shopper: Shopper, more: list[bool]) -> None:
        self.page, self.shopper, self.ends_with = page, shopper, "done"
        self.more = more  # further clicks on the button, each with whether the page counts it
        self.q: queue.Queue = queue.Queue()
        self.sent: list[dict] = []
        self.states: list[dict] = []
        self.over = threading.Event()
        self.browser = threading.Thread(target=self._open, daemon=True)
        self.browser.start()

    def _post(self, **op) -> None:
        urllib.request.urlopen(urllib.request.Request(self.page.url + "act", json.dumps(op).encode(), method="POST"))

    def _open(self) -> None:
        while not self.over.wait(0.01):
            state = json.load(urllib.request.urlopen(self.page.url + "state"))
            if state and state not in self.states:
                self.states.append(state)
                self._post(op="ready", n=state["n"], at=[100, 200])

    def send(self, message: dict) -> None:
        self.sent.append(message)
        if message["type"] == "start":
            state = self.states[-1]
            for counted in [*([True] if state["counts"] else [False, True]), *self.more]:
                self._post(op="click", n=state["n"], counted=counted, ms=0)
            self.shopper.asked[:] = [time.monotonic() + 0.3]
            other = {"type": "failed", "task": "another"}
            for event in (other, {"type": "keys", "active": False}, {"type": "keys", "active": True}, {"type": "confirm", "id": 7, "preview": "a picture"}, {"type": self.ends_with}):
                self.q.put((0.0, json.dumps({"task": message["task"], **event})))


@pytest.fixture
def played():
    page, shopper = Shop(), Shopper()
    page.start()
    yield (one := Played(page, shopper, more=[]))
    one.over.set()
    one.browser.join()
    page.close()
    shopper.close()


def test_every_kind_and_aim_is_tried_and_the_late_answer_comes_after_the_measured_look(played, tmp_path):
    with (tmp_path / "log").open("w") as log:
        rows = list(trials(played, played.page, played.shopper, 1, log, {}))
    assert [(r["trial"], r["kind"], r["aim"]) for r in rows] == [
        (1, "now", "element"), (2, "now", "point"), (3, "now", "point"), (4, "now", "element"),
        (5, "slow", "element"), (6, "slow", "point"), (7, "lost", "point"), (8, "lost", "element")]
    assert {r["result"] for r in rows} == {"right"} and [len(r["clicks"]) for r in rows] == [1] * 6 + [2] * 2
    assert [(s["counts"], s["after"] > 0) for s in played.states] == [(True, False)] * 4 + [(True, True)] * 2 + [(False, False)] * 2
    assert [s["reacts"] for s in played.states] == [True, False, False, True] * 2  # the place that a point hits does not
    assert all(0.2 + LATE_S < s["after"] / 1000 < 0.4 + LATE_S for s in played.states[4:6])
    assert played.shopper.at is None and all(r["seconds"] < 5 for r in rows)
    assert played.sent[:3] == [{"type": "start", "task": "slow1", "text": TASK, "mode": "act"}, {"type": "keys_ready", "task": "slow1"},
                               {"type": "answer", "task": "slow1", "id": 7, "allow": True}]


def test_a_task_that_pauses_is_a_broken_trial(played, tmp_path):
    played.ends_with = "paused"
    with (tmp_path / "log").open("w") as log:
        rows = list(trials(played, played.page, played.shopper, 1, log, {}))
    assert {r["result"] for r in rows} == {"broken"} and rows[4]["late_s"] == LATE_S


def test_a_task_that_does_not_end_is_stopped(played, tmp_path, monkeypatch):
    monkeypatch.setattr(slow_click, "TRIAL_S", 0.05)
    monkeypatch.setattr(played, "q", queue.Queue())
    monkeypatch.setattr(played, "send", played.sent.append)
    with (tmp_path / "log").open("w") as log:
        assert slow_click.ending(played, "slow1", log) == "no end"
    assert played.sent[-1] == {"type": "stop", "task": "slow1"}


@pytest.mark.parametrize("left, ended", [(0.5, "done"), (0.0, "no end")])
def test_a_task_is_followed_until_its_time_is_up(left, ended, played, tmp_path, monkeypatch):
    times = iter([0.0, slow_click.TRIAL_S - left])
    monkeypatch.setattr(slow_click, "time", SimpleNamespace(monotonic=lambda: next(times)))
    monkeypatch.setattr(played, "send", played.sent.append)
    played.q.put((0.0, json.dumps({"type": "done", "task": "slow1"})))
    with (tmp_path / "log").open("w") as log:
        assert slow_click.ending(played, "slow1", log) == ended


def test_a_run_that_breaks_early_does_not_keep_the_computer_waiting():
    script = f"import sys; sys.path[:0] = {sys.path!r}; import slow_click; slow_click.Shopper()"
    assert subprocess.run([sys.executable, "-c", script], timeout=30).returncode == 0


def test_a_page_that_does_not_open_ends_the_run_which_then_says_nothing(monkeypatch, capsys):
    monkeypatch.setattr(slow_click, "OPENS_WITHIN_S", 0.05)
    with pytest.raises(SystemExit) as ended:
        Shop().begin(3, True, 0.0, False)
    assert ended.value.code == 2 and "trial 3" in capsys.readouterr().err


def test_a_run_needs_a_folder_for_what_it_writes(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["slow_click.py"])
    with pytest.raises(SystemExit):
        slow_click.main()
    assert "--out" in capsys.readouterr().err


@pytest.mark.parametrize("more, code", [([], 0), ([True], 1)])
def test_the_whole_run_is_written_down_and_everything_it_opened_is_closed(more, code, tmp_path, monkeypatch, capsys):
    closed, began = [], []

    class Opened(Played):
        pid = 7

        def __init__(self, url: str) -> None:
            page = next(shop for shop in shops if shop.url == url)
            super().__init__(page, shoppers[0], more=more)

        kill = wait = close = lambda self: closed.append(self) or self.over.set()

    shops, shoppers = [], []
    monkeypatch.setattr(slow_click, "Shop", lambda: shops.append(Shop()) or shops[-1])
    monkeypatch.setattr(slow_click, "Shopper", lambda: shoppers.append(Shopper()) or shoppers[-1])
    monkeypatch.setattr(slow_click, "open_page", lambda url, profile: began.append(Opened(url)) or began[-1])
    monkeypatch.setattr(slow_click, "Bridge", lambda out, label: began[-1])
    monkeypatch.setattr(slow_click, "_activate_pid_macos", lambda pid: began.append(pid))
    monkeypatch.setattr(slow_click, "COMES_FORWARD_S", 0.0)
    monkeypatch.setattr(slow_click.os, "environ", {})
    if more:
        remove = os.rmdir

        def locked_profile(name: str, **kwargs: int) -> None:
            if "qa-slow-" in str(name):
                raise OSError("Profile still open in Chrome")
            remove(name, **kwargs)

        monkeypatch.setattr(slow_click.tempfile, "tempdir", str(tmp_path))
        monkeypatch.setattr(os, "rmdir", locked_profile)
        (tmp_path / "a" / "b").mkdir(parents=True)  # an earlier run's
    monkeypatch.setattr("sys.argv", ["slow_click.py", "--out", str(tmp_path / "a" / "b"), "--repeats", "1"])
    assert slow_click.main() == code
    rows = json.loads((tmp_path / "a" / "b" / "trials.json").read_text())
    assert len(rows) == 8 and began[-1] == 7 and len(closed) == 3
    assert slow_click.os.environ["OPENSKYDIVE_BRAIN"] == "qwen4-local" and slow_click.os.environ["OPENSKYDIVE_LOCATE"] == "off"
    assert [json.loads(line) for line in capsys.readouterr().out.splitlines()] == rows
    events = [json.loads(line) for line in (tmp_path / "a" / "b" / "events.jsonl").read_text().splitlines()]
    assert began[0].states[0] == {"n": 0, "counts": True, "after": 0, "reacts": False}
    assert len(events) == 40 and not any("preview" in event for event in events)


@pytest.mark.parametrize("system, program, shows, for_the_tree", [
    ("darwin", "chrome", ["--new-window", "http://x/"], False), ("win32", "chrome", ["--app=http://x/"], False),
    ("linux", "linux-chrome", ["--app=http://x/"], True)])
def test_the_page_opens_in_a_window_of_its_own_on_each_system(system, program, shows, for_the_tree, monkeypatch):
    monkeypatch.setattr(slow_click.sys, "platform", system)
    monkeypatch.setattr(slow_click, "_find_chrome", lambda: "chrome")
    monkeypatch.setattr(slow_click.demo_platform, "browser", lambda: ("linux-chrome", "Google Chrome"))
    monkeypatch.setattr(slow_click.subprocess, "Popen", lambda command, **options: command)
    command = slow_click.open_page("http://x/", "/tmp/profile")
    assert command[:2] == [program, "--user-data-dir=/tmp/profile"] and command[-len(shows):] == shows
    assert ("--force-renderer-accessibility" in command) is for_the_tree


def test_replay_the_same_delays_across_implementations(played, tmp_path) -> None:
    with (tmp_path / "log").open("w") as log:
        rows = list(trials(played, played.page, played.shopper, 1, log, {5: 1.431, 6: 2.517}))
    assert [s["after"] for s in played.states] == [0, 0, 0, 0, 1431, 2517, 0, 0]
    assert [r["late_s"] for r in rows[4:6]] == [1.431, 2.517]


@pytest.mark.parametrize("extra, passed", [(999, True), (1000, True), (1001, False)])
def test_retry_limit_is_per_trial(extra: int, passed: bool) -> None:
    sample = {"trial": 7, "kind": "lost", "aim": "point", "result": "right", "seconds": 2.0}
    base = dict(sample, clicks=[{"ms": 0}, {"ms": 2000}])
    changed = dict(sample, clicks=[{"ms": 0}, {"ms": 2000 + extra}])
    assert slow_click.within_budget([base], [changed]) is passed


@pytest.mark.parametrize("seconds, passed", [(3.9, True), (4.0, True), (4.1, False)])
def test_immediate_tasks_compare_warm_medians(seconds: float, passed: bool) -> None:
    rows = [{"trial": i, "aim": "point", "kind": "now", "seconds": t} for i, t in [(1, 30), (3, 4), (9, 4)]]
    assert slow_click.within_budget(rows, [dict(r, seconds=seconds) for r in rows]) is passed


def test_replay_rejects_mismatched_trials() -> None:
    with pytest.raises(ValueError, match="Mismatched trials"):
        slow_click.within_budget([{"trial": 7, "kind": "lost", "aim": "point"}],
                                 [{"trial": 7, "kind": "lost", "aim": "element"}])


@pytest.mark.parametrize("seconds,expected", [(1.0, 0), (1.01, 3)])
def test_comparison_exit_status(seconds: float, expected: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base = tmp_path / "baseline.json"
    baseline = [{"trial": 2, "aim": "point", "kind": "now", "seconds": 0.1},
                {"trial": 3, "aim": "point", "kind": "now", "seconds": 1.0},
                {"trial": 5, "aim": "element", "kind": "slow", "late_s": 1.77}]
    base.write_text(json.dumps(baseline))

    def replay(out: Path, repeats: int, schedule: dict[int, float]) -> list[dict]:
        assert repeats == 2 and schedule == {5: 1.77}
        return [dict(row, seconds=seconds, result="right") for row in baseline]

    monkeypatch.setattr(slow_click, "run", replay)
    monkeypatch.setattr(sys, "argv", ["slow_click.py", "--out", str(tmp_path), "--baseline", str(base)])
    assert slow_click.main() == expected
    assert (tmp_path / "trials.json").exists()


def test_comparison_requires_every_baseline_trial() -> None:
    with pytest.raises(ValueError):
        slow_click.within_budget([{"trial": 7, "kind": "lost", "aim": "point"}], [])
