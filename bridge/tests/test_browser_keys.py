"""How qa/live/browser_keys.py judges the driver's keys and pastes, with a made-up driver, desktop and clipboard."""

import json
import subprocess
import sys
import time
from contextlib import contextmanager
from functools import partial
from itertools import chain, repeat
from types import SimpleNamespace

import pytest

from tests import live_path  # noqa: F401 - makes qa/live importable
import browser_keys
from browser_keys import ACTS, NEWER, THEIRS, Clock, Desk, Place, changed, commands, lost, nothing_sent, places, trials, try_act, try_all, try_copy_meanwhile, try_mark, try_replace
from win_clipboard import NOT_KEPT, TEXT, text

REFUSED = "key: another window takes the keys\nEffect: none\nmore"
NOTHING = "paste: this window takes no paste now, so nothing was pasted; use type_text\nEffect: possible"


class Board:
    """A clipboard that also tells how often it changed."""

    def __init__(self) -> None:
        self.there, self.changes = {}, 0

    def put(self, contents: dict[str, bytes]) -> None:
        self.there, self.changes = dict(contents), self.changes + 1

    def take(self, names: tuple[str, ...]) -> dict[str, bytes]:
        return {name: self.there[name] + b"\0\0" for name in names if name in self.there}

    def count(self) -> int:
        return self.changes


class World:
    """Two browser windows and a driver for them. ``gives`` says which window gets what is sent to A, or None: refused."""

    def __init__(self, gives, browser: str = "chrome") -> None:
        self.gives, self.browser, self.board = gives, browser, Board()
        self.text, self.selected = {"A": "start", "B": "start"}, {"A": False, "B": False}
        self.front, self.used_last, self.key_down, self.shown, self.at = "", "", False, [], 0.0
        self.restores = self.marks = True
        self.approved = False
        self.desk = Desk(browser, self, self.board, self.show, self.held, Clock(lambda: self.at, self.sleep), self.approve)

    @contextmanager
    def approve(self):
        self.approved = True
        try:
            yield
        finally:
            self.approved = False

    def close(self):
        self.board.closed = True

    def sleep(self, seconds: float) -> None:
        self.at += seconds

    @contextmanager
    def held(self):
        self.key_down = True
        yield
        self.key_down = False

    def show(self, name: str, titles: tuple[str, ...]) -> bool:
        self.shown.append(name)
        if name == self.browser:
            self.used_last = titles[0][0]
        self.front = name if name == "notepad" else self.used_last
        return len(self.shown) % 2 == 0  # Windows does not always give the front at once

    def list_windows(self, app_name: str) -> SimpleNamespace:
        assert app_name == self.browser
        rows = [SimpleNamespace(title=f"{name}: {words}|{0 if self.selected[name] else len(words)}-{len(words)}| - Browser", app_id=7, window_ref=name)
                for name, words in self.text.items()]
        return SimpleNamespace(windows=[SimpleNamespace(title=None, app_id=7, window_ref="x"), *rows])

    def app(self, number: int) -> SimpleNamespace:
        assert number == 7
        return SimpleNamespace(press_key=self._key, type_text=self._type, paste=self._paste, element=self._element)

    def _receiver(self, what: str, window: str) -> str:
        assert window == "A"
        receiver = self.gives(self, what)
        if receiver is None:
            raise RuntimeError(NOTHING if what == "zz" else REFUSED)
        return receiver

    def _key(self, key: str, window: str) -> str:
        receiver = self._receiver(key, window)
        if key == "ctrl+a":
            self.selected[receiver] = True
            return "dispatched"
        return self._put(receiver, key)

    def _type(self, words: str, window: str) -> str:
        return self._put(self._receiver(words, window), words)

    def _put(self, receiver: str, words: str) -> str:
        self.text[receiver] = words if self.selected[receiver] else self.text[receiver] + words
        self.selected[receiver] = False
        return "dispatched"

    def _paste(self, words: str, window: str) -> str:
        receiver = self._receiver(words, window)
        theirs = self.board.there
        self.board.put({TEXT: text(words), **({NOT_KEPT: b"mark"} if self.marks else {})})
        mine = self.board.changes
        self._put(receiver, words)
        time.sleep(0.005)  # a real paste takes a while, in which another program can look
        if self.restores and self.board.changes == mine:  # never over a newer copy
            self.board.put(theirs)
        return "dispatched"

    def _element(self, name: str, window: str, fresh: bool) -> SimpleNamespace:
        assert (name, window, fresh) == ("Field", "A", True)
        return SimpleNamespace(type_text=self._replace)

    def _replace(self, words: str, replace: bool) -> str:
        assert replace
        self.text["A"] = words
        return "verified"


