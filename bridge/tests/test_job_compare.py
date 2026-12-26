"""qa/live's comparison of two result folders, job by job: what got worse, what is slower, and what cannot be compared."""

import json
import sys
from pathlib import Path

import pytest

LIVE = Path(__file__).resolve().parents[2] / "qa" / "live"
sys.path.insert(0, str(LIVE))

import job_compare  # noqa: E402

PC = {"windows": "10.0.26100", "language": "en_US", "screen": [1920, 1080], "scale": 100}
SAME, WORSE, NOT_COMPARABLE = 0, 1, 2


def _run(folder, jobs, *, test="787b6bab", pc=PC, agent="cloud", tasks=None, goals=None, valid=True):
    """``jobs``: by name, (right, seconds to the last touch) and any other field of the test's record."""
    folder.mkdir(parents=True)
    results, lines = [], []
    for n, (name, (ok, last_s, *more)) in enumerate(jobs.items(), 1):
        extra = more[0] if more else {}
        turns = extra.get("goals", [f"Do {name}."])
        results.append({"task": name, "ok": ok, "verdict": "right" if ok else "wrong", "said_done": not ok,
                        "one_go": len(turns) == 1, "first_ms": 1000, "last_ms": round(last_s * 1000),
                        "turns": [{"goal": goal, "end": "done"} for goal in turns], **extra.get("record", {})})
        lines += [{"n": n, "turn": turn, "bridge": 1, "run": n, "goal": goal, "wall_s": last_s + 1, "model_calls": 2, "model_s": 1.0, "tool_s": 0.5,
                   "usd": 0.01, "usd_complete": True, "end": extra.get("end", "done"), "questions": [], "valid": valid, "provider_error": False, **extra.get("line", {})}
                  for turn, goal in enumerate(goals or turns, 1)]
    record = {"about": {"test": test, "tasks": tasks or len(jobs), "pc": pc}, "results": results}
    (folder / "record.json").write_text(json.dumps(record), encoding="utf-8")
    (folder / "meta.json").write_text(json.dumps({"agent": agent, "model": "m", "commit": folder.name}), encoding="utf-8")
    (folder / "jobs.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    return folder


@pytest.fixture
def compare(tmp_path, capsys):
    def run(before, after, **after_is):
        code = job_compare.main([str(_run(tmp_path / "before", before)), str(_run(tmp_path / "after", after, **after_is))])
        return code, capsys.readouterr().out

    return run


def test_the_same_numbers_are_no_change(compare):
    code, said = compare({"book a room": (True, 10)}, {"book a room": (True, 10)})
    assert code == SAME
    lines = said.splitlines()
    assert lines[2] == ("| book a room | 1 of 1 | 1 of 1 | right | 1.0 | 1.0 | 10.0 | 10.0 | 11.0 | 11.0 | 2 | 2 | 1.0 | 1.0 "
                        "| 0.5 | 0.5 | 0.0100 | 0.0100 | 0 | 0 |")
    assert lines[4:] == ["Right: 1 of 1 before, 1 of 1 after", "Worse: none", "Better: none",
                         'Said "done" and it was not: 0 before, 0 after',
                         "Ended by the model's provider, so neither worse nor better: none",
                         "Ended with a question after, to be read by hand: none",
                         "Began on a new bridge, so not in the time: none",
                         "Last touch: 10.0 s before, and +0.0 s in the middle over 1 job", "Cost: $0.01 before, $0.01 after"]


def test_a_job_that_went_wrong_is_named(compare):
    code, said = compare({"book a room": (True, 10), "move a visit": (True, 10)}, {"book a room": (True, 10), "move a visit": (False, 10)})
    assert code == WORSE
    assert "Worse: move a visit" in said
    assert 'Said "done" and it was not: 0 before, 1 after' in said


def test_a_job_that_is_right_now_is_no_loss(compare):
    code, said = compare({"book a room": (False, 10)}, {"book a room": (True, 10)})
    assert (code, "Better: book a room" in said) == (SAME, True)


@pytest.mark.parametrize(("seconds", "code"), [(13, SAME), (13.1, WORSE), (6.9, SAME)])
def test_slower_means_by_more_than_the_limit(compare, seconds, code):
    jobs = ("one", "two", "three")
    found, said = compare(dict.fromkeys(jobs, (True, 10)), dict.fromkeys(jobs, (True, seconds)))
    assert (found, "over 3 jobs" in said) == (code, True)


def test_time_counts_only_where_both_were_right_in_one_go(compare):
    two_parts = {"goals": ["Cancel it.", "Move it."]}
    code, said = compare({"a": (True, 10), "b": (False, 10), "c": (True, 10, two_parts)},
                         {"a": (True, 10), "b": (True, 90), "c": (True, 90, two_parts)})
    assert (code, "over 1 job" in said) == (SAME, True)


def test_a_job_with_two_parts_adds_up_its_turns(tmp_path):
    folder = _run(tmp_path / "run", {"c": (True, 10, {"goals": ["Cancel it.", "Move it."]})})
    [run] = job_compare.runs(folder)
    job = run.jobs["c"]
    assert (job.wall_s, job.model_calls, job.usd) == (22, 4, pytest.approx(0.02))


def test_a_cost_that_is_not_known_stays_unknown(compare):
    _, said = compare({"a": (True, 10)}, {"a": (True, 10, {"line": {"usd": None}})})
    assert "Cost: $0.01 before, unknown after" in said


def test_a_call_that_was_cut_short_makes_the_cost_a_lower_limit(compare):
    _, said = compare({"a": (True, 10)}, {"a": (True, 10, {"line": {"usd_complete": False}})})
    assert "Cost: $0.01 before, at least $0.01 after" in said


def test_a_job_on_a_replacement_bridge_is_named_and_not_timed(compare):
    code, said = compare({"a": (True, 10), "b": (True, 10)}, {"a": (True, 10), "b": (True, 90, {"line": {"bridge": 2, "run": 1}})})
    assert (code, "not in the time: b" in said, said.count("over 1 job\n")) == (SAME, True, 1)


def test_a_job_that_the_provider_ended_is_shown_apart(compare):
    code, said = compare({"a": (True, 10), "b": (True, 10)}, {"a": (True, 10), "b": (False, 10, {"line": {"provider_error": True}})})
    assert (code, "Worse: none" in said, "neither worse nor better: b" in said) == (SAME, True, True)
    assert "Right: 2 of 2 before, 1 of 2 after" in said  # still not right
    [row] = [line for line in said.splitlines() if line.startswith("| b ")]
    assert "| 0 of 1 | provider error |" in row


def test_the_other_runs_of_a_job_that_the_provider_ended_still_count(tmp_path, capsys):
    ended = {"line": {"provider_error": True}}
    _run(tmp_path / "before", {"a": (True, 10)})
    for n, job in enumerate([(False, 10, ended), (False, 10)]):
        _run(tmp_path / "after" / f"run-{n}", {"a": job})
    assert job_compare.main([str(tmp_path / "before"), str(tmp_path / "after")]) == WORSE
    assert "Worse: a" in capsys.readouterr().out


def test_a_job_that_ended_with_a_question_is_named(compare):
    _, said = compare({"a": (True, 10)}, {"a": (True, 10, {"end": "ask"})})
    assert "to be read by hand: a" in said


@pytest.mark.parametrize("name", ["meta.json", "jobs.jsonl", "record.json"])
@pytest.mark.parametrize("damage", [lambda path: path.unlink(), lambda path: path.write_text("{"), lambda path: path.write_text("{}")])
def test_a_missing_or_damaged_file_is_no_job_that_got_worse(tmp_path, capsys, name, damage):
    sides = [_run(tmp_path / side, {"a": (True, 10)}) for side in ("before", "after")]
    damage(sides[1] / name)
    assert job_compare.main(list(map(str, sides))) == NOT_COMPARABLE
    assert "after" in capsys.readouterr().out


@pytest.mark.parametrize(("change", "why"), [
    ({"test": "other"}, "test"),
    ({"agent": "one"}, "agent"),
    ({"pc": {**PC, "screen": [1024, 768]}}, "pc"),
    ({"tasks": 48}, "1 of 48 jobs"),
    ({"goals": ["Do something else."]}, "goals"),
    ({"valid": False}, "paused"),
])
def test_what_cannot_be_compared_says_why(compare, change, why):
    code, said = compare({"book a room": (True, 10)}, {"book a room": (True, 10)}, **change)
    assert (code, why in said) == (NOT_COMPARABLE, True)


def test_other_jobs_cannot_be_compared(compare):
    assert compare({"book a room": (True, 10)}, {"move a visit": (True, 10)})[0] == NOT_COMPARABLE


def test_a_job_that_broke_off_cannot_be_compared(compare):
    broken = (False, 10, {"record": {"error": "RuntimeError('a window did not open')"}})
    code, said = compare({"book a room": (True, 10)}, {"book a room": broken})
    assert (code, "a window did not open" in said) == (NOT_COMPARABLE, True)


def test_several_runs_of_a_side_count_as_shares_and_medians(tmp_path, capsys):
    for n, (ok, seconds) in enumerate([(True, 10), (True, 12), (True, 50)]):
        _run(tmp_path / "before" / f"run-{n}", {"book a room": (ok, seconds)})
    for n, (ok, seconds) in enumerate([(True, 11), (False, 12), (True, 13)]):
        _run(tmp_path / "after" / f"run-{n}", {"book a room": (ok, seconds)})
    code = job_compare.main([str(tmp_path / "before"), str(tmp_path / "after")])
    said = capsys.readouterr().out
    assert code == WORSE
    [row] = [line for line in said.splitlines() if line.startswith("| book a room")]
    assert "3 of 3 | 2 of 3" in row and "12.0 | 12.0" in row


def test_more_runs_on_one_side_are_no_better_result(tmp_path, capsys):
    _run(tmp_path / "before", {"book a room": (True, 10)})
    for n in range(2):
        _run(tmp_path / "after" / f"run-{n}", {"book a room": (True, 10)})
    assert job_compare.main([str(tmp_path / "before"), str(tmp_path / "after")]) == SAME
    assert "Better: none" in capsys.readouterr().out


def test_a_folder_without_a_run_says_so(tmp_path, capsys):
    (tmp_path / "empty").mkdir()
    assert job_compare.main([str(tmp_path / "empty"), str(tmp_path / "empty")]) == NOT_COMPARABLE
    assert "no record.json" in capsys.readouterr().out

@pytest.mark.parametrize("line", [{"n": 2}, {"turn": 2}])
def test_misnumbered_job_or_turn_is_not_comparable(compare, line):
    assert compare({"a": (True, 1)}, {"a": (True, 1, {"line": line})})[0] == NOT_COMPARABLE


def test_duplicate_job_cannot_overwrite_another(compare):
    jobs = {"a": (True, 1), "b": (True, 1, {"record": {"task": "a"}})}
    assert compare(jobs, jobs)[0] == NOT_COMPARABLE


def test_model_comparison_requires_explicit_opt_in(tmp_path):
    folders = []
    for model in ("before", "after"):
        folder = _run(tmp_path / model, {"a": (True, 1)})
        (folder / "meta.json").write_text(json.dumps({"agent": "one", "model": model}))
        folders.append(str(folder))
    assert job_compare.main(folders) == NOT_COMPARABLE
    assert job_compare.main(["--compare-models", *folders]) == SAME


def test_model_comparison_cannot_mix_agents_or_pool_different_models(tmp_path):
    before = _run(tmp_path / "before", {"a": (True, 1)})
    after = _run(tmp_path / "after" / "one", {"a": (True, 1)}, agent="one")
    args = ["--compare-models", str(before), str(after.parent)]
    assert job_compare.main(args) == NOT_COMPARABLE
    (after / "meta.json").write_text(json.dumps({"agent": "cloud", "model": "other"}))
    _run(after.parent / "two", {"a": (True, 1)})
    assert job_compare.main(args) == NOT_COMPARABLE
