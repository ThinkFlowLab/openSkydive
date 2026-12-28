"""The bridge runs nothing on a driver that lacks a patch it relies on (review 12-18), and says what to do."""

import asyncio
import contextlib
import logging
import sys
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from openskydive_bridge import doctor, driver_options, driver_patches
from openskydive_bridge.failure import reason_for
from openskydive_bridge.messages import Message
from openskydive_bridge.openjiuwen_shapes import AgentFailed
from openskydive_bridge.pointer import RULERS

pytestmark = pytest.mark.driver_patches
REAL_SUPPORTED = driver_options.supported
MODULE = SimpleNamespace(configure_log_config=lambda config: None)


def _package(monkeypatch, tmp_path, files):
    package = tmp_path / "computer_use_mcp"
    package.mkdir()
    (package / "session").mkdir()
    (package / "session/real_keys.py").write_text("REVISION = 4")
    for name in files:
        (package / name).write_text(files[name] if isinstance(files, dict) else "")

    class Spec:
        submodule_search_locations = [str(package)]

    monkeypatch.setattr(driver_patches, "_find", lambda name: Spec() if name in {"computer_use_mcp", "computer_use"} else None)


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
    text = patch.read_text(encoding="utf-8")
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


@pytest.fixture(autouse=True)
def nothing_asked_yet(monkeypatch):
    monkeypatch.setattr(driver_patches, "_answers", {})


def _until_let_go(tmp_path):
    return f"while [ ! -e '{tmp_path}/let-go' ]; do sleep 0.02; done"


def _let_go(tmp_path):
    (tmp_path / "let-go").touch()


def _other_python(tmp_path, files, says=""):
    packages = tmp_path / "elsewhere"
    for name, text in files.items():
        (packages / name).parent.mkdir(parents=True, exist_ok=True)
        (packages / name).write_text(text)
    python = tmp_path / "driver-python"
    python.write_text(f"#!/bin/sh\necho ran >> '{tmp_path}/asked'\n{says}\n"
                      f"PYTHONPATH='{packages}' exec '{sys.executable}' \"$@\"\n")
    python.chmod(0o755)
    driver_patches._answers.clear()
    return str(python)


PATCHED = {"computer_use_mcp/__init__.py": "raise RuntimeError('imported')",
           "computer_use_mcp/leftover.py": "REVISION = 7\n",
           "computer_use/__init__.py": "raise RuntimeError('imported')",
           "computer_use/session/element_baseline.py": "REVISION = 1\n"}


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for the other Python")
@pytest.mark.parametrize("change, here, gone, baseline", [
    ({}, True, [], True), ({}, False, [], False),
    ({"computer_use_mcp/leftover.py": "REVISION = 6\n"}, True, ["0003-end-what-a-call-leaves-running.patch"], True),
    ({"computer_use/session/element_baseline.py": ""}, True, [], False)])