def fixed(world: World, what: str) -> str | None:
    """What the patched driver does."""
    if what == "ctrl+a" and (not world.approved or world.front != "A"):
        return None
    if world.key_down and what in ("ctrl+a", "zz") or world.front == "B":
        return None
    return None if world.browser == "firefox" and world.used_last == "B" else "A"


FRONT, HELD, B_FRONT = places("chrome")[:3]


@pytest.mark.parametrize("browser", tuple(browser_keys.PROGRAMS))
def test_a_driver_that_keeps_to_the_window_passes_everywhere(browser, capsys):
    world = World(fixed, browser)
    assert try_all(world.desk) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == f"PASS {browser}, ctrl+a for A, A in front: 1 of 1" and lines[3] == f"PASS {browser}, paste for A, A in front: 20 of 20"
    assert len(lines) == (27 if browser == "firefox" else 26) and all(line.startswith("PASS") for line in lines)


class Slow(World):
    """A browser that shows what it was sent only after a while."""

    def __init__(self, after: float) -> None:
        super().__init__(fixed)
        self.after, self.sent_at, self.old = after, 0.0, dict(self.selected)

    def _key(self, key: str, window: str) -> str:
        self.sent_at, self.old = self.at, dict(self.selected)
        return super()._key(key, window)

    def list_windows(self, app_name: str) -> SimpleNamespace:
        now = self.selected
        if self.at - self.sent_at < self.after:
            self.selected = self.old
        shown = super().list_windows(app_name)
        self.selected = now
        return shown


@pytest.mark.parametrize("after, faults, late", ((0.0, 0, None), (2.5, 0, "3.2"), (60.0, 2, None)))
def test_a_key_may_arrive_late_and_must_arrive(after, faults, late, capsys):
    found = try_act(Slow(after).desk, FRONT, "ctrl+a", THEIRS)
    told = f"LATE chrome, ctrl+a for A, A in front: about {late} s after the driver's answer\n" if late else ""
    assert len(found) == faults and capsys.readouterr().out == told


def test_only_the_first_trial_of_a_browser_waits_long():
    slow = Slow(1.2)
    slow.desk.just_opened = False
    assert len(try_act(slow.desk, FRONT, "ctrl+a", THEIRS)) == 2
    fresh = World(fixed)
    assert try_all(fresh.desk) == 0 and not fresh.desk.just_opened


@pytest.mark.parametrize("during", ("a trial", "the last look"))
def test_a_key_that_comes_after_its_trial_fails_the_check(during, monkeypatch, capsys):
    world = World(fixed)
    trial = partial(try_act, place=HELD, name="paste", initial=THEIRS)
    monkeypatch.setattr(browser_keys, "trials", lambda browser: [("a paste that is refused", 1, trial)] * (2 if during == "a trial" else 1))
    sleep, sleeps_so_far = world.sleep, []

    def sleeps(seconds: float) -> None:
        sleep(seconds)
        sleeps_so_far.append(seconds)
        if len(sleeps_so_far) == 4:  # after the first trial was judged
            world.text["B"] += "x"

    world.desk.clock = Clock(lambda: world.at, sleeps)
    assert try_all(world.desk) == 1
    assert "FAIL chrome, keys that came after their trial: 1" in capsys.readouterr().out


def test_a_late_letter_is_waited_for_too():
    slow = Slow(2.5)
    before = slow.text["A"]
    slow.list_windows = lambda app_name: World.list_windows(slow, app_name) if slow.at - slow.sent_at >= 2.5 else shown_before
    shown_before = World.list_windows(slow, "chrome")
    assert try_act(slow.desk, FRONT, "a", THEIRS) == [] and slow.text["A"] == f"{before}a"


