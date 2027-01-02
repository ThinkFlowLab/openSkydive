"""qa/live's adapter for a test that talks in JSON lines (no window, no model): what each side is told."""

import ctypes
import io
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

LIVE = Path(__file__).resolve().parents[2] / "qa" / "live"
sys.path.insert(0, str(LIVE))

import job_lines  # noqa: E402
from job_lines import Goal, Setup, Turns, budget, end_line, goal_in, question_kind  # noqa: E402

from openskydive_bridge.foreground import WindowsShow  # noqa: E402

SCRIPTED = Path(__file__).with_name("scripted_bridge.py")
DESK_PLAN = {"title": "Desk Plan", "pid": 4711, "hwnd": 132456}


def _message(code, **values):
    return {"code": code, "values": values}


def _confirm(question, message=None, **more):
    say = {"say": {"question": message}} if message else {}
    return {"type": "confirm", "id": "c1", "question": question, "allow": "Allow", **say, **more}


class FakeBridge:
    """Plays one list of events for each start or follow-up; a silent one lets the time run out."""

    def __init__(self, now, *turns):
        self.now, self.turns, self.sent, self.waiting = now, list(turns), [], []
        self.closed = self.killed = self.over = False

    def send(self, message):
        self.sent.append(message)
        if message["type"] in ("start", "follow_up"):
            self.waiting += [{"task": message["task"], **event} for event in self.turns.pop(0)]

    def next(self, timeout):
        if not self.waiting:
            self.now[0] += timeout
            return None
        event = self.waiting.pop(0)
        if event["type"] == "gone":
            raise job_lines.BridgeGone
        return self.now[0], event

    def drain(self):
        self.waiting.clear()
        return not self.over

    def close(self, within):
        self.closed = True
        self.within = within

    def kill(self):
        self.killed = True


class Desk:
    """The adapter between a stand-in test and stand-in bridges."""

    def __init__(self, out, *bridges, yes=()):
        self.now, self.told, self.raised, self.out = [100.0], [], [], out
        self.bridges = [FakeBridge(self.now, *turns) for turns in bridges]
        answers, new = iter(yes), iter(self.bridges)
        self.turns = Turns(lambda number: next(new, FakeBridge(self.now)), self.told.append, lambda: next(answers),
                           lambda window, pid: self.raised.append(window) or True,
                           Setup(out=out, logs=out / "logs", brain_log=out / "brain.jsonl", prices=None, same_fault=2),
                           lambda: self.now[0])

    def play(self, text="Book the small room.", new=True, seconds=150):
        self.turns.play(Goal(text, new, (DESK_PLAN,), seconds))
        return self.told[-1]

    def lines(self):
        return [json.loads(line) for line in (self.out / "jobs.jsonl").read_text(encoding="utf-8").splitlines()]


DONE = {"type": "done", "summary": "Booked.", "steps": 1}


def test_a_goal_line_is_read_and_anything_else_is_refused():
    line = json.dumps({"goal": "Say “ü”", "new": True, "windows": [DESK_PLAN], "seconds": 150})
    assert goal_in(line) == Goal("Say “ü”", True, (DESK_PLAN,), 150)
    for wrong in ('{"yes": true}', "[]", '{"goal": "x", "new": 1, "windows": [], "seconds": 5}',
                  '{"goal": "x", "new": true, "windows": [], "seconds": true}'):
        with pytest.raises(ValueError):
            goal_in(wrong)


def test_a_goal_starts_a_task_in_its_own_words_with_its_first_window_in_front(tmp_path):
    desk = Desk(tmp_path, [[DONE]])
    assert desk.play("Say “ü” to Ada.") == {"end": "done", "say": "Booked."}
    assert desk.bridges[0].sent == [{"type": "get_ready"},
                                    {"type": "start", "task": "j1", "text": "Say “ü” to Ada.", "mode": "act"}]
    assert desk.raised == [132456]


def test_the_wait_for_the_window_counts_against_the_goals_time(tmp_path):
    desk = Desk(tmp_path, [[]])

    def slowly(window, pid):
        desk.now[0] += 20
        return True

    desk.turns._to_front = slowly
    begun = desk.now[0]
    assert desk.play(seconds=150)["end"] != "done"
    assert desk.now[0] - begun < 150
    assert desk.lines()[0]["front_s"] == 20


def test_a_spot_that_does_not_answer_is_not_taken_for_a_title_bar(screen, monkeypatch):
    def answers_once(window, message, wide, place, flags, within, hit):
        if place.value & 0xFFFF == 600:
            hit._obj.value = 2

    monkeypatch.setattr(screen, "SendMessageTimeoutW", answers_once)
    monkeypatch.setattr(screen, "WindowFromPoint", lambda point: 5 if point.x == 600 else 7)
    assert job_lines.click_title_bar(7) is False and screen.clicks == []


def test_the_second_part_follows_up_the_same_task(tmp_path):
    desk = Desk(tmp_path, [[DONE], [DONE]])
    desk.play("Cancel my booking.")
    desk.play("Move it instead.", new=False)
    assert desk.bridges[0].sent[-1] == {"type": "follow_up", "task": "j1", "text": "Move it instead.",
                                        "previous_request": "Cancel my booking.", "previous_summary": "Booked."}
    assert [(line["n"], line["turn"], line["run"]) for line in desk.lines()] == [(1, 1, 1), (1, 2, 2)]


