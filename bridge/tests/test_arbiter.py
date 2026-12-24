"""The arbiter: one state for pause, resume and stop, whichever source sends the signal."""

import asyncio

import pytest

from openskydive_bridge.arbiter import (
    Action,
    Arbiter,
    Signal,
    pause_button,
    resume_button,
    stop,
    user_input,
    voice_pause,
    voice_resume,
    voice_resume_after_hands,
    voice_soft_hold,
)


def started(confirming=lambda: False):
    said = []
    resumed = []
    arbiter = Arbiter(confirming=confirming)
    arbiter.begin(lambda kind, **fields: said.append((kind, fields)), on_resume=lambda: resumed.append(1))
    return arbiter, said, resumed


def test_a_new_run_is_free():
    arbiter, said, _ = started()
    assert arbiter.free and not arbiter.paused and said == []


def test_a_pause_holds_and_says_why_once():
    arbiter, said, _ = started()
    assert arbiter.signal(pause_button("Paused"))
    assert not arbiter.signal(pause_button("Paused"))
    assert not arbiter.signal(user_input("Paused: you used the mouse or keyboard"))
    assert said == [("paused", {"reason": "Paused", "resumable": True})]
    assert arbiter.paused and not arbiter.free


def test_pause_pressed_after_your_hands_paused_holds_until_resume_is_pressed():
    arbiter, said, _ = started()
    arbiter.signal(user_input("moved"))
    assert arbiter.signal(pause_button("Paused")) and arbiter.holder == "pause_button" and not arbiter.free
    assert not arbiter.signal(user_input("moved")) and not arbiter.signal(voice_pause())
    assert not arbiter.signal(voice_resume())
    assert [fields["reason"] for _, fields in said] == ["moved"]
    assert arbiter.signal(resume_button()) and arbiter.free


def test_nothing_happens_when_no_run_is_going():
    arbiter, said, _ = started()
    assert not arbiter.signal(pause_button("Paused"), running=False)
    assert not arbiter.signal(resume_button(), running=False)
    assert said == []


def test_your_input_during_a_question_does_not_pause():
    arbiter, said, _ = started(confirming=lambda: True)
    assert not arbiter.signal(user_input("moved"))
    assert said == [] and arbiter.free
    # The pause button still works while a question is open.
    assert arbiter.signal(pause_button("Paused"))


def test_resume_clears_a_hold_no_stronger_than_itself_and_says_resumed():
    arbiter, said, resumed = started()
    assert not arbiter.signal(resume_button())  # nothing to resume
    arbiter.signal(user_input("moved"))
    assert arbiter.signal(resume_button())
    assert said[-1] == ("resumed", {}) and resumed == [1] and arbiter.free
    stronger = Signal("future_source", Action.PAUSE, 90, "Held")
    arbiter.signal(stronger)
    assert not arbiter.signal(resume_button()) and arbiter.paused


def test_a_stop_is_final_for_the_run_and_a_new_run_starts_free():
    arbiter, said, _ = started()
    arbiter.signal(stop())
    assert not arbiter.free
    assert not arbiter.signal(pause_button("Paused")) and not arbiter.signal(resume_button())
    arbiter.begin(lambda kind, **fields: None)
    assert arbiter.free


def test_a_new_run_does_not_inherit_a_pause():
    arbiter, _, _ = started()
    arbiter.signal(pause_button("Paused"))
    arbiter.begin(lambda kind, **fields: None)
    assert arbiter.free


def test_each_hold_moves_the_epoch_on():
    arbiter, _, _ = started()
    first = arbiter.epoch
    arbiter.signal(pause_button("Paused"))
    arbiter.signal(resume_button())
    assert arbiter.epoch == first + 1
    arbiter.signal(stop())
    assert arbiter.epoch == first + 2


async def test_admit_waits_for_resume():
    arbiter, _, _ = started()
    await asyncio.wait_for(arbiter.admit(), 0.1)
    arbiter.signal(pause_button("Paused"))
    waiting = asyncio.create_task(arbiter.admit())
    await asyncio.sleep(0.01)
    assert not waiting.done()
    arbiter.signal(resume_button())
    await asyncio.wait_for(waiting, 0.1)


async def test_nothing_is_admitted_after_a_stop():
    arbiter, _, _ = started()
    arbiter.signal(stop())
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(arbiter.admit(), 0.05)


def test_a_new_instruction_goes_to_the_agent_and_holds_nothing():
    from openskydive_bridge.arbiter import new_instruction

    taken = []
    arbiter = Arbiter()
    arbiter.begin(lambda kind, **fields: None, steer=lambda text: taken.append(text) or True)
    assert arbiter.signal(new_instruction("Use 9")) and taken == ["Use 9"] and arbiter.free
    arbiter.signal(pause_button("Paused"))
    assert arbiter.signal(new_instruction("Use 8")) and arbiter.paused  # taken while paused; still paused
    arbiter.signal(stop())
    assert not arbiter.signal(new_instruction("Late")) and taken == ["Use 9", "Use 8"]