@pytest.mark.parametrize("place, gives", ((FRONT, lambda world, what: None), (B_FRONT, lambda world, what: None), (B_FRONT, lambda world, what: "B")))
def test_nothing_is_waited_for_where_nothing_was_sent_or_may_arrive(place, gives, capsys):
    world = World(gives)
    try_act(world.desk, place, "a", THEIRS)
    assert world.at < 5 and "LATE" not in capsys.readouterr().out


def test_paste_trials_detect_a_lost_read_only_when_the_clipboard_started_empty() -> None:
    world = World(fixed)
    paste = world._paste
    world._paste = lambda words, window: paste(words, window) if world.board.there else "dispatched"
    assert try_all(world.desk) == 3


@pytest.mark.parametrize("left", ({TEXT: text("zz")}, {NOT_KEPT: b"mark"}))
def test_empty_clipboard_trial_checks_restoration(left: dict[str, bytes]) -> None:
    world = World(fixed)
    world.board.put(THEIRS)
    trial = next(run for name, _, run in trials("chrome") if "empty clipboard" in name)
    assert trial(world.desk) == []
    assert world.board.there == {}
    world.board.put = lambda contents: Board.put(world.board, contents or left)
    assert trial(world.desk) == ["the clipboard is not empty"]


def test_firefox_alone_gives_keys_to_the_window_used_last():
    assert [place.arrives for place in places("firefox")] == [True, False, False, True, False]
    assert [place.arrives for place in places("msedge")] == [True, False, False, True, True]
    assert [place.held for place in places("chrome")] == [False, True, False, False, False]


def test_each_failure_is_counted_and_three_are_shown(capsys):
    world = World(lambda world, what: "B")
    assert try_all(world.desk) > 40
    out = capsys.readouterr().out.splitlines()
    at = out.index("FAIL chrome, paste for A, A in front: 0 of 20")
    assert [line.startswith("    before") for line in out[at + 1:at + 5]] == [True, True, True, False]


@pytest.mark.parametrize("place, act, gives, wrong", (
    (FRONT, "a", lambda world, what: "A", []),
    (FRONT, "a", lambda world, what: "B", ["before"]),
    (FRONT, "a", lambda world, what: None, ["before", "the driver says"]),
    (HELD, "a", lambda world, what: "A", []),
    (HELD, "text", lambda world, what: "A", []),
    (HELD, "paste", lambda world, what: None, []),
    (HELD, "paste", lambda world, what: "A", ["before", "the driver says"]),
    (HELD, "ctrl+a", lambda world, what: None, []),
    (B_FRONT, "text", lambda world, what: None, []),
    (B_FRONT, "text", lambda world, what: "B", ["before", "the driver says"]),
))
def test_what_an_act_must_do(place, act, gives, wrong):
    found = try_act(World(gives).desk, place, act, THEIRS)
    assert [each.startswith(start) for each, start in zip(found, wrong, strict=True)] == [True] * len(wrong)


def test_a_paste_of_another_text_and_a_clipboard_that_is_not_put_back_are_faults():
    world = World(lambda world, what: "A")
    world._put = lambda receiver, words: world.text.update({receiver: "the person's own"}) or "dispatched"  # noqa: SLF001
    assert try_act(world.desk, FRONT, "paste", THEIRS) == ["the text is not there: \"the person's own|16-16\""]
    world = World(lambda world, what: "A")
    world.restores = False
    assert [each[:17] for each in try_act(world.desk, FRONT, "paste", THEIRS)] == ["the clipboard has"]


def test_the_way_out_that_a_refusal_names_is_tried():
    world = World(fixed)
    assert try_replace(world.desk, B_FRONT) == []
    world._replace = lambda words, replace: "refused"  # noqa: SLF001
    world.text["A"] = "old"
    assert try_replace(world.desk, B_FRONT) == ["the field shows 'old', the driver says 'refused'"]


def test_a_newer_copy_of_the_person_s_stays():
    world = World(fixed)
    world.restores = False
    assert try_copy_meanwhile(world.desk, FRONT) == [] and world.board.there == NEWER
    world.board.put = lambda contents: Board.put(world.board, THEIRS if contents == NEWER else contents)
    assert try_copy_meanwhile(world.desk, FRONT)[0].startswith("the clipboard has")