def test_a_new_goal_is_a_new_task_and_a_late_ending_of_the_last_one_does_not_count(tmp_path):
    desk = Desk(tmp_path, [[DONE], [{"type": "stopped", "task": "j1"}, DONE]])
    desk.play()
    assert desk.play()["end"] == "done"
    assert desk.bridges[0].sent[-1]["task"] == "j2"


@pytest.mark.parametrize("answer", [True, False])
def test_a_risky_question_gets_the_tests_answer(tmp_path, answer):
    desk = Desk(tmp_path, [[_confirm("Cancel the booking?"), DONE]], yes=[answer])
    desk.play()
    assert desk.told[0] == {"may": "Cancel the booking?"}
    assert desk.bridges[0].sent[-1] == {"type": "answer", "task": "j1", "id": "c1", "allow": answer}
    assert [(q["kind"], q["yes"], q["by"], q["t_s"]) for q in desk.lines()[0]["questions"]] == [("risky", answer, "test", 0)]


def test_a_question_about_the_kind_of_window_is_answered_here_and_written_down(tmp_path):
    question = _confirm("Click Save (in pwsh, ...)?", _message("ask.question", step=_message(
        "ask.inApp", step="Click Save booking", where="pwsh")))
    desk = Desk(tmp_path, [[question, DONE]])
    desk.play()
    assert desk.told == [{"end": "done", "say": "Booked."}]
    assert desk.bridges[0].sent[-1]["allow"] is True
    [asked] = desk.lines()[0]["questions"]
    assert (asked["kind"], asked["code"], asked["by"]) == ("command", "ask.inApp", "adapter")


@pytest.mark.parametrize(("message", "kind"), [
    (_message("ask.inApp", step="Click Save booking", where="pwsh"), "command"),
    (_message("ask.inApp", step="Click Delete booking", where="pwsh"), "risky"),
    (_message("ask.question", step=_message("ask.run", where="pwsh", what="ls")), "command"),
    (_message("ask.question", step=_message("ask.stepRuns", step="Delete it", question=_message("ask.run"))), "risky"),
    (_message("ask.takeOver", step="click Save"), "control"),
    (_message("ask.takeOver", step="delete the booking"), "risky"),
    (_message("ask.keysGoTo", question=_message("ask.takeOver", step="send the mail"), app="Mail"), "risky"),
    (_message("ask.keysGoTo", question=_message("ask.takeOverPlain"), app="Mail"), "control"),
    (_message("ask.overwrite"), "risky"),
    (_message("ask.takeOver", step=_message("ask.overwrite")), "risky"),
    (_message("ask.stepRuns", step="Click Save", question=_message("ask.run", where=_message("ask.someApp"))), "command"),
    (_message("ask.madeUp", step="Click Save"), "risky"),
    (None, "risky"),
])
def test_what_kind_of_question_it_is(message, kind):
    assert question_kind(_confirm("Go on?", message)) == kind


@pytest.mark.parametrize(("event", "end"), [
    ({"type": "done", "summary": "Which room do you mean?"}, "ask"),
    ({"type": "done", "summary": "你要哪一个？"}, "ask"),
    ({"type": "done", "summary": "**Delete it?**"}, "ask"),
    ({"type": "done", "summary": "All done? Yes."}, "done"),
    ({"type": "done", "summary": ""}, "done"),
    ({"type": "failed", "reason": "No such field"}, "fail"),
    ({"type": "stopped"}, "fail"),
])
def test_how_a_task_ended_in_the_tests_words(event, end):
    assert end_line(event)["end"] == end


def test_a_failure_says_why():
    assert end_line({"type": "failed", "reason": "No such field"}) == {"end": "fail", "say": "No such field"}


BY_HANDS = {"type": "paused", "reason": "You used the mouse", "say": {"reason": _message("paused.byHands")}}
UNASKED = {"type": "paused", "reason": "A step may have clicked Delete", "say": {"reason": _message("paused.clickedUnasked")}}


def test_a_pause_over_the_agents_own_mistake_is_a_result(tmp_path):
    desk = Desk(tmp_path, [[UNASKED, {"type": "stopped"}]], [[UNASKED, {"type": "stopped"}]])
    for _ in range(2):  # and not a fault of the set-up
        assert desk.play()["end"] == "fail"
    assert [(line["valid"], line["reason_code"]) for line in desk.lines()] == [(True, "paused.clickedUnasked")] * 2


def test_hands_on_the_mouse_twice_stop_the_test(tmp_path):
    desk = Desk(tmp_path, [[BY_HANDS, {"type": "stopped"}]], [[BY_HANDS, {"type": "stopped"}]])
    desk.play()
    with pytest.raises(job_lines.SameFault, match="You used the mouse"):
        desk.play()


