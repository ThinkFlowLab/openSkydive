"""The speed profile page: benchmark runs of one or more versions, from results folders or the release check's saved file."""

import json
import re
import sys
from pathlib import Path

import pytest

from tests import release_path  # noqa: F401 - makes qa/release importable

import release_compare
import speed_profile
from speed_profile import page, read, recorded, save

CALLS = [
    {"start_s": 0.1, "s": 0.2, "error": False, "does": ["read"], "actions": [{"kind": "accessibility read", "start_s": 0.1, "s": 0.2, "error": False}]},
    {"start_s": 3.0, "s": 5.0, "error": False, "does": ["sleep", "read"], "actions": [{"kind": "screenshot", "start_s": 7.8, "s": 0.2, "error": False}]},
    {"start_s": 8.5, "s": 0.5, "error": True, "does": ["click"], "actions": [{"kind": "pointer", "start_s": 8.5, "s": 0.5, "error": True}]}]
PROFILE = {"first_step_s": 0.1, "ended_s": 12.0, "brain_calls": 3, "model_calls": [{"start_s": 1.0, "s": 2.0}, {"start_s": 8.0, "s": 0.4}, {"start_s": 10.0, "s": 2.0}],
           "waiting_on_hearing_s": 0.8, "waiting_on_brain_s": 4.4, "waiting_on_hands_s": 5.7, "waiting_on_between_steps_s": 1.1}


def _run(number: int = 1, **more: object) -> dict:
    return {"item": "export", "run": number, "cold": number == 0, "start": 100.0 * number, "end": 100.0 * number + 12, "wall_s": 12.0, "ok": True,
            "valid": True, "ending": "done", "model": "m", "agent": "jiuwen", "end_event": {"type": "done", "steps": 2}, "profile": PROFILE, "driver_calls": CALLS, **more}


def _folder(path: Path, *runs: dict) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "runs.jsonl").write_text("\n".join(map(json.dumps, runs)), encoding="utf-8")
    return path


def _events(folder: Path, name: str, start: float, *titles: tuple[float, str]) -> None:
    lines = [{"t": start, "ev": {"type": "thinking"}}, *({"t": start + at, "ev": {"type": "step", "title": title}} for at, title in titles)]
    (folder / f"{name}.events.jsonl").write_text("\n".join(map(json.dumps, lines)), encoding="utf-8")


def _shown(text: str) -> dict:
    return json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', text, re.S).group(1))


def test_a_runs_turns_are_the_models_call_and_what_the_driver_then_did(tmp_path):
    folder = _folder(tmp_path / "a", _run())
    _events(folder, "20261229T010203Z_export_r1", 100.0, (3.0, "Wait for 100%"), (8.5, "Click Download"))
    turns = recorded(folder)[0].timings.turns
    assert [(turn.title, turn.kinds, turn.error) for turn in turns] == [
        ("Before the first model call", ["accessibility read"], False), ("Wait for 100%", ["screenshot", "pause"], False),
        ("Click Download", ["pointer"], True), ("Final answer", [], False)]
    assert [(turn.start_s, turn.model_s, turn.tools) for turn in turns] == [
        (0.0, 0.0, [(0.1, 0.2)]), (1.0, 2.0, [(3.0, 5.0)]), (8.0, 0.4, [(8.5, 0.5)]), (10.0, 2.0, [])]


def test_titles_come_from_the_same_run_and_task_only(tmp_path):
    folder = _folder(tmp_path / "a", _run(item="calc"))
    _events(folder, "20261229T010203Z_jiuwen-calc_r1", 100.0, (3.0, "Type the sum"))
    _events(folder, "20261229T010203Z_calc-long_r1", 100.0, (3.0, "Another task"))
    _events(folder, "20261228T010203Z_calc_r1", 5.0, (98.0, "An earlier start of the benchmark"))
    assert [turn.title for turn in recorded(folder)[0].timings.turns] == ["Before the first model call", "Type the sum", "No step reported", "Final answer"]


@pytest.mark.parametrize(("began", "same"), [(99.9, False), (100.0, True), (112.0, True), (112.1, False)])
def test_a_file_of_events_belongs_to_the_run_it_began_in(tmp_path, began, same):
    folder = _folder(tmp_path / "a", _run())
    _events(folder, "20261229T010203Z_export_r1", began, (103.0 - began, "Wait"))
    assert (recorded(folder)[0].timings.turns[1].title == "Wait") is same


