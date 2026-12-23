"""The bridge runs nothing on a driver that lacks a patch it relies on (review 12-18), and says what to do."""

import sys

import pytest

from openskydive_bridge import driver_patches
from openskydive_bridge.openjiuwen_shapes import AgentFailed

pytestmark = pytest.mark.driver_patches


def _package(monkeypatch, tmp_path, files):
    package = tmp_path / "computer_use_mcp"
    package.mkdir()
    for name in files:
        (package / name).write_text(files[name] if isinstance(files, dict) else "")

    class Spec:
        submodule_search_locations = [str(package)]

    monkeypatch.setattr(driver_patches, "_find", lambda name: Spec() if name == "computer_use_mcp" else None)


def test_a_driver_with_the_patch_is_used(monkeypatch, tmp_path):
    _package(monkeypatch, tmp_path, {"__init__.py": "", "leftover.py": "import os\n\nREVISION = 7\n"})
    assert driver_patches.missing() == []
    driver_patches.require()


def test_a_driver_without_the_patch_is_refused_with_what_to_do(monkeypatch, tmp_path):
    _package(monkeypatch, tmp_path, ["__init__.py", "session.py"])
    assert driver_patches.missing() == ["0003-end-what-a-call-leaves-running.patch"]
    with pytest.raises(AgentFailed) as failed:
        driver_patches.require()
    assert "0003-end-what-a-call-leaves-running.patch" in str(failed.value)
    assert "scripts/setup-agent.sh" in str(failed.value)
    assert "setup-agent.ps1" in str(failed.value)


@pytest.mark.parametrize("text", ["", "REVISION = 5\n", "REVISION = 6\n", "# REVISION = 7\n"])
def test_repro_an_older_version_of_the_patch_is_refused(monkeypatch, tmp_path, text):
    """Review 12-18: the check looked for the patch's file only, so a driver with an older 0003 passed."""
    _package(monkeypatch, tmp_path, {"__init__.py": "", "leftover.py": text})
    assert driver_patches.missing() == ["0003-end-what-a-call-leaves-running.patch"]


def test_no_driver_found_counts_as_unpatched(monkeypatch):
    monkeypatch.setattr(driver_patches, "_find", lambda name: None)
    assert driver_patches.missing() == list(driver_patches.REQUIRED)


def test_the_marker_is_the_file_the_patch_adds():
    from pathlib import Path

    patch = Path(__file__).parents[2] / "scripts" / "computer-use-patches" / "0003-end-what-a-call-leaves-running.patch"
    text = patch.read_text()
    assert "+++ b/interface_adapter/mcp/leftover.py" in text
    assert driver_patches.REQUIRED == {patch.name: ("leftover.py", 7)}
    assert "+REVISION = 7\n" in text  # the patch in the repository is the revision the bridge asks for


def test_each_way_to_the_driver_checks_it(monkeypatch):
    """The default agent, the jiuwen agent and a driven task's desktop each refuse before they use the driver."""
    pytest.importorskip("computer_use_agent")
    pytest.importorskip("openjiuwen")
    from openskydive_bridge.jiuwen_agent import JiuwenAgent
    from openskydive_bridge.real_agent import RealAgent
    from openskydive_bridge.real_desktop import ComputerUseDesktop

    monkeypatch.setattr(driver_patches, "_find", lambda name: None)
    monkeypatch.setattr("openskydive_bridge.real_agent.from_env", lambda env: None)  # no model is reached
    monkeypatch.setattr("openskydive_bridge.jiuwen_agent.from_env", lambda env: None)
    for build in (RealAgent({})._build, JiuwenAgent({})._build, ComputerUseDesktop()._connected):
        with pytest.raises(AgentFailed, match="lacks openSkydive's patch"):
            build()


def _other_python(tmp_path, files, says=""):
    packages = tmp_path / "elsewhere"
    for name, text in files.items():
        (packages / name).parent.mkdir(parents=True, exist_ok=True)
        (packages / name).write_text(text)
    python = tmp_path / "driver-python"
    python.write_text(f"#!/bin/sh\necho ran >> {tmp_path}/asked\n{says}\nPYTHONPATH={packages} exec {sys.executable} \"$@\"\n")
    python.chmod(0o755)
    driver_patches._asked.cache_clear()
    return str(python)


PATCHED = {"computer_use_mcp/__init__.py": "raise RuntimeError('imported')", "computer_use_mcp/leftover.py": "REVISION = 7\n",
           "computer_use/__init__.py": "raise RuntimeError('imported')",
           "computer_use/session/element_baseline.py": "REVISION = 1\n"}


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for the other Python")
@pytest.mark.parametrize("change, gone, baseline", [
    ({}, [], True), ({"computer_use_mcp/leftover.py": "REVISION = 6\n"}, ["0003-end-what-a-call-leaves-running.patch"], True),
    ({"computer_use/session/element_baseline.py": ""}, [], False)])
def test_a_driver_in_another_python_is_the_one_that_is_checked(monkeypatch, tmp_path, change, gone, baseline):
    monkeypatch.setattr(driver_patches, "_find", lambda name: None)
    monkeypatch.setenv(driver_patches.DRIVER_PYTHON, _other_python(tmp_path, {**PATCHED, **change}))
    assert driver_patches.missing() == gone and driver_patches.offers_element_baseline() is baseline
    assert (tmp_path / "asked").read_text().count("ran") == 1


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for the other Python")
def test_a_driver_python_that_cannot_be_asked_runs_nothing(monkeypatch, tmp_path):
    for python in (str(tmp_path / "missing"), _other_python(tmp_path, PATCHED, says="exit 3")):
        monkeypatch.setenv(driver_patches.DRIVER_PYTHON, python)
        with pytest.raises(AgentFailed, match="OPENSKYDIVE_DRIVER_PYTHON"):
            driver_patches.require()


def test_the_driver_python_changes_the_program_only(monkeypatch, tmp_path):
    pytest.importorskip("computer_use_agent")
    from openskydive_bridge.jiuwen_agent import JiuwenAgent
    from openskydive_bridge.real_agent import RealAgent

    monkeypatch.delenv(driver_patches.DRIVER_PYTHON, raising=False)
    for agent in (RealAgent, JiuwenAgent):
        monkeypatch.setattr(agent, "_marks", lambda self: True)
        plain = agent({})._config().mcp_config()
        other = agent({driver_patches.DRIVER_PYTHON: "/opt/driver/python"})._config().mcp_config()
        assert plain.command == sys.executable and other.command == "/opt/driver/python"
        assert (other.args, other.env, other.cwd) == (plain.args, plain.env, plain.cwd)