@pytest.mark.parametrize("early", [[BY_HANDS], [UNASKED], []])
def test_after_a_stop_the_bridge_ends_before_the_test_goes_on(tmp_path, early):
    """The bridge says "stopped" before its last input is over. It gets time to let go of a held key, as far as there is any."""
    desk = Desk(tmp_path, [[*early]])
    first, told = desk.bridges[0], []
    send = first.send
    first.send = lambda message: (send(message), message["type"] == "stop" and first.waiting.append({"type": "stopped", "task": "j1"}))
    desk.turns._tell = lambda line: told.append((line["end"], first.closed, first.killed))
    desk.turns.play(Goal("Book it.", True, (DESK_PLAN,), 150))
    assert told == [("fail", True, False)]
    assert first.within == (148.5 if early else 6.5)  # of 150 s, 1.5 are kept for the answer


def test_a_bridge_that_ended_between_two_goals_costs_no_goal(tmp_path):
    desk = Desk(tmp_path, [[DONE]], [[DONE]])
    desk.play()
    desk.bridges[0].over = True
    assert desk.play()["end"] == "done"
    assert (desk.bridges[0].closed, desk.bridges[0].within) == (True, 0)


def test_a_pause_stops_the_task_and_makes_the_run_invalid(tmp_path):
    desk = Desk(tmp_path, [[{**BY_HANDS}, {"type": "stopped"}]])
    assert desk.play() == {"end": "fail", "say": "paused: You used the mouse"}
    assert desk.bridges[0].sent[-1] == {"type": "stop", "task": "j1"}
    [line] = desk.lines()
    assert (line["valid"], line["paused"]) == (False, "You used the mouse")


def test_a_silent_task_is_stopped_before_the_tests_limit(tmp_path):
    desk = Desk(tmp_path, [[{"type": "thinking"}]])
    assert desk.play(seconds=20) == {"end": "fail", "say": "out of time"}
    assert desk.bridges[0].sent[-1] == {"type": "stop", "task": "j1"}
    assert desk.now[0] < 120
    [line] = desk.lines()
    assert (line["timed_out"], line["valid"], line["wall_s"]) == (True, True, 16)  # 12 s to work, 4 s to stop


@pytest.mark.parametrize(("seconds", "expected"), [(150, 142), (17, 9), (16, 8), (5, 2.5)])
def test_the_time_a_task_gets(seconds, expected):
    assert budget(seconds) == expected


def test_a_bridge_that_does_not_stop_is_replaced(tmp_path):
    desk = Desk(tmp_path, [[]], [[DONE]])
    desk.play()
    assert desk.bridges[0].killed
    assert desk.play()["end"] == "done"
    assert [(line["bridge"], line["run"]) for line in desk.lines()] == [(1, 1), (2, 1)]


def test_a_bridge_that_ended_fails_the_job_and_is_replaced(tmp_path):
    desk = Desk(tmp_path, [[{"type": "gone"}]], [[DONE]])
    assert desk.play() == {"end": "fail", "say": "the bridge ended"}
    assert desk.play()["end"] == "done"


def test_the_bridge_never_waits_for_an_overlay(tmp_path):
    desk = Desk(tmp_path, [[{"type": "keys", "active": True}, {"type": "keys", "active": False},
                           {"type": "pointer", "active": True}, {"type": "hands", "state": "busy", "agreement": "a1"},
                           {"type": "hands", "state": "free", "agreement": "a1"}, DONE]])
    desk.play()
    assert desk.bridges[0].sent[2:] == [{"type": "keys_ready", "task": "j1"}, {"type": "pointer_ready", "task": "j1"},
                                        {"type": "hands_ready", "task": "j1", "agreement": "a1", "ok": True}]


def test_whether_the_test_still_waits_is_known(tmp_path):
    desk = Desk(tmp_path, [[DONE]])
    waits = []
    assert desk.turns.owes is False
    desk.turns._tell = lambda line: waits.append(desk.turns.owes)
    desk.turns.play(Goal("Book it.", True, (DESK_PLAN,), 150))
    assert (waits, desk.turns.owes) == ([True], False)


def test_the_same_fault_twice_in_a_row_stops_the_test(tmp_path):
    fault = {"type": "failed", "reason": "No key", "detail": "nothing changed",
             "say": {"reason": _message("failed.noKey"), "detail": _message("after.nothingChanged")}}
    desk = Desk(tmp_path, [[fault], [DONE], [fault], [fault]])
    for _ in range(3):
        desk.play()
    with pytest.raises(job_lines.SameFault, match="failed.noKey"):
        desk.play()
    assert len(desk.told) == 4  # the test still gets its answer


def test_the_fault_need_not_be_the_first_and_two_faults_differ(tmp_path):
    faults = [[{"type": "failed", "reason": reason, "say": {"detail": _message("after.nothingChanged")}}]
              for reason in ("No key", "No driver", "No driver")]
    desk = Desk(tmp_path, [[DONE], *faults])
    for _ in range(3):
        desk.play()
    with pytest.raises(job_lines.SameFault, match="No driver"):
        desk.play()


