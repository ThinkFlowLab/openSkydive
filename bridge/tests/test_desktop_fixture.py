"""The desktop fixture only runs on disposable hosted machines."""

from collections.abc import Mapping

import pytest

from openskydive_bridge.instant import appearance, lock_request, wants_screenshot
from tests.live_desktop import hosted, prompts


@pytest.mark.parametrize("env", [
    {},
    {"GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "self-hosted", "GITHUB_EVENT_NAME": "workflow_dispatch"},
    {"GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "github-hosted", "GITHUB_EVENT_NAME": "pull_request"},
    {"RUNNER_ENVIRONMENT": "github-hosted", "GITHUB_EVENT_NAME": "workflow_dispatch"},
])
def test_local_and_automatic_runs_cannot_change_the_desktop(env: Mapping[str, str]) -> None:
    assert not hosted(env)


def test_manual_hosted_test_can_run() -> None:
    assert hosted({"GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "github-hosted", "GITHUB_EVENT_NAME": "workflow_dispatch"})


@pytest.mark.parametrize("language,expected", [
    ("en", ("dark mode on", "dark mode off", "take a screenshot", "lock the screen")),
    ("zh", ("打开深色模式", "关闭深色模式", "截图", "锁屏")),
])
def test_one_language_per_disposable_session(language: str, expected: tuple[str, ...]) -> None:
    enable, disable, capture, lock = prompts(language)
    assert (enable, disable, capture, lock) == expected
    assert appearance(enable) is True and appearance(disable) is False
    assert wants_screenshot(capture) and lock_request(lock, None) is not None


def test_reject_unknown_trial_language() -> None:
    with pytest.raises(KeyError):
        prompts("fr")
