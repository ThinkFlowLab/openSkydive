"""What the driver says of a shortcut it did not send (patch 0118) beside the bridge's own note on a Windows input (chords.windows_input)."""
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from openskydive_bridge.error_kind import error_kind
from openskydive_bridge.real_agent import RealAgent

REFUSED = "ComputerUseError: this window cannot receive the shortcut as one unit. The shortcut was not sent.\nEffect: none"
NOT_SENT = "Presses that were not sent: ctrl+s to Word, window 3."
WENT_ON = " The code went on after this error: what it did before and after it stands."
ALONE = 'app = computer.app("Word")\napp.press_key("ctrl+s", window=3)'
CAUGHT = 'app = computer.app("Word")\ntry:\n    app.press_key("ctrl+s", window=3)\nexcept Exception:\n    pass'
TYPED = 'app = computer.app("Word")\napp.type_text("Hello", window=3)'
SENT = {"intent": "insert", "status": "dispatched", "target": "Window 3"}
ARRIVED = "Action [dispatched]: Window 3 / insert."


async def told(monkeypatch, code, said, progress, failed):
    """The result the model gets, the note in the run log and whether the call counts as done."""
    agent = RealAgent({})
    agent._mark = Mock()
    agent._authorize = SimpleNamespace(code_ran=Mock())

    async def driver(_name, _inputs):
        data = {"execution_progress": {"completion": "finished", **progress}, "content": said}
        return SimpleNamespace(success=not failed, data=data, error=said if failed else None)

    monkeypatch.setattr(sys, "platform", "win32")
    result = await agent._limited_call(driver, "computer_use", {"code": code})
    notes = [call.kwargs["dispatch"] for call in agent._mark.call_args_list if call.args == ("windows_input",)]
    return result, notes, agent._authorize.code_ran.call_args.args[1]


@pytest.mark.parametrize("code, ending, notes", ((ALONE, "", ["refused"]), (CAUGHT, WENT_ON, [])), ids=("alone", "caught"))
async def test_a_refused_shortcut_fails_the_call_and_is_told_once(monkeypatch, code, ending, notes):
    said = f"{REFUSED}\n{NOT_SENT}{ending}"
    progress = {"receipts": [], "isError": True, "failure": {"code": "input_unavailable", "effect": "none"}}
    result, noted, done = await told(monkeypatch, code, said, progress, True)
    content = result.data["content"]
    assert result.success is False and done is False and noted == notes
    assert content.startswith(said) and content.count("not sent:") == 1
    assert content.count("Windows key dispatch: refused.") == len(notes)
    assert error_kind(result) == "shortcut_not_sent"


async def test_text_that_reached_the_document_is_not_told_as_missing(monkeypatch):
    result, noted, done = await told(monkeypatch, TYPED, ARRIVED, {"receipts": [SENT]}, False)
    content = result.data["content"]
    assert result.success is True and done is True and noted == ["dispatched"]
    assert content.startswith(ARRIVED) and "refused" not in content and error_kind(result) is None