@pytest.mark.parametrize(("ending", "provider"), [
    ({"type": "failed", "reason": "Busy", "say": {"reason": _message("failed.busy")}}, True),
    ({"type": "failed", "reason": "Error code: 503 - the engine is overloaded"}, True),
    ({"type": "failed", "reason": "Bad Gateway"}, True),
    ({"type": "failed", "reason": "Order 1503 was not found"}, False),
    ({"type": "failed", "reason": "Gave up", "say": {"reason": _message("failed.gaveUp")}}, False),
    ({"type": "done", "summary": "The page says 503 overloaded"}, False),
    ({"type": "stopped"}, False),
])
def test_an_error_of_the_models_provider_is_marked(tmp_path, ending, provider):
    desk = Desk(tmp_path, [[ending]])
    desk.play()
    assert desk.lines()[0]["provider_error"] is provider


def test_a_task_out_of_time_is_no_error_of_the_provider(tmp_path):
    seen = job_lines.Seen(ending={"type": "failed", "reason": "503"}, timed_out=True)
    assert seen.provider_error() is False


def test_the_same_provider_error_twice_stops_the_test_also_after_changes(tmp_path):
    busy = {"type": "failed", "reason": "Busy", "say": {"reason": _message("failed.busy"), "detail": _message("after.mayHaveChanged")}}
    desk = Desk(tmp_path, [[busy], [busy]])
    desk.play()
    with pytest.raises(job_lines.SameFault, match="failed.busy"):
        desk.play()


def test_steps_are_counted(tmp_path):
    desk = Desk(tmp_path, [[{"type": "thinking"}, *({"type": "step", "n": n} for n in range(3)), DONE]])
    desk.play()
    assert desk.lines()[0]["steps"] == 3


def test_a_short_goal_leaves_half_of_what_is_kept_for_the_answer(tmp_path):
    desk = Desk(tmp_path, [[]])
    desk.play(seconds=10)
    assert desk.lines()[0]["wall_s"] == 7.5  # 5 s to work, 2.5 of the other 5 to stop


def test_a_wrong_result_twice_is_a_result(tmp_path):
    changed = {"type": "failed", "reason": "Not finished", "detail": "something may have changed"}
    desk = Desk(tmp_path, [[changed], [changed]])
    desk.play()
    assert desk.play()["end"] == "fail"


def test_no_picture_is_written(tmp_path):
    desk = Desk(tmp_path, [[_confirm("Delete it?", preview="iVBORw0"), DONE]], yes=[True])
    desk.play()
    written = [path.read_text(encoding="utf-8") for path in tmp_path.glob("*.jsonl")]
    assert len(written) == 2 and "iVBORw0" not in "".join(written)


LOG = [{"event": "task_received", "t_ms": 0},
       {"event": "model_call_started", "t_ms": 500, "n": 1},
       {"event": "model_call_ended", "t_ms": 2000, "n": 1, "ms": 1500, "prompt_tokens": 20000, "completion_tokens": 100,
        "cached_tokens": 5000},
       {"event": "tool_call", "t_ms": 3000, "name": "computer_use", "ms": 1000}]


def test_what_a_turn_spent_comes_from_the_run_log():
    spent = job_lines.spent([LOG], [], (0.06, 0.36))
    assert spent == {"model_calls": 1, "model_ms": [1500], "model_s": 1.5, "tool_s": 1.0, "tokens_in": 20000,
                     "tokens_cached": 5000, "tokens_out": 100, "usd": pytest.approx(0.001236), "usd_complete": True,
                     "marks": {"task_received": 1, "model_call_started": 1, "model_call_ended": 1, "tool_call": 1}}


def test_a_cost_that_is_not_known_is_not_zero():
    untold = [*LOG, {"event": "model_call_ended", "t_ms": 4000, "n": 2, "ms": 900}]
    assert job_lines.spent([untold], [], (0.06, 0.36))["usd"] is None
    half_told = [*LOG, {"event": "model_call_ended", "t_ms": 4000, "n": 2, "ms": 900, "prompt_tokens": 5}]
    assert job_lines.spent([half_told], [], (0.06, 0.36))["usd"] is None
    assert job_lines.spent([LOG], [], None)["usd"] is None


def test_a_call_that_was_cut_short_is_not_in_the_cost():
    cut = [*LOG, {"event": "model_call_started", "t_ms": 4000, "n": 2}]
    spent = job_lines.spent([cut], [], (0.06, 0.36))
    assert (spent["usd"], spent["usd_complete"]) == (pytest.approx(0.001236), False)


def test_one_session_counts_its_own_replies_and_not_the_actions_it_hands_out():
    log = [{**line, "prompt_tokens": 0, "completion_tokens": 0} if line["event"] == "model_call_ended" else line for line in LOG * 3]
    told = [{"handed": 1, "action": "apps"}, {"usage_usd": 0.02, "input_tokens": 20000}, {"usage_usd": 0.01, "input_tokens": 100},
            {"call": 1, "ms": 900}]
    spent = job_lines.spent([log], told, (0.06, 0.36))
    assert (spent["model_calls"], spent["model_ms"], spent["model_s"], spent["tokens_in"], spent["tokens_out"], spent["tokens_cached"],
            spent["usd"]) == (2, [900], 0.9, 20100, None, None, pytest.approx(0.03))


