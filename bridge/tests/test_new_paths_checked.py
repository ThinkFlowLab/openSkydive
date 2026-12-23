"""The paths the base (main 48d0e48d with PR #339) added still go through the element check.

Early start (on by default): steps run while the person is still speaking. They are computer_use calls through the same
rails, so the element a step acts on by number is read before it runs, and a step planned on an element that has
changed since is not run.
"""

import pytest

from openskydive_bridge.early_speech import SpokenSoFar

from . import test_call_target_check as target
from .driver_fixtures import calculator
from .test_call_target_check import APP, Desk, in_a_session

pytest.importorskip("openjiuwen")


MODE = 27  # "按钮 模式": neither a digit nor a step that waits for the whole sentence
CLICK_MODE = f"{APP}.element({MODE}).click()"


class ModeDesk(Desk):
    """The Calculator, whose mode button is ``to`` once ``changed``."""

    def tree(self) -> str:
        tree = calculator()
        return tree.replace(f"{MODE} 按钮 模式", f"{MODE} {self.to}") if self.changed else tree


@pytest.fixture
def speaking(monkeypatch):
    """Every agent made has a sentence under way, as when a spoken task starts on its first words."""
    made = target.agent_with_rail

    def agent_with_rail(kind, desk, monkeypatch_):
        agent, rail = made(kind, desk, monkeypatch_)
        agent._speech = SpokenSoFar("Click eight and")
        return agent, rail

    monkeypatch.setattr(target, "agent_with_rail", agent_with_rail)


async def test_a_step_while_the_person_speaks_is_checked_against_its_element(monkeypatch, speaking):
    desk = ModeDesk("link Terms")
    notes, asked, _ = await in_a_session("jiuwen", desk, monkeypatch, [("Click Mode", CLICK_MODE)])
    assert notes[0] is not None and "link Terms" in notes[0], notes
    assert f"{APP}.element({MODE}).read()" in desk.reads, desk.reads
    assert asked == []


async def test_an_unchanged_element_while_the_person_speaks_is_let_through(monkeypatch, speaking):
    desk = ModeDesk("link Terms")
    notes, _, _ = await in_a_session("jiuwen", desk, monkeypatch, [("Click Mode", CLICK_MODE)], change="never")
    assert notes == [None], notes
    assert f"{APP}.element({MODE}).read()" in desk.reads, desk.reads
