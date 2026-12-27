"""The desktop fixture only runs on disposable hosted machines."""

from collections.abc import Mapping

import pytest

from tests.live_desktop import hosted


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
