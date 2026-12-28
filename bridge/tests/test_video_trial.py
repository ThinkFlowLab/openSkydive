"""The rules of qa/live/video_steps.py: what counts as a video command that worked in a real browser."""

from dataclasses import replace

import pytest

from tests import live_path  # noqa: F401
from video_steps import BESIDE, EITHER, KEYED, LEFT, NAMED, SEEKS, WINDOW, Look, Step, faults, steps_for, to_the_model
from openskydive_bridge.instant import match, video_request

BEFORE = Look(time=40.0, playing=True, full=False, keys=0, ads=0, skipped=0, text="abc", rate=1.0, covers=False, others=())
SKIP = Step("Clip", "skip 30 seconds", by=30)


def judged(step: Step, asked: int = 0, before: Look = BEFORE, **after: object) -> list[str]:
    return faults(step, before, replace(before, **after), 2.0, "done", "", asked)


@pytest.mark.parametrize("step, after", (
    (SKIP, {"time": 71.0}), (SKIP, {"time": 72.5}), (Step("Clip", "start over", to=0), {"time": 1.0}), (Step("Clip", "go to 2:30", to=150), {"time": 151.0}),
    (Step("Clip", "full screen", full=True), {"time": 41.0, "full": True}), (Step("Player", "skip the ad", skipped=1), {"time": 41.0, "skipped": 1}),
))
def test_what_did_what_it_says(step: Step, after: dict[str, object]) -> None:
    assert judged(step, **after) == []


@pytest.mark.parametrize("step, asked, after", (
    (SKIP, 0, {"time": 41.0}), (SKIP, 0, {"time": 74.0}), (SKIP, 1, {"time": 71.0}), (SKIP, 0, {"time": 71.0, "keys": 1}), (SKIP, 0, {"time": 71.0, "text": "labc"}),
    (SKIP, 0, {"time": 71.0, "playing": False}), (Step("Player", "skip the ad", skipped=1), 0, {"time": 41.0, "skipped": 1, "ads": 1}),
    (Step("Player", "skip the ad", skipped=1), 0, {"time": 41.0}), (Step("Clip", "full screen", full=True), 0, {"time": 41.0}),
    (to_the_model(SKIP), 0, {"time": 41.0}), (to_the_model(SKIP), 2, {"time": 41.0}), (to_the_model(SKIP), 1, {"time": 71.0}),
))
def test_what_did_not(step: Step, asked: int, after: dict[str, object]) -> None:
    assert len(judged(step, asked, **after)) == 1


def test_the_page_gets_as_many_keys_as_the_step_sends() -> None:
    keyed = replace(SKIP, keys=3)
    typed = replace(BEFORE, keys=2)
    assert judged(keyed, before=typed, time=71.0, keys=5) == []
    assert judged(keyed, before=typed, time=71.0, keys=3) == ["the page got 1 key(s) and its field says 'abc'"]


UNSURE = Step("Stuck", "skip 3 seconds", unsure=True)
MAY = "failed: This command may or may not have run: Skip the video forward by 0:03."


@pytest.mark.parametrize("ending, time, right", ((MAY, 42.0, True), ("done", 42.0, False), ("failed: openSkydive could not finish this command", 42.0, False), (MAY, 45.0, False)))
def test_an_ignored_request_must_be_told_as_not_known(ending: str, time: float, right: bool) -> None:
    assert (faults(UNSURE, BEFORE, replace(BEFORE, time=time), 2.0, ending, "", 0) == []) is right


def test_a_video_at_double_speed_goes_twice_as_far() -> None:
    fast = replace(BEFORE, rate=2.0)
    assert judged(SKIP, before=fast, time=74.0) == [] and judged(SKIP, before=BEFORE, time=74.0) != []


@pytest.mark.parametrize("before, after, right", (
    ((5.0,), (7.0,), True), ((5.0,), (5.0,), True), ((5.0,), (7.75,), True), ((5.0,), (7.76,), False), ((5.0,), (4.25,), True), ((5.0,), (4.24,), False), ((5.0, 9.0), (7.0, 39.0), False), ((5.0,), (), False),
))
def test_another_video_only_plays_on(before: tuple[float, ...], after: tuple[float, ...], right: bool) -> None:
    assert (judged(SKIP, before=replace(BEFORE, others=before), time=71.0, others=after) == []) is right


@pytest.mark.parametrize("step, before, time, right", (
    (Step("Clip", "go back 10 seconds", by=-10), 4.0, 0.0, True), (Step("Clip", "go back 10 seconds", by=-10), 4.0, 0.75, True), (Step("Clip", "go back 10 seconds", by=-10), 4.0, 0.76, False),
    (SKIP, 40.0, 69.25, True), (SKIP, 40.0, 69.24, False), (SKIP, 40.0, 70.75, True), (SKIP, 40.0, 70.76, False), (Step("Clip", "full screen"), 40.0, 40.75, True), (Step("Clip", "full screen"), 40.0, 40.76, False),
))
def test_a_paused_video_is_within_three_quarters_of_a_second(step: Step, before: float, time: float, right: bool) -> None:
    assert (judged(step, before=replace(BEFORE, playing=False, time=before), time=time) == []) is right


def test_an_ad_skipped_before_counts_once() -> None:
    skipped = replace(BEFORE, skipped=1)
    assert judged(Step("Player", "skip the ad", skipped=1), before=skipped, skipped=2, time=41.0) == []
    assert judged(SKIP, before=skipped, skipped=3, time=71.0) == ["the ad was skipped 2 time(s)"]


@pytest.mark.parametrize("covers, right", ((True, True), (False, False)))
def test_the_window_must_cover_the_screen(covers: bool, right: bool) -> None:
    assert (judged(WINDOW[0], covers=covers) == []) is right


def test_an_ending_that_is_no_done_is_a_fault() -> None:
    assert faults(SKIP, BEFORE, replace(BEFORE, time=71.0), 2.0, "failed: x", "", 0) == ["it ended with failed: x: "]


def test_every_step_says_a_command_that_openskydive_knows() -> None:
    for step in (*SEEKS, *KEYED, *LEFT, *NAMED, *EITHER, *WINDOW, *BESIDE):
        assert video_request(step.words, None) or match(step.words), step.words


def test_a_system_that_cannot_do_it_leaves_it_to_the_model() -> None:
    assert to_the_model(UNSURE) == Step("Stuck", "skip 3 seconds", model=True)
    dry = Step("Clip", "skip 30 seconds", mode="dry", paused=True, typing=True)
    assert to_the_model(dry) == replace(dry, model=True)
    windows, mac, linux, readable = (steps_for(*each) for each in (("win32", ()), ("darwin", ()), ("linux", ()), ("linux", ("--force-renderer-accessibility",))))
    assert windows == (*SEEKS, *LEFT, *NAMED, *EITHER, *BESIDE) and readable == (*SEEKS, *LEFT, *NAMED, *EITHER, *BESIDE, *WINDOW)
    assert linux == (*SEEKS, *LEFT, *map(to_the_model, NAMED), *BESIDE, *WINDOW)
    assert mac == (*map(to_the_model, SEEKS), *KEYED, *LEFT, *NAMED, *EITHER, *map(to_the_model, BESIDE))