def test_an_agent_that_cannot_take_one_says_no():
    from openskydive_bridge.arbiter import new_instruction

    arbiter = Arbiter()
    arbiter.begin(lambda kind, **fields: None)
    assert not arbiter.signal(new_instruction("Use 9"))
    arbiter.begin(lambda kind, **fields: None, steer=lambda text: False)
    assert not arbiter.signal(new_instruction("Use 9"))


async def test_a_waiter_is_not_let_through_by_a_resume_undone_in_the_same_tick():
    """(review 1, item 11) Paused again before the waiter woke: it keeps waiting."""
    arbiter = Arbiter(confirming=lambda: False)
    arbiter.begin(lambda *a, **k: None)
    arbiter.signal(pause_button("Paused"))
    waiter = asyncio.ensure_future(arbiter.admit())
    await asyncio.sleep(0)
    arbiter.signal(resume_button())
    arbiter.signal(pause_button("Paused"))
    await asyncio.sleep(0.01)
    assert not waiter.done()
    arbiter.signal(resume_button())
    await asyncio.wait_for(waiter, 1)


# --- the hold kept while the user speaks is soft (user's decision, 2026-12-21) --------------------------------------
async def test_a_soft_hold_admits_nothing_but_wakes_no_held_and_counts_no_epoch():
    from openskydive_bridge.arbiter import Arbiter, voice_pause, voice_soft_hold
    arbiter = Arbiter()
    arbiter.begin(lambda *a, **k: None)
    held = asyncio.ensure_future(arbiter.held())
    assert arbiter.signal(voice_soft_hold()) and not arbiter.free and arbiter.epoch == 0
    await asyncio.sleep(0)
    assert not held.done()  # the call under way is not cut
    assert arbiter.let_go_of_speaking() and arbiter.free
    await asyncio.sleep(0)
    assert not held.done() and arbiter.epoch == 0
    assert arbiter.signal(voice_soft_hold()) and arbiter.signal(voice_pause())  # decided: a full pause
    await asyncio.sleep(0)
    assert held.done() and arbiter.epoch == 1 and not arbiter.let_go_of_speaking()


async def test_resume_from_a_soft_hold_lets_the_run_go_and_leaves_held_clear():
    from openskydive_bridge.arbiter import Arbiter, resume_button, voice_soft_hold
    arbiter = Arbiter()
    arbiter.begin(lambda *a, **k: None)
    assert arbiter.signal(voice_soft_hold()) and arbiter.signal(resume_button())
    assert arbiter.free and not arbiter._held.is_set()


# ---- who paused the run, and who let it go on ----------------------------------------------------

def recorded():
    arbiter, changes = Arbiter(), []
    arbiter.begin(lambda kind, **fields: None, on_change=lambda event, by: changes.append((event, by)))
    return arbiter, changes


@pytest.mark.parametrize("pause, resume, by", [
    (pause_button("Paused"), resume_button(), ("pause_button", "resume_button")),
    (user_input("moved"), resume_button(), ("user_input", "resume_button")),
    (user_input("moved"), voice_resume_after_hands(), ("user_input", "voice_after_hands")),
    (voice_pause(), voice_resume(), ("voice", "voice")),
])
def test_each_pause_and_resume_is_reported_with_its_source(pause, resume, by):
    arbiter, changes = recorded()
    arbiter.signal(pause)
    arbiter.signal(resume)
    assert changes == [("paused", by[0]), ("resumed", by[1])]


def test_a_mouse_move_that_takes_over_the_speaking_hold_is_reported():
    arbiter, changes = recorded()
    arbiter.signal(voice_soft_hold())
    arbiter.signal(user_input("moved"))
    assert changes == [("paused", "voice_soft"), ("paused", "user_input")]


def test_the_end_of_the_speaking_hold_is_reported():
    arbiter, changes = recorded()
    arbiter.signal(voice_soft_hold())
    arbiter.let_go_of_speaking()
    assert changes == [("paused", "voice_soft"), ("resumed", "voice_soft")]


def test_a_signal_that_changes_nothing_is_not_reported():
    arbiter, changes = recorded()
    arbiter.signal(resume_button())
    arbiter.signal(user_input("moved"))
    arbiter.signal(pause_button("Paused"))
    arbiter.signal(voice_resume())
    assert changes == [("paused", "user_input")]


def test_a_hold_of_your_hands_is_theirs_alone_until_you_ask_for_one_aloud():
    arbiter = Arbiter()
    arbiter.begin(lambda *_, **__: None)
    assert not arbiter.held_by_hands_alone
    arbiter.signal(user_input("Paused"))
    arbiter.signal(user_input("Paused"))
    assert arbiter.held_by_hands_alone
    arbiter.signal(voice_pause())
    assert arbiter.holder == "user_input" and not arbiter.held_by_hands_alone
    arbiter.signal(resume_button())
    arbiter.signal(user_input("Paused"))
    assert arbiter.held_by_hands_alone