def test_a_reply_that_names_no_cached_tokens_had_none():
    reply = {"event": "model_call_ended", "t_ms": 1, "n": 1, "ms": 1, "prompt_tokens": 5, "completion_tokens": 1}
    assert job_lines.spent([[reply]], [], None)["tokens_cached"] == 0


def test_a_turn_is_timed_from_the_goal(tmp_path):
    desk = Desk(tmp_path, [[{"type": "thinking"}, DONE]])
    (tmp_path / "logs").mkdir()
    started = desk.bridges[0].send

    def send(message):
        started(message)
        if message["type"] == "start":  # as the bridge does: a run log of its own for each task
            (tmp_path / "logs" / "a.jsonl").write_text("\n".join(map(json.dumps, LOG)), encoding="utf-8")

    desk.bridges[0].send = send
    desk.play()
    [line] = desk.lines()
    assert (line["first_tool_s"], line["model_calls"]) == (2.0, 1)
    assert "<svg" in (tmp_path / "001-1.profile.svg").read_text(encoding="utf-8")


def test_a_replacement_bridge_gets_a_folder_of_its_own():
    assert job_lines.numbered(["py", "--out", "x/replies-{bridge}"], 2) == ["py", "--out", "x/replies-2"]


def _run(monkeypatch, capsys, tmp_path, lines, *command, **env):
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO("".join(f"{line}\n" for line in lines).encode())))
    mode = ["--scripted"] if command else []
    code = job_lines.main(["--agent", "cloud", "--out", str(tmp_path / "out"), *mode, *command])
    return code, capsys.readouterr()


def test_the_whole_chain_with_a_scripted_bridge(monkeypatch, capsys, tmp_path):
    goals = [json.dumps({"goal": text, "new": new, "windows": [], "seconds": 30})
             for text, new in (("plain", True), ("risky", True), ("again", False))]
    goals.insert(2, '{"yes": false}')
    code, said = _run(monkeypatch, capsys, tmp_path, goals, "--", sys.executable, str(SCRIPTED),
                      OPENROUTER_API_KEY="test", OPENSKYDIVE_BRAIN="gemini-live")
    assert code == 0
    assert [json.loads(line) for line in said.out.splitlines()] == [
        {"end": "done", "say": "start plain brain="}, {"may": "Delete “it”?"}, {"end": "done", "say": "answered False"},
        {"end": "done", "say": "follow_up again brain="}]


def _goal(text="plain", new=True, seconds=30):
    return json.dumps({"goal": text, "new": new, "windows": [], "seconds": seconds})


def test_the_real_bridge_with_its_scripted_agent(monkeypatch, capsys, tmp_path):
    code, said = _run(monkeypatch, capsys, tmp_path, [_goal(), _goal(new=False)], "--", sys.executable, "-m",
                      "openskydive_bridge", "--fake", "--step-delay", "0")
    assert (code, [json.loads(line)["end"] for line in said.out.splitlines()]) == (0, ["done", "done"])


def test_a_bridge_that_cannot_run_ends_the_test_with_its_own_code(monkeypatch, capsys, tmp_path):
    code, said = _run(monkeypatch, capsys, tmp_path, [_goal(), _goal(), _goal(), _goal("never read")], "--", sys.executable,
                      "-c", "pass", OPENROUTER_API_KEY="test")
    assert (code, len(said.out.splitlines()), json.loads(sys.stdin.readline())["goal"]) == (3, 2, "never read")
    assert "the bridge ended" in said.err


def test_an_error_after_the_answer_ends_the_adapter_only_when_the_test_waits_again(monkeypatch, capsys, tmp_path):
    def full(*_):
        raise OSError("The disk is full")

    monkeypatch.setattr(job_lines, "_append", full)
    code, said = _run(monkeypatch, capsys, tmp_path, [_goal(), _goal(), _goal("never read")], "--", sys.executable, str(SCRIPTED),
                      OPENROUTER_API_KEY="test")
    assert (code, len(said.out.splitlines()), json.loads(sys.stdin.readline())["goal"]) == (1, 1, "never read")
    assert "The disk is full" in said.err


def _adapter(out, *command):
    return [sys.executable, str(LIVE / "job_lines.py"), "--agent", "cloud", "--out", str(out), "--scripted", "--", sys.executable, *command]


ADAPTER_ENV = {**os.environ, "OPENROUTER_API_KEY": "test", "PYTHONPATH": str(LIVE.parents[1] / "bridge")}


def test_an_answer_arrives_while_the_test_still_has_goals(tmp_path):
    with subprocess.Popen(_adapter(tmp_path / "out", str(SCRIPTED)), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                          env=ADAPTER_ENV) as adapter:
        try:
            adapter.stdin.write(_goal() + "\n")
            adapter.stdin.flush()
            told = []
            reading = threading.Thread(target=lambda: told.append(adapter.stdout.readline()), daemon=True)
            reading.start()
            reading.join(15)
            assert told and json.loads(told[0])["end"] == "done"
        finally:
            adapter.stdin.close()
            adapter.kill()