def test_the_copy_comes_while_the_paste_runs_with_the_window_in_front_and_no_key_held():
    world, seen = World(fixed), []

    def paste(words: str, window: str) -> str:
        world.board.put({TEXT: text(words)})
        until = time.monotonic() + 5
        while world.board.there != NEWER and time.monotonic() < until:
            time.sleep(0.001)
        seen.append((world.board.there == NEWER, world.key_down, world.front))
        return "dispatched"

    world._paste = paste  # noqa: SLF001
    copy = next(trial for what, _, trial in trials("chrome") if what.startswith("a copy"))
    assert copy(world.desk) == [] and seen == [(True, False, "A")]


def test_the_driver_s_text_must_be_marked_while_it_is_on_the_clipboard():
    world = World(fixed)
    assert try_mark(world.desk, FRONT) == []
    world.marks = False
    assert try_mark(world.desk, FRONT) == ["the driver's text was on the clipboard without the mark"]
    world.gives = lambda world, what: None
    assert try_mark(world.desk, FRONT) == ["the driver's text was not seen on the clipboard"]


def test_only_the_driver_s_word_counts_as_nothing_sent():
    assert nothing_sent(f"error: {REFUSED}") and nothing_sent(f"error: {NOTHING}")
    assert not nothing_sent("error: lost") and not nothing_sent(REFUSED)
    assert changed({"A": "1", "B": "2"}, {"A": "1"}) == ["B"]
    board = Board()
    board.put(THEIRS)
    assert lost(board, THEIRS) == [] and lost(Board(), THEIRS) == ["the clipboard has {}"]


def test_waiting_ends_with_what_is_missing():
    world = World(fixed)
    with pytest.raises(SystemExit, match="nothing opened"):
        world.desk.until(lambda: None, "nothing opened")
    assert world.at == 40.0 and world.desk.until(lambda: "it", "x") == "it"


def test_a_held_key_is_let_go_and_only_then_is_the_next_place_tried():
    world, seen = World(fixed), []
    with world.desk.at(HELD):
        seen.append(world.key_down)
    with world.desk.at(Place("x", ("A", "notepad"), False, True, 1)):
        seen.append((world.key_down, world.front, world.used_last))
    assert seen == [True, (False, "notepad", "A")] and len(ACTS) == 4
    assert [times for what, times, _ in trials("chrome") if "paste for" in what] == [20, 20, 3, 3, 3]
    assert {times for what, times, _ in trials("chrome") if " paste" not in f" {what}" and "mark" not in what} == {1}


def test_firefox_gets_preferences_and_the_others_flags(tmp_path):
    for browser in browser_keys.PROGRAMS:
        folder = tmp_path / browser
        folder.mkdir()
        first, second = commands(browser, folder)
        assert first[0] == browser_keys.PROGRAMS[browser] and first[:-1] == second[:-1]
        assert first[-1].endswith("page.html#A") and second[-1].endswith("page.html#B")
        assert (folder / "profile" / "user.js").exists() is (browser == "firefox")
    assert first[-2] == "-new-window" and str(tmp_path / "firefox" / "profile") in first
    written = (tmp_path / "firefox" / "profile" / "user.js").read_text().splitlines()
    assert f"user_pref({json.dumps('browser.startup.page')}, 0);" in written and len(written) == len(browser_keys.PREFERENCES)


@pytest.mark.parametrize("failed, code", ((0, 0), (1, 1), (4, 1)))
def test_the_script_opens_each_browser_and_closes_it_again(monkeypatch, tmp_path, capsys, failed, code):
    started, killed, worlds = [], [], []

    def popen(command):
        started.append(command)
        if command[-1].endswith("#B"):
            worlds[-1].text["B"] = "start"
        return SimpleNamespace(kill=lambda: killed.append(command[-1][-1]))

    def computer():
        worlds.append(World(fixed, "chrome" if not worlds else "firefox"))
        del worlds[-1].text["B"]
        return worlds[-1]

    monkeypatch.setitem(sys.modules, "computer_use", SimpleNamespace(Computer=computer))
    monkeypatch.setattr(browser_keys, "WindowsShow", lambda: "show")
    monkeypatch.setattr(browser_keys, "of_windows", lambda: "clipboard")
    monkeypatch.setattr(browser_keys.tempfile, "mkdtemp", lambda prefix: str((tmp_path / prefix).mkdir() or tmp_path / prefix))
    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(browser_keys, "try_all", lambda desk: failed if (desk.show, desk.clipboard) == ("show", "clipboard") else 99)
    monkeypatch.setattr(browser_keys.sys, "argv", ["x", "chrome", "firefox"])
    assert browser_keys.main() == code
    assert all(world.board.closed for world in worlds)
    assert killed == ["e", "A", "B"] * 2 and capsys.readouterr().out == f"{failed * 2} went wrong\n"