def test_a_driver_in_another_python_is_the_one_that_is_checked(monkeypatch, tmp_path, change, here, gone, baseline):
    class Spec:
        submodule_search_locations = [str(tmp_path / "here")]

    (tmp_path / "here/session").mkdir(parents=True)
    (tmp_path / "here/session/element_baseline.py").write_text("REVISION = 1\n")
    monkeypatch.setattr(driver_patches, "_find", lambda name: Spec if here and name == "computer_use" else None)
    monkeypatch.setenv(driver_patches.DRIVER_PYTHON, _other_python(tmp_path, {**PATCHED, **change}))
    assert driver_patches.missing() == gone and driver_patches.offers_element_baseline() is baseline
    assert (tmp_path / "asked").read_text(encoding="utf-8").count("ran") == (2 if gone else 1)


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for the other Python")
def test_a_driver_put_right_in_the_other_python_is_used_without_a_restart(monkeypatch, tmp_path):
    marker = "computer_use_mcp/leftover.py"
    python = _other_python(tmp_path, {**PATCHED, marker: "REVISION = 6\n"})
    monkeypatch.setenv(driver_patches.DRIVER_PYTHON, python)
    for _ in range(2):
        with pytest.raises(AgentFailed, match="0003-end-what-a-call-leaves-running.patch") as failed:
            driver_patches.require()
        assert "OPENSKYDIVE_DRIVER_PYTHON" in str(failed.value) and "setup-agent" not in str(failed.value)
    (tmp_path / "elsewhere" / marker).write_text("REVISION = 7\n")
    driver_patches.require()
    driver_patches.require()
    assert (tmp_path / "asked").read_text(encoding="utf-8").count("ran") == 3


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for the other Python")
@pytest.mark.parametrize("ending, failure", [("", type(None)), ("; exit 3", AgentFailed)])
def test_the_other_python_is_asked_once_by_all_who_wait(monkeypatch, tmp_path, ending, failure):
    waiting = threading.Semaphore(0)

    class Answer(Future):
        def result(self, timeout=None):
            waiting.release()
            return super().result(timeout)

    monkeypatch.setattr(driver_patches, "Future", Answer)
    python = _other_python(tmp_path, PATCHED, says=_until_let_go(tmp_path) + ending)
    monkeypatch.setenv(driver_patches.DRIVER_PYTHON, python)
    with ThreadPoolExecutor(4) as pool:
        asked = [pool.submit(driver_patches.missing) for _ in range(4)]
        others = [waiting.acquire(timeout=15) for _ in range(3)]
        _let_go(tmp_path)
    assert all(others) and {type(one.exception()) for one in asked} == {failure}
    assert (tmp_path / "asked").read_text(encoding="utf-8").count("ran") == 1


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for the other Python")
def test_the_log_says_why_the_other_python_failed(monkeypatch, tmp_path, caplog):
    monkeypatch.setenv("OPENROUTER_API_KEY", "a-secret-key")
    monkeypatch.setattr(driver_patches, "_of_the_desktop", dict)
    says = "echo a-secret-key no such module >&2; exit 3"
    python = _other_python(tmp_path, PATCHED, says=says)
    monkeypatch.setenv(driver_patches.DRIVER_PYTHON, python)
    for ask in (driver_patches.require, lambda: driver_patches.helper_problem(python)):
        caplog.clear()
        with caplog.at_level(logging.WARNING), contextlib.suppress(AgentFailed):
            ask()
        assert "no such module" in caplog.text and "a-secret-key" not in caplog.text


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for the other Python")
def test_a_driver_python_that_cannot_be_asked_runs_nothing(monkeypatch, tmp_path):
    for python in (str(tmp_path / "missing"), _other_python(tmp_path, PATCHED, says="exit 3")):
        monkeypatch.setenv(driver_patches.DRIVER_PYTHON, python)
        with pytest.raises(AgentFailed, match="OPENSKYDIVE_DRIVER_PYTHON"):
            driver_patches.require()


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for the other Python")
@pytest.mark.parametrize("says, why", [
    ("missing", "FileNotFoundError"), ("folder", "PermissionError"), ("exit 3", "CalledProcessError"),
    ("echo hello; exit 0", "JSONDecodeError"), ("echo '[1, 2]'; exit 0", "TypeError"),
    ("echo '{}'; exit 0", "KeyError"), ("exec sleep 30", "TimeoutExpired")])
def test_the_user_is_told_which_setting_names_the_python_that_cannot_be_asked(monkeypatch, tmp_path, says, why):
    named = {"missing": str(tmp_path / "missing"), "folder": str(tmp_path)}.get(says)
    if says == "exec sleep 30":
        monkeypatch.setattr(driver_patches, "_ASK_SECONDS", 0.3)
    monkeypatch.setenv(driver_patches.DRIVER_PYTHON, named or _other_python(tmp_path, PATCHED, says=says))
    for ask in (driver_patches.require, driver_patches.driver_source, driver_patches.offers_element_baseline):
        with pytest.raises(AgentFailed) as failed:
            ask()
        assert reason_for(failed.value) == Message("failed.driverUnreadable", why=why)


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for the other Python")
def test_the_other_python_is_asked_in_the_drivers_own_environment(monkeypatch, tmp_path):
    from mcp.client.stdio import get_default_environment

    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-secret")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "bridges"))
    monkeypatch.setenv(driver_patches.DRIVER_PYTHON, _other_python(tmp_path, PATCHED, says=f"env > '{tmp_path}/env'"))
    driver_patches.require()
    given = {line.split("=")[0] for line in (tmp_path / "env").read_text(encoding="utf-8").splitlines()}
    assert given - {"PWD", "SHLVL", "_", "OLDPWD"} == set(get_default_environment())


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for the other Python")
@pytest.mark.parametrize("source, found", [
    ("class Computer:\n    def click(self, observe): ...\nclass App:\n    def read(self, settle): ...\n", True),
    ("", False)])