HOLDS_ITS_OUTPUT = """import subprocess, sys
subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"])
sys.stdin.read()"""


def test_a_program_the_bridge_left_running_does_not_keep_the_adapter(tmp_path):
    began = time.monotonic()
    done = subprocess.run(_adapter(tmp_path / "out", "-c", HOLDS_ITS_OUTPUT), input="", text=True, capture_output=True,
                          env=ADAPTER_ENV)
    assert (done.returncode, done.stdout) == (0, "")
    assert time.monotonic() - began < 15


def test_a_process_that_does_not_answer_is_ended(monkeypatch, capsys, tmp_path):
    code, said = _run(monkeypatch, capsys, tmp_path, [_goal(seconds=1)], "--", sys.executable, "-c",
                      "import time; time.sleep(60)", OPENROUTER_API_KEY="test")
    assert (code, json.loads(said.out)["say"]) == (0, "out of time")


def test_a_test_that_leaves_while_it_is_asked_ends_the_adapter(monkeypatch, capsys, tmp_path):
    code, said = _run(monkeypatch, capsys, tmp_path, [_goal("risky")], "--", sys.executable, str(SCRIPTED),
                      OPENROUTER_API_KEY="test")
    assert (code, json.loads(said.out)) == (1, {"may": "Delete “it”?"})


def test_one_session_asks_for_its_own_key(monkeypatch, tmp_path):
    setup = Setup(tmp_path, tmp_path / "logs", tmp_path / "brain.jsonl", None, 2)
    with pytest.raises(job_lines.model_config.MissingKey, match="GEMINI_API_KEY"):
        job_lines.bridge_env("one", setup, {"OPENROUTER_API_KEY": "test"})
    env = job_lines.bridge_env("one", setup, {"GEMINI_API_KEY": "test"})
    assert (env["OPENSKYDIVE_BRAIN"], env["OPENSKYDIVE_RUN_LOGS"]) == ("gemini-live", str(tmp_path / "logs"))


def test_a_replacement_bridge_gets_what_is_left_of_the_limit(tmp_path):
    log = tmp_path / "brain.jsonl"
    env = {"OPENSKYDIVE_BRAIN_CAP_USD": "2"}
    assert job_lines.with_cap_left(env, log) == {"OPENSKYDIVE_BRAIN_CAP_USD": "2.000000"}
    log.write_text('{"usage_usd": 0.5}\n{"handed": 1}\n{"usage_usd": 0.75}\n', encoding="utf-8")
    assert job_lines.with_cap_left(env, log) == {"OPENSKYDIVE_BRAIN_CAP_USD": "0.750000"}
    log.write_text('{"usage_usd": 2.5}\n', encoding="utf-8")
    assert job_lines.with_cap_left(env, log) == {"OPENSKYDIVE_BRAIN_CAP_USD": "0.000000"}


def test_what_the_live_brain_counted_is_the_turns_cost(tmp_path):
    desk = Desk(tmp_path, [[DONE], [DONE]])
    (tmp_path / "brain.jsonl").write_text('{"usage_usd": 0.5, "input_tokens": 9}\n{"call": 1, "ms": 7}\n', encoding="utf-8")
    started = desk.bridges[0].send

    def send(message):
        started(message)
        if message["type"] == "start":
            with (tmp_path / "brain.jsonl").open("a", encoding="utf-8") as file:
                file.write('{"usage_usd": 0.25, "input_tokens": 9}\n')

    desk.bridges[0].send = send
    desk.play()
    assert desk.lines()[0]["usd"] == 0.25


@pytest.mark.parametrize("line", ['{"dir": "reply", "type": "done"}', "[]", "3", "words"])
def test_only_events_count_as_events(line):
    assert job_lines._event(line) is None


@pytest.fixture
def silent():
    bridge = job_lines.Bridge([sys.executable, "-c", "import time; time.sleep(60)"], {})
    yield bridge
    bridge._process.kill()


def test_a_process_that_ended_is_known_to_have_ended(silent):
    assert silent.drain() is True
    silent.kill()
    assert silent.drain() is False


def test_waiting_for_an_event_takes_its_time(silent):
    began = time.monotonic()
    assert silent.next(0.3) is None
    assert time.monotonic() - began >= 0.3


def test_on_windows_the_whole_process_tree_ends_and_says_nothing_to_the_test(silent, monkeypatch):
    ran = []
    monkeypatch.setattr(job_lines.sys, "platform", "win32")
    monkeypatch.setattr(job_lines.subprocess, "run", lambda *args, **kwargs: ran.append((args, kwargs)))
    silent.kill()
    assert ran == [((["taskkill", "/F", "/T", "/PID", str(silent._process.pid)],), {"capture_output": True})]