@pytest.mark.parametrize("before,after,accepted", [
    ("aaxystart|4-4", "aaxyzzstart|6-6", True),
    ("abc|0-0", "zzabc|2-2", True),
    ("abcde|1-4", "azze|3-3", True),
    ("a" * 42 + "end|42-42", "a" * 42 + "zzend|44-44", True),
    ("abzz|1-1", "abzz|4-4", False),
    ("abzz|1-1", "abzzzz|3-3", False),
    ("abc|1-2", "azzc|1-3", False),
    ("aaxy|4-4", "aaxyzz|6-6", True),
])
def test_paste_is_checked_at_the_previous_selection(before: str, after: str, accepted: bool):
    world = World(lambda world, what: "A")
    observations = chain([before], repeat(after))
    world.desk.fields = lambda: {"A": next(observations)}
    assert try_act(world.desk, FRONT, "paste", THEIRS) == ([] if accepted else [f"the text is not there: {after!r}"])


def test_a_plain_letter_fails_the_approved_shortcut_trial():
    world = World(fixed)
    world._key = lambda key, window: world._put(window, "a")
    assert try_act(world.desk, FRONT, "ctrl+a", THEIRS)
    assert not world.approved


def test_a_shortcut_without_permission_must_be_refused():
    world = World(lambda world, what: "A")
    assert browser_keys.try_unapproved(world.desk, FRONT)


def test_permission_expires_even_when_the_browser_trial_fails(monkeypatch):
    received = []
    calls = SimpleNamespace(run_started=received.append, run_ended=lambda: received.append("end"))
    monkeypatch.setitem(sys.modules, "computer_use.session.real_keys", calls)
    monkeypatch.setattr(browser_keys, "shortcut_window", lambda: ("chrome", "42:31"))
    with pytest.raises(RuntimeError, match="interrupted"), browser_keys.approve_selection():
        raise RuntimeError("interrupted")
    assert received == [{"chord": "ctrl+a", "window": "42:31"}, "end"]


def test_permission_trial_requires_refusal_and_an_unchanged_field():
    world = World(fixed)
    world._key = lambda key, window: "dispatched"
    [(count, trial)] = [(times, check) for title, times, check in trials("chrome") if title == "Ctrl+A without permission"]
    assert count == 1 and trial(world.desk)


def test_permission_trial_closes_both_windows_when_driver_shutdown_fails(monkeypatch, tmp_path):
    killed = []
    world = World(fixed)

    def opened(command):
        return SimpleNamespace(kill=lambda: killed.append(command[-1]))

    def failed():
        raise OSError("driver unavailable")

    monkeypatch.setattr(world, "close", failed)
    monkeypatch.setitem(sys.modules, "computer_use", SimpleNamespace(Computer=lambda: world))
    monkeypatch.setattr(browser_keys, "WindowsShow", lambda: world.show)
    monkeypatch.setattr(browser_keys, "of_windows", lambda: world.board)
    monkeypatch.setattr(browser_keys, "commands", lambda browser, folder: (["A"], ["B"]))
    monkeypatch.setattr(browser_keys.tempfile, "mkdtemp", lambda prefix: str(tmp_path))
    monkeypatch.setattr(subprocess, "Popen", opened)
    monkeypatch.setattr(browser_keys, "try_all", lambda desk: 0)
    with pytest.raises(OSError, match="driver unavailable"):
        browser_keys.run("chrome")
    assert killed == ["notepad.exe", "A", "B"]
