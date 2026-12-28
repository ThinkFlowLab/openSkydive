import pytest

from tests import live_path
from instant_browser import trial_steps
from instant_commands import BY_NAME
from openskydive_bridge.aimed_agent import sampling


@pytest.mark.parametrize("hosted,manual,record", [("true", "true", True), ("", "true", False), ("true", "false", False)])
def test_sampling_is_manual(monkeypatch, hosted, manual, record):
    monkeypatch.setenv("GITHUB_ACTIONS", hosted)
    monkeypatch.setenv("OPENSKYDIVE_TEST_NAMED", manual)
    assert bool(sampling()) is record
    assert len(trial_steps(BY_NAME)) == (43 if manual == "true" else 21)