class Screen:
    """Windows that refuses SetForegroundWindow to a program that has been running, and grants it to one that just started."""

    def __init__(self, front: int, owners: dict[int, int]) -> None:
        self.front, self.owners, self.asked = front, owners, []
        self.clicks: list[tuple[tuple[int, int], int]] = []
        self.on_top, self.free_from, self.scaling = 7, 700, [-4]
        self.WindowFromPoint = lambda place: self.on_top
        self.GetAncestor = lambda window, which: window.value
        self.GetWindowDpiAwarenessContext = lambda window: -1
        self.SetThreadDpiAwarenessContext = lambda context: self._scale(ctypes.c_ssize_t(context.value).value)
        self.GetForegroundWindow = lambda: self.front  # a function, as in ctypes, takes a restype

    def _scale(self, context: int) -> int:
        self.scaling.append(context)
        return self.scaling[-2]

    def GetWindowThreadProcessId(self, window, pid) -> int:
        pid._obj.value = self.owners.get(getattr(window, "value", window), 0)
        return 1

    def IsIconic(self, window: int) -> bool:
        return False

    def SetCursorPos(self, x: int, y: int) -> None:
        self.pointer = (x, y)

    def mouse_event(self, flags: int, *rest: int) -> None:
        self.clicks.append((self.pointer, flags))
        self.front = self.on_top

    def GetWindowRect(self, window, edge) -> None:
        edge._obj.left, edge._obj.top, edge._obj.right, edge._obj.bottom = 100, 50, 1100, 650

    def SendMessageTimeoutW(self, window, message: int, wide: int, place, flags: int, within: int, hit) -> None:
        x = place.value & 0xFFFF
        hit._obj.value = 2 if x >= self.free_from else 1  # the title bar, or something inside the window

    def SetForegroundWindow(self, window) -> int:
        return 0

    def SetWindowPos(self, window, after, x: int, y: int, wide: int, high: int, flags: int) -> int:
        self.raised.append((window.value, after.value, self.front))
        assert flags == 0x13  # it does not move, size or activate the window
        self.on_top = window.value if self.can_rise else self.on_top
        return 1

    def IsHungAppWindow(self, window) -> bool:
        return self.hung

    def GetWindowLongW(self, window, which: int) -> int:
        return self.style

    def GetClassNameW(self, window, name, size: int) -> int:
        name.value = "LockScreen"
        return len(name.value)

    def new_process(self, target: int, front: int, wanted) -> bool:
        self.asked.append((target, front))
        self.front = target
        return True


@pytest.fixture
def screen(monkeypatch):
    made = Screen(5, {5: 1, 7: 42})
    monkeypatch.setattr(job_lines.ctypes, "windll", SimpleNamespace(user32=made), raising=False)
    monkeypatch.setattr(job_lines, "WindowsShow", lambda: WindowsShow(made, SimpleNamespace(), list, lambda *args: made.new_process(*args)))
    monkeypatch.setattr(job_lines.sys, "platform", "win32")
    made.waits, made.raised, made.can_rise, made.hung, made.style = [], [], False, False, 0
    monkeypatch.setattr(job_lines.time, "sleep", made.waits.append)
    return made


def test_a_window_comes_forward_although_windows_refuses_a_running_program(screen):
    assert job_lines.window_to_front(7, 42) is True
    assert screen.asked == [(7, 5)]
    assert job_lines.window_to_front(7, 42) is True
    assert screen.asked == [(7, 5)]  # it is in front already


def test_only_the_named_process_gets_its_window_brought_forward(screen):
    assert job_lines.window_to_front(7, 99) is False
    assert job_lines.window_to_front(8, 42) is False
    assert (screen.front, screen.asked) == (5, [])


def test_a_window_that_windows_keeps_behind_gets_a_click_on_its_title_bar(screen, monkeypatch):
    monkeypatch.setattr(screen, "new_process", lambda *args: True)
    assert job_lines.window_to_front(7, 99) is False
    assert screen.clicks == []
    assert job_lines.window_to_front(7, 42) is True
    assert screen.clicks == [((700, 66), 2), ((700, 66), 4)]  # the first spot that is free, pressed and let go
    assert screen.scaling == [-4, -1, -4]  # measured as the window measures, and set back


@pytest.mark.parametrize("covered", [{"on_top": 5}, {"free_from": 5000}])
def test_a_title_bar_that_is_covered_or_full_is_never_clicked(screen, monkeypatch, covered):
    monkeypatch.setattr(screen, "new_process", lambda *args: True)
    for name, value in covered.items():
        monkeypatch.setattr(screen, name, value)
    assert job_lines.window_to_front(7, 42) is False
    assert (screen.clicks, screen.scaling[-1]) == ([], -4)


def test_a_window_under_others_is_raised_first_and_not_kept_above_them(screen, monkeypatch):
    monkeypatch.setattr(screen, "new_process", lambda *args: True)
    screen.on_top, screen.can_rise = 5, True
    assert job_lines.window_to_front(7, 42) is True
    assert len(screen.clicks) == 2
    below, above = ctypes.c_void_p(-2).value, ctypes.c_void_p(-1).value
    assert screen.raised == [(7, above, 5), (7, below, 7)]  # lowered once the click has brought it forward


def test_a_window_that_does_not_answer_is_left_alone_and_one_kept_on_top_stays_so(screen):
    screen.hung = True
    assert job_lines.click_title_bar(7) is False and (screen.raised, screen.clicks) == ([], [])
    screen.hung, screen.style, screen.on_top = False, 8, 7
    assert job_lines.click_title_bar(7) is True and screen.raised == []