def test_what_starts_with_a_model_call_belongs_to_that_turn_only(tmp_path):
    call = {**CALLS[2], "start_s": 8.0}
    folder = _folder(tmp_path / "a", _run(driver_calls=[call]))
    _events(folder, "20261229T010203Z_export_r1", 100.0, (8.0, "Click"))
    assert [(turn.start_s, turn.title, len(turn.tools)) for turn in recorded(folder)[0].timings.turns] == [
        (1.0, "No step reported", 0), (8.0, "Click", 1), (10.0, "Final answer", 0)]


def test_a_run_cut_off_while_it_acted_has_no_final_answer(tmp_path):
    late = {**CALLS[2], "start_s": 11.0}
    assert recorded(_folder(tmp_path / "a", _run(driver_calls=[late])))[0].timings.turns[-1].title == "No step reported"


def test_a_turn_with_several_steps_names_each_once(tmp_path):
    folder = _folder(tmp_path / "a", _run())
    _events(folder, "20261229T010203Z_export_r1", 100.0, (3.0, "Tick"), (3.1, "Tick"), (3.2, "Scroll"))
    assert recorded(folder)[0].timings.turns[1].title == "Tick; Scroll"


def test_a_run_keeps_what_the_person_waited_on_and_each_actions_time(tmp_path):
    run = recorded(_folder(tmp_path / "a", _run()))[0]
    assert (run.item, run.run, run.ok, run.ending, run.model, run.wall_s) == ("export", 1, True, "done", "m", 12.0)
    kept = run.timings.model_dump(exclude={"turns"})
    assert kept == {"brain_s": 4.4, "hands_s": 5.7, "between_s": 1.1, "hearing_s": 0.8, "model_calls": 3, "steps": 2, "first_step_s": 0.1,
                    "actions": [("accessibility read", 0.2), ("screenshot", 0.2), ("pointer", 0.5)]}


@pytest.mark.parametrize("lost", ["profile", "driver_calls"])
def test_a_run_whose_times_were_not_read_still_counts_as_right_or_wrong(tmp_path, lost):
    run = recorded(_folder(tmp_path / "a", _run(**{lost: None}, ok=False, ending="timeout", end_event=None)))[0]
    assert run.timings is None and not run.ok and run.ending == "timeout"


def test_a_run_recorded_before_the_timings_existed_has_none(tmp_path):
    run = _run()
    del run["driver_calls"], run["profile"], run["end_event"]
    assert recorded(_folder(tmp_path / "a", run))[0].timings is None


def test_a_run_that_timed_out_in_a_model_call_has_no_final_answer(tmp_path):
    assert recorded(_folder(tmp_path / "a", _run(ending="timeout")))[0].timings.turns[-1].title == "No step reported"


def test_cold_paused_and_skipped_runs_are_left_out(tmp_path):
    skipped = {"item": "calc", "run": 1, "cold": False, "skipped": "no calculator", "ok": None, "valid": False}
    assert [run.run for run in recorded(_folder(tmp_path / "a", _run(0), _run(1), _run(2, valid=False), skipped))] == [1]


def test_the_page_has_every_version_in_the_order_given_with_its_folders_together(tmp_path):
    named = [("old", _folder(tmp_path / "a", _run())), ("new", _folder(tmp_path / "b", _run())), ("old", _folder(tmp_path / "c", _run(2)))]
    shown = _shown(page(read(named)))
    assert [(version["name"], [run["run"] for run in version["runs"]]) for version in shown] == [("old", [1, 2]), ("new", [1])]


def test_text_of_a_run_cannot_end_the_pages_data(tmp_path):
    folder = _folder(tmp_path / "a", _run())
    _events(folder, "20261229T010203Z_export_r1", 100.0, (3.0, "</script><script>alert(1)</script> <!--"))
    text = page(read([("<b>new</b>", folder)]))
    assert "<script>alert" not in text and "<!--" not in text and "<b>new" not in text
    assert _shown(text)[0]["runs"][0]["timings"]["turns"][1]["title"] == "</script><script>alert(1)</script> <!--"


def test_a_saved_file_is_read_like_a_folder_and_one_from_before_has_no_runs(tmp_path):
    runs = recorded(_folder(tmp_path / "a", _run()))
    saved = tmp_path / "warm.json"
    saved.write_text(json.dumps({"commit": "aaa", "profile": [run.model_dump() for run in runs]}), encoding="utf-8")
    assert read([("last", saved)])["last"] == runs
    saved.write_text(json.dumps({"commit": "aaa"}), encoding="utf-8")
    assert read([("last", saved)]) == {"last": []}


