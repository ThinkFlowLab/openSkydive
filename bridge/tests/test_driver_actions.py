"""qa/live's record of what the driver did in a run, from the driver's own log (no desktop, no driver)."""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

LIVE = Path(__file__).resolve().parents[2] / "qa" / "live"
sys.path.insert(0, str(LIVE))

import pytest  # noqa: E402

import driver_actions  # noqa: E402

BEGAN = 1_700_000_000.0


def _line(at: float, kind: str, call: int | None = 1, **fields: object) -> str:
    stamp = datetime.fromtimestamp(BEGAN + at, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return json.dumps({"timestamp": stamp, "kind": kind, **fields, "executionId": call}, separators=(",", ":"))


def _action(name: str, kind: str, start: float, ms: float, between: tuple[str, ...] = (), **end: object) -> list[str]:
    return [_line(start, "sdk_operation_start", operationId=name, operationType=kind), *between,
            _line(start + ms / 1000, "sdk_operation_end", operationId=name, operationType=kind, durationMs=ms,
                  **{"status": "ok", **end})]


def _seen(at: float, name: str, scope: str) -> str:
    return _line(at, "observation_captured", scope=f"instance:A:3:{scope}", operationId=name, text="SECRET window")


def _input(at: float, kind: str) -> str:
    return _line(at, "command_start", method="execute", params={"command": {"kind": kind, "text": "SECRET typed"}})


def _read(folder: Path, *lines: str) -> list[dict]:
    (folder / "session.jsonl").write_text("\n".join(lines), encoding="utf-8")
    return driver_actions.read(folder, BEGAN, BEGAN + 60)


def test_a_call_says_what_it_did_and_how_long_each_action_took(tmp_path):
    code = 'app = computer.app("SECRET")\napp.scroll("down", at=p)\ntime.sleep(1)\napp.read(view="image")\napp.read()'
    calls = _read(
        tmp_path, _line(2.0, "execution_start", title="SECRET title", code=code),
        *_action("a", "UIPointer", 2.1, 700.4, (_input(2.2, "pointer_sequence"),)),
        *_action("b", "ObserveUI", 3.9, 90.0, (_seen(3.95, "b", "app:image"),)),
        *_action("c", "ObserveUI", 4.0, 300.0, (_seen(4.1, "c", "window:0:tree"),)),
        _line(4.4, "execution_end", durationMs=2400.0, isError=False, content=[{"text": "SECRET answer"}]))
    assert calls == [{"start_s": 2.0, "s": 2.4, "error": False, "does": ["scroll", "sleep", "read"], "actions": [
        {"kind": "pointer", "start_s": 2.1, "s": 0.7, "error": False},
        {"kind": "screenshot", "start_s": 3.9, "s": 0.09, "error": False},
        {"kind": "accessibility read", "start_s": 4.0, "s": 0.3, "error": False}]}]


def test_nothing_of_the_code_or_the_screen_is_in_the_record(tmp_path):
    code = 'computer.app("SECRET").SECRET_method("SECRET")\nSECRET.click()'
    calls = _read(tmp_path, _line(1.0, "execution_start", title="SECRET", code=code),
                  *_action("a", "SECRET words of a window", 1.1, 5.0, (_input(1.1, "SECRET words"),)),
                  _line(1.2, "execution_end", durationMs=200.0, isError=True, content=[{"text": "SECRET"}]))
    assert calls[0]["does"] == ["click"] and calls[0]["actions"][0]["kind"] == "other"
    assert "SECRET" not in json.dumps(calls)


def test_a_click_is_named_by_its_input_although_the_driver_reads_the_window_after_it(tmp_path):
    calls = _read(tmp_path, _line(1.0, "execution_start", title="", code="e.click()"),
                  *_action("a", "ActOnElement", 1.0, 400.0, (
                      _line(1.0, "command_start", method="inspect"), _input(1.1, "prepare_receiver"),
                      _input(1.2, "native_action"), _line(1.2, "command_start", method="inspect"),
                      _seen(1.3, "a", "app:tree"))),
                  _line(1.5, "execution_end", durationMs=500.0, isError=False))
    assert [action["kind"] for action in calls[0]["actions"]] == ["control action"]


def test_a_call_and_an_action_cut_off_last_until_the_run_ended(tmp_path):
    calls = _read(tmp_path, _line(50.0, "execution_start", title="", code="broken ("),
                  _line(55.0, "sdk_operation_start", operationId="a", operationType="DiscoverApps"))
    assert calls == [{"start_s": 50.0, "s": 10.0, "error": True, "does": [], "actions": [
        {"kind": "list apps", "start_s": 55.0, "s": 5.0, "error": True}]}]


def test_an_action_lasts_no_longer_than_its_call(tmp_path):
    calls = _read(tmp_path, _line(10.0, "execution_start", title="", code="app.press_key('a')"),
                  _line(12.0, "sdk_operation_start", operationId="a", operationType="UIKeyboard"),
                  _line(13.0, "sdk_operation_start", operationId="b", operationType="DiscoverApps"),
                  _line(15.0, "execution_end", durationMs=5000.0, isError=True),
                  _line(15.1, "sdk_operation_start", operationId="c", operationType="DiscoverApps"),
                  _line(20.0, "sdk_operation_end", operationId="b", operationType="DiscoverApps", durationMs=7000.0, status="ok"))
    assert [(action["start_s"], action["s"]) for action in calls[0]["actions"]] == [(12.0, 3.0), (13.0, 2.0), (15.1, 0.0)]


def test_only_the_runs_own_calls_are_kept_in_order_across_sessions_with_the_same_numbers(tmp_path):
    for name, at in (("b", 5.0), ("a", 9.0), ("c", -3.0), ("d", 61.0), ("e", 60.0), ("f", 0.0)):
        lines = [_line(at, "execution_start", title="", code="app.read()"),
                 _line(at + 1, "execution_end", durationMs=1000.0, isError=False)]
        (tmp_path / f"{name}.jsonl").write_text("\n".join(lines), encoding="utf-8")
    assert [call["start_s"] for call in driver_actions.read(tmp_path, BEGAN, BEGAN + 60)] == [0.0, 5.0, 9.0, 60.0]


def test_an_action_outside_a_call_and_a_damaged_line_do_not_cost_the_record(tmp_path):
    calls = _read(tmp_path, *_action("x", "DiscoverApps", 0.5, 10.0), '{"timestamp":"broken","kind":"execution_start"',
                  _line(1.0, "execution_start", title="", code="app.read()"),
                  *_action("y", "ObserveUI", 1.0, 10.0, status="error"),
                  _line(2.0, "execution_end", durationMs=1000.0, isError=True))
    assert calls == [{"start_s": 1.0, "s": 1.0, "error": True, "does": ["read"], "actions": [
        {"kind": "read, not shown", "start_s": 1.0, "s": 0.01, "error": True}]}]


def test_a_run_without_driver_calls_is_told_from_one_whose_log_is_missing(tmp_path):
    (tmp_path / "notes.txt").write_text(_line(1.0, "execution_start", title="", code=""), encoding="utf-8")
    assert driver_actions.read(tmp_path, BEGAN, BEGAN + 60) == []
    assert driver_actions.read(tmp_path / "none", BEGAN, BEGAN + 60) is None


def test_the_drivers_log_is_read_where_the_driver_writes_it():
    assert driver_actions.log_folder({}) == Path.home() / ".computer-use" / "logs"
    assert driver_actions.log_folder({"COMPUTER_USE_LOG_DIR": "/logs"}) == Path("/logs")


def test_a_poll_for_a_text_is_an_accessibility_read_that_the_model_is_not_shown(tmp_path):
    inspect = (_line(1.1, "command_start", method="inspect"),)
    calls = _read(tmp_path, _line(1.0, "execution_start", title="", code='app.read(until_text="SECRET")'),
                  *_action("a", "ObserveUI", 1.0, 200.0, inspect),
                  *_action("b", "ObserveUI", 1.3, 200.0, (*inspect, _seen(1.4, "b", "app:tree"))),
                  _line(1.6, "execution_end", durationMs=600.0, isError=False))
    assert [action["kind"] for action in calls[0]["actions"]] == ["accessibility read, not shown", "accessibility read"]


def test_an_action_that_began_after_the_run_and_was_cut_off_takes_no_time(tmp_path):
    calls = _read(tmp_path, _line(59.0, "execution_start", title="", code=""),
                  _line(60.5, "sdk_operation_start", operationId="a", operationType="DiscoverApps"))
    assert calls[0]["actions"][0]["s"] == 0.0


@pytest.mark.parametrize("event", [
    {"kind": "sdk_operation_start"}, {"kind": "observation_captured", "operationId": "a", "scope": None},
    {"kind": "command_start", "method": "execute", "params": None}, {"kind": "execution_end", "durationMs": None}])
def test_an_event_of_another_shape_does_not_cost_the_benchmarks_record(tmp_path, capsys, event):
    lines = [_line(1.0, "execution_start", title="", code="app.read()"),
             _line(1.0, "sdk_operation_start", operationId="a", operationType="ObserveUI"), _line(1.1, **event)]
    assert _read(tmp_path, *lines) is None
    assert "The driver's log was not read" in capsys.readouterr().err


def test_code_nested_too_deep_to_parse_names_nothing():
    assert driver_actions.methods("-" * 200_000 + "1") == []


def test_a_log_last_written_before_the_run_is_not_opened(tmp_path):
    old = tmp_path / "old.jsonl"
    old.write_text(_line(1.0, "execution_start", title="", code="app.read()"), encoding="utf-8")
    os.utime(old, (BEGAN - 1, BEGAN - 1))
    assert driver_actions.read(tmp_path, BEGAN, BEGAN + 60) == []
    os.utime(old, (BEGAN, BEGAN))
    assert len(driver_actions.read(tmp_path, BEGAN, BEGAN + 60) or []) == 1
