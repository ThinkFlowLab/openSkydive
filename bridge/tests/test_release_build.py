import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.release_path import QA

pytestmark = pytest.mark.skipif(sys.platform == "win32" or not shutil.which("jq"), reason="Ubuntu build verification")


@pytest.fixture
def build(tmp_path: Path) -> dict[str, object]:
    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init", "-q")
    git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "base", "--allow-empty")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    git("tag", "v1")
    return {"event": "push", "path": ".github/workflows/build.yml", "head_sha": git("rev-parse", "HEAD"),
            "head_branch": "v1", "head_repository": {"full_name": "ThinkFlowLab/openSkydive"}, "conclusion": "success"}


def verify(build: dict[str, object], tmp_path: Path, *options: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["bash", str(QA / "release/verify-build.sh"), *options], cwd=tmp_path,
                          text=True, capture_output=True, input=json.dumps(build), timeout=5)


def test_published_build_matches_the_tag_on_main(build: dict[str, object], tmp_path: Path) -> None:
    result = verify(build, tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == build["head_sha"]


@pytest.mark.parametrize("change", [
    {"event": "pull_request"}, {"event": "schedule"}, {"conclusion": "failure"}, {"head_sha": "a" * 40},
    {"path": ".github/workflows/untrusted.yml"}, {"head_branch": "main"}, {"head_branch": "v1~0"},
    {"head_repository": {"full_name": "fork/openSkydive"}}, {"head_branch": "v1\nNEXT=1"},
])
def test_refuse_unrelated_artifacts(build: dict[str, object], tmp_path: Path, change: dict[str, object]) -> None:
    assert verify(build | change, tmp_path).returncode != 0


def test_reject_a_tag_outside_main(build: dict[str, object], tmp_path: Path) -> None:
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.com",
                    "commit", "-qm", "other", "--allow-empty"], cwd=tmp_path, check=True)
    subprocess.run(["git", "tag", "v2"], cwd=tmp_path, check=True)
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()
    assert verify(build | {"head_branch": "v2", "head_sha": sha}, tmp_path).returncode != 0


@pytest.mark.parametrize(("conclusion", "expected"), [(None, True), ("failure", False), ("success", False)])
def test_requested_event_must_be_unfinished(build: dict[str, object], tmp_path: Path,
                                          conclusion: str | None, expected: bool) -> None:
    result = verify(build | {"conclusion": conclusion}, tmp_path, "--requested")
    assert (result.returncode == 0) == expected
    assert result.stdout.strip() == (build["head_sha"] if expected else "")


def test_installed_job_refuses_an_unfinished_build(build: dict[str, object], tmp_path: Path) -> None:
    assert verify(build | {"conclusion": None}, tmp_path).returncode != 0


@pytest.mark.parametrize("tag", ["v1.2.3+build.4", "v4.0.0-rc.2+mac.9", "v1@preview"])
@pytest.mark.parametrize("requested", [False, True])
def test_build_tag_formats(build: dict[str, object], tmp_path: Path, tag: str, requested: bool) -> None:
    subprocess.run(["git", "tag", tag], cwd=tmp_path, check=True)
    event = build | {"head_branch": tag, "conclusion": None if requested else "success"}
    options = ["--requested"] if requested else []
    result = verify(event, tmp_path, *options)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == build["head_sha"]


def test_reject_nested_tag_outside_build_pattern(build: dict[str, object], tmp_path: Path) -> None:
    subprocess.run(["git", "tag", "v2/other"], cwd=tmp_path, check=True)
    assert verify(build | {"head_branch": "v2/other"}, tmp_path).returncode != 0