def test_timings_saved_with_the_release_checks_results_leave_those_readable(tmp_path):
    warm = tmp_path / "warm.json"
    run = release_compare.Run(ok=True, valid=True, wall_s=12.0, calls=3, model="m")
    results = {item: [run, run] for item in release_compare.ITEMS}
    warm.write_text(release_compare.Baseline(commit="aaa", platform=sys.platform, model="m", runs=results).model_dump_json(), encoding="utf-8")
    runs = recorded(_folder(tmp_path / "a", _run()))
    save(runs, warm)
    assert read([("last", warm)])["last"] == runs
    assert release_compare.saved_runs(warm, "aaa", "m") == results
    warm.write_text(json.dumps({**json.loads(warm.read_text(encoding="utf-8")), "profile": [{"item": 1}]}), encoding="utf-8")
    assert release_compare.saved_runs(warm, "aaa", "m") == results


def test_a_write_that_stops_half_way_leaves_the_saved_results_whole(tmp_path, monkeypatch):
    warm = tmp_path / "warm.json"
    warm.write_text('{"commit": "aaa"}', encoding="utf-8")
    whole = Path.write_text

    def full_disk(path: Path, text: str, encoding: str) -> int:
        whole(path, text[:9], encoding=encoding)
        raise OSError("no space left")

    runs = recorded(_folder(tmp_path / "a", _run()))
    monkeypatch.setattr(Path, "write_text", full_disk)
    with pytest.raises(OSError):
        save(runs, warm)
    assert json.loads(warm.read_text(encoding="utf-8")) == {"commit": "aaa"}


def test_saved_timings_of_another_shape_are_told_and_left_out(tmp_path, capsys):
    warm = tmp_path / "warm.json"
    warm.write_text('{"profile": [{"item": "SECRET"}]}', encoding="utf-8")
    assert read([("last", warm), ("new", _folder(tmp_path / "a", _run()))])["last"] == []
    told = capsys.readouterr().err
    assert "last: the timings saved at" in told and "SECRET" not in told


def test_the_command_saves_the_last_versions_timings_where_results_were_saved(tmp_path, monkeypatch, capsys):
    old, new, warm = _folder(tmp_path / "a", _run(1)), _folder(tmp_path / "b", _run(2)), tmp_path / "warm.json"
    monkeypatch.setattr(sys, "argv", ["speed_profile.py", "--out", str(tmp_path / "p.html"), "--save-in", str(warm), f"old={old}", f"other={old}", f"new={new}"])
    speed_profile.main()
    assert not warm.exists() and "no complete results" in capsys.readouterr().err
    warm.write_text("{}", encoding="utf-8")
    speed_profile.main()
    assert [run.run for run in read([("saved", warm)])["saved"]] == [2]


def test_a_line_separator_in_a_title_does_not_end_the_line(tmp_path):
    folder = _folder(tmp_path / "a", _run())
    line = {"t": 100.0, "ev": {"type": "step", "title": "Read\u2028the\u0085page"}}
    (folder / "20261229T010203Z_export_r1.events.jsonl").write_text(json.dumps(line, ensure_ascii=False) + "\n", encoding="utf-8")
    assert recorded(folder)[0].timings.turns[0].title == "Before the first model call"
    assert speed_profile._titles(folder, _run()) == [(0.0, "Read\u2028the\u0085page")]


def test_a_folder_of_two_agents_is_refused(tmp_path):
    with pytest.raises(ValueError, match="default, jiuwen"):
        recorded(_folder(tmp_path / "a", _run(agent="jiuwen"), _run(2, agent="default")))


def test_a_missing_place_is_told_and_shown_as_a_version_without_runs(tmp_path, capsys):
    assert read([("last", tmp_path / "warm.json")]) == {"last": []}
    assert "last: nothing recorded at" in capsys.readouterr().err


def test_the_command_writes_the_page(tmp_path, monkeypatch, capsys):
    out = tmp_path / "profile.html"
    monkeypatch.setattr(sys, "argv", ["speed_profile.py", "--out", str(out), f"new={_folder(tmp_path / 'a', _run())}"])
    speed_profile.main()
    assert _shown(out.read_text(encoding="utf-8"))[0]["name"] == "new" and str(out) in capsys.readouterr().out


def test_the_command_needs_a_place_for_the_page(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["speed_profile.py", f"new={_folder(tmp_path / 'a', _run())}"])
    with pytest.raises(SystemExit):
        speed_profile.main()