def test_the_other_pythons_driver_says_which_options_it_takes(monkeypatch, tmp_path, source, found):
    files = {**PATCHED, "computer_use/client/computer.py": source}
    monkeypatch.setenv(driver_patches.DRIVER_PYTHON, _other_python(tmp_path, files))
    monkeypatch.setattr(driver_options, "_source", lambda: pytest.fail("the bridge's own driver was asked"))
    REAL_SUPPORTED.cache_clear()
    assert REAL_SUPPORTED() is found
    REAL_SUPPORTED.cache_clear()


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for the other Python")
def test_the_setup_check_asks_the_other_python(monkeypatch, tmp_path):
    def load(name):
        return pytest.fail("the bridge's own helper was asked") if name == "computer_use.paths" else MODULE

    monkeypatch.setattr(doctor, "import_failures", lambda packages, load: {})
    monkeypatch.setattr(doctor, "_check_openai_base", lambda load, failures: None)
    monkeypatch.setattr(doctor, "JIUWEN_BUILD", ())
    pytest.importorskip("computer_use_agent")
    monkeypatch.setenv("DISPLAY", ":7")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-secret")
    reason = "def installed_backend_unavailable_reason(): return "
    desktop = ("import os\n" + reason + "None if os.environ.get('DISPLAY') == ':7' and "
               "'OPENROUTER_API_KEY' not in os.environ else 'backend_missing'")
    works = {**PATCHED, "computer_use/__init__.py": "", "computer_use/paths.py": reason + "None"}
    for change, said in (({}, None), ({"computer_use/paths.py": desktop}, None),
                         ({"computer_use_mcp/leftover.py": ""}, "lacks openSkydive's patch"),
                         ({"computer_use/paths.py": reason + "'backend_missing'"}, "not usable: backend_missing"),
                         ({"computer_use/paths.py": ""}, "OPENSKYDIVE_DRIVER_PYTHON")):
        monkeypatch.setenv(driver_patches.DRIVER_PYTHON, _other_python(tmp_path, {**works, **change}))
        assert (doctor.runtime_problem(load) or "None").find(str(said)) >= 0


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


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for the other Python")
@pytest.mark.parametrize("use", ["turn", "call"])
async def test_a_slow_driver_python_holds_up_nothing_else(monkeypatch, tmp_path, use):
    connection = pytest.importorskip("computer_use_agent.connection")
    from openskydive_bridge.real_desktop import ComputerUseDesktop

    class Connection:
        def __init__(self, config):
            started.append((config.command, config.env["COMPUTER_USE_EXPERIENCE_DISABLED"]))

        @asynccontextmanager
        async def activity_turn(self):
            yield None

        async def call(self, tool, arguments):
            return SimpleNamespace(model_dump=lambda **options: {})

    started, ticks, desktop = [], 0, ComputerUseDesktop()
    monkeypatch.setattr(connection, "McpConnection", Connection)
    python = _other_python(tmp_path, PATCHED, says=_until_let_go(tmp_path))
    monkeypatch.setenv(driver_patches.DRIVER_PYTHON, python)

    async def using():
        if use == "turn":
            async with desktop.turn():
                pass
        else:
            await desktop.call("Look", "1")

    waiting = asyncio.ensure_future(using())
    while not waiting.done():
        if (tmp_path / "asked").exists():
            ticks += 1
        if ticks == 3:
            _let_go(tmp_path)
        await asyncio.sleep(0.01)
    await waiting
    assert ticks >= 3 and started == [(python, "1")]


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for the other Python")
async def test_a_stop_while_the_other_python_is_asked_starts_no_driver_and_needs_no_reset(monkeypatch, tmp_path):
    connection = pytest.importorskip("computer_use_agent.connection")
    from openskydive_bridge.code_loop import Worker
    from openskydive_bridge.real_desktop import ComputerUseDesktop

    started, desktop = [], ComputerUseDesktop()
    monkeypatch.setattr(connection, "McpConnection", started.append)
    monkeypatch.setenv(driver_patches.DRIVER_PYTHON, _other_python(tmp_path, PATCHED, says=_until_let_go(tmp_path)))
    calling, worker = asyncio.ensure_future(desktop.call("Look", "1")), Worker(desktop.reset)
    while not calling.done() and not (tmp_path / "asked").exists():
        await asyncio.sleep(0.01)
    calling.cancel()
    await asyncio.gather(calling, return_exceptions=True)
    await worker.reset()
    assert driver_patches._asking
    _let_go(tmp_path)
    assert calling.cancelled() and not worker.unconfirmed and started == []
    await asyncio.to_thread(driver_patches.require)
    assert (tmp_path / "asked").read_text(encoding="utf-8").count("ran") == 1 and started == []


