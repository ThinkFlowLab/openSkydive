from unittest.mock import Mock

import pytest

from tests import live_path
from instant_browser import trial_steps
from instant_commands import BY_NAME
from openskydive_bridge.aimed_agent import AimedAgent, _READ_FROM, sampling
from openskydive_bridge.controls import Control


@pytest.mark.parametrize("hosted,manual,record", [("true", "true", True), ("", "true", False), ("true", "false", False)])
def test_sampling_is_manual(monkeypatch, hosted, manual, record):
    monkeypatch.setenv("GITHUB_ACTIONS", hosted)
    monkeypatch.setenv("OPENSKYDIVE_TEST_NAMED", manual)
    assert bool(sampling()) is record
    assert len(trial_steps(BY_NAME)) == (43 if manual == "true" else 21)


@pytest.mark.parametrize("matched", [True, False])
def test_named_recheck_records_identity_without_labels(matched: bool) -> None:
    agent = Mock()
    agent._control = Control(1, "tab", "One", True, None, False, False)
    marker = "Window 4; computer.app('App').read(window=4)."
    agent._window = (marker, "Header")
    agent._words = ["label"]
    read = _READ_FROM.search(marker) if matched else None
    now = agent._control if matched else None
    AimedAgent._record_check(agent, "Header\nTree", now, read, ["label"])
    agent._run_log.mark.assert_called_once_with("fixture_recheck", missing=not matched, app=matched, title=True,
                                             labels=True, control=matched, match=matched, same_number=matched)