def test_a_click_that_does_not_bring_the_window_forward_still_lets_it_down(screen, monkeypatch):
    screen.on_top, screen.can_rise = 5, True
    monkeypatch.setattr(screen, "mouse_event", lambda *args: None)
    job_lines.click_title_bar(7)
    assert len(screen.raised) == 2 and 0.2 <= sum(screen.waits) <= 1


def test_a_window_that_stays_behind_or_changes_its_owner_is_not_confirmed(screen, monkeypatch):
    monkeypatch.setattr(screen, "new_process", lambda *args: True)
    monkeypatch.setattr(screen, "mouse_event", lambda *args: None)
    assert job_lines.window_to_front(7, 42) is False

    def recycled(*args):
        screen.front, screen.owners[7] = 7, 99
        return True

    monkeypatch.setattr(screen, "new_process", recycled)
    assert job_lines.window_to_front(7, 42) is False


def test_a_refusal_that_passes_is_tried_again_and_one_that_stays_is_given_up(screen, monkeypatch, capsys):
    answers = [False, False, True]

    def now_and_then(*args):
        screen.front = 7 if (done := answers.pop(0)) else screen.front
        return done

    monkeypatch.setattr(screen, "new_process", now_and_then)
    monkeypatch.setattr(screen, "on_top", 5)
    assert job_lines.window_to_front(7, 42) is True
    assert (screen.waits.count(job_lines.FRONT_WAIT), screen.clicks) == (2, [])

    screen.front, answers[:] = 5, [False] * 9
    assert job_lines.window_to_front(7, 42) is False
    assert len(answers) == 9 - job_lines.FRONT_TRIES and job_lines.FRONT_WAIT > 0.5
    assert "LockScreen" in capsys.readouterr().err


def test_only_windows_brings_a_window_forward(screen, monkeypatch):
    monkeypatch.setattr(job_lines.sys, "platform", "linux")
    assert job_lines.window_to_front(7, 42) is False
    assert screen.asked == []


@pytest.mark.parametrize("argv", [["--agent", "one"], ["--out", "x"]])
def test_the_agent_and_the_folder_must_be_named(argv):
    with pytest.raises(SystemExit):
        job_lines.main(argv)


def test_a_missing_key_stops_before_the_first_goal(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("OPENSKYDIVE_PROVIDER", raising=False)
    code, said = _run(monkeypatch, capsys, tmp_path, ["not read"])
    assert (code, said.out) == (2, "")
    assert "OPENROUTER_API_KEY" in said.err

@pytest.mark.parametrize("new", [True, False])
def test_unconfirmed_window_never_receives_a_goal(tmp_path, new):
    desk = Desk(tmp_path, [[DONE], [DONE]])
    if not new:
        desk.play()
    desk.turns._to_front = lambda window, pid: False
    before = list(desk.bridges[0].sent)
    with pytest.raises(RuntimeError, match="foreground"):
        desk.play(new=new)
    assert desk.bridges[0].sent == before


def test_a_missing_target_never_starts_a_job(tmp_path):
    desk = Desk(tmp_path, [[DONE]])
    with pytest.raises(RuntimeError, match="foreground"):
        desk.turns.play(Goal("Book it.", True, (), 150))
    assert not desk.bridges[0].sent


def test_default_bridge_requires_an_isolated_desktop(tmp_path, monkeypatch):
    monkeypatch.setattr(job_lines.Turns, "ready", lambda self: pytest.fail("started a bridge"))
    monkeypatch.setattr(job_lines, "bridge_env", lambda *args: {})
    assert job_lines.main(["--agent", "one", "--out", str(tmp_path / "out")]) == 1
    assert not (tmp_path / "out").exists()


def test_scripted_batch_keeps_all_48_jobs_and_followups_in_order(monkeypatch, capsys, tmp_path):
    turns = [(n, turn) for n in range(1, 49) for turn in range(1, 3 if n % 9 == 0 else 2)]
    goals = [_goal(f"Task {n}, part {turn}", new=turn == 1) for n, turn in turns]
    code, said = _run(monkeypatch, capsys, tmp_path, goals, "--", sys.executable, str(SCRIPTED))
    assert code == 0
    assert [json.loads(line)["end"] for line in said.out.splitlines()] == ["done"] * 53
    rows = (tmp_path / "out" / "jobs.jsonl").read_text(encoding="utf-8").splitlines()
    assert [(r["n"], r["turn"]) for r in map(json.loads, rows)] == turns


def test_scripted_mode_requires_a_test_double(tmp_path):
    with pytest.raises(SystemExit):
        job_lines.main(["--agent", "one", "--out", str(tmp_path / "out"), "--scripted"])


def test_job_log_scrubs_text_before_writing(tmp_path, monkeypatch):
    monkeypatch.setattr(job_lines.Redactor, "from_env", lambda env: SimpleNamespace(scrub=lambda s: s.replace("Ada", "***")))
    desk = Desk(tmp_path, [[DONE]])
    desk.play("Book for Ada")
    assert desk.lines()[0]["goal"] == "Book for ***"