async def test_a_missing_library_is_said_before_another_python_is_asked(monkeypatch):
    from openskydive_bridge.real_desktop import NOT_INSTALLED, ComputerUseDesktop

    monkeypatch.setitem(sys.modules, "computer_use_agent", None)
    monkeypatch.setitem(sys.modules, "mcp", None)
    monkeypatch.setenv(driver_patches.DRIVER_PYTHON, "/missing/python")
    with pytest.raises(AgentFailed) as failed:
        await ComputerUseDesktop().call("Look", "1")
    assert str(failed.value) == NOT_INSTALLED


def test_the_driver_frames_its_pictures_with_the_rulers_that_the_bridge_takes_off():
    assert pytest.importorskip("computer_use.visual.rulers").MARGINS == RULERS


@pytest.mark.parametrize("real", [2, 3, 4])
def test_windows_requires_both_window_permissions_and_safe_delivery(monkeypatch, tmp_path, real):
    _package(monkeypatch, tmp_path, {"leftover.py": "REVISION = 7"})
    (tmp_path / "session").mkdir()
    (tmp_path / "session/real_keys.py").write_text(f"REVISION = {real}")
    find = driver_patches._find
    monkeypatch.setattr(driver_patches, "_find", lambda name: SimpleNamespace(submodule_search_locations=[tmp_path])
                        if name == "computer_use" else find(name))
    monkeypatch.setattr(sys, "platform", "win32")
    if real == 4:
        driver_patches.require()
    else:
        with pytest.raises(AgentFailed, match="0088"):
            driver_patches.require()


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for the other Python")
@pytest.mark.parametrize("revision", [3, 4])
def test_windows_requires_safe_delivery_in_the_other_python(monkeypatch, tmp_path, revision):
    _package(monkeypatch, tmp_path, {"leftover.py": "REVISION = 7"})
    files = {**PATCHED, "computer_use/session/real_keys.py": f"REVISION = {revision}",
             "computer_use/native/bring_forward.py": "REVISION = 1"}
    python = _other_python(tmp_path, files)
    monkeypatch.setenv(driver_patches.DRIVER_PYTHON, python)
    assert driver_patches.shortcut_driver_ready() is (revision == 4)
    assert driver_patches._asked(python)["computer_use/native/bring_forward.py"] == ["REVISION = 1"]


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for the other Python")
@pytest.mark.parametrize("local,remote", [(0, 1), (1, 0), (1, 1)])
def test_linux_class_checks_must_run_in_both_interpreters(monkeypatch, tmp_path, local: int, remote: int) -> None:
    here = tmp_path / "here"
    query = here / "native/query"
    query.mkdir(parents=True)
    (query / "directory.py").write_text(f"REVISION = {local}\n")
    monkeypatch.setattr(driver_patches, "_find", lambda name: SimpleNamespace(submodule_search_locations=[str(here)]))
    files = {**PATCHED, "computer_use/native/query/directory.py": f"REVISION = {remote}\n"}
    monkeypatch.setenv(driver_patches.DRIVER_PYTHON, _other_python(tmp_path, files))
    assert not driver_patches.checks_linux_classes()
    driver_patches._asked(driver_patches.driver_python())
    assert driver_patches.checks_linux_classes() is (local == remote == 1)


@pytest.mark.parametrize("platform, revision, offered", (("win32", 5, True), ("win32", 4, False), ("darwin", 5, False)))
def test_a_shortcut_for_any_windows_program_needs_patch_0091(monkeypatch, tmp_path, platform, revision, offered):
    (tmp_path / "session").mkdir()
    (tmp_path / "session/real_keys.py").write_text(f"REVISION = {revision}")
    monkeypatch.setattr(driver_patches, "_find", lambda name: SimpleNamespace(submodule_search_locations=[tmp_path]))
    monkeypatch.setattr(sys, "platform", platform)
    assert driver_patches.offers_app_shortcuts() is offered
