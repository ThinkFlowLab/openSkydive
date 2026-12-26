"""driver_options: the bridge reads the installed driver's source for patch 0002's options before it uses them."""

import logging
import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from openskydive_bridge import driver_options, driver_patches
from openskydive_bridge.openjiuwen_shapes import AgentFailed

REAL_SUPPORTED = driver_options.supported  # before conftest's stand-in
REAL_ELEMENT_CLICK = driver_options.element_click_supported

PATCHED = '''
class Computer:
    @synchronous
    def click(self, options=None, *, at=None, target=None, observe="default"):
        pass

class App:
    def read(self, *, view="tree", full=False, window=None, visual="never", settle="default"):
        pass
'''


def test_a_patched_driver_takes_both_options(tmp_path: Path):
    source = tmp_path / "computer.py"
    source.write_text(PATCHED)
    assert driver_options.takes_options(source)


def test_an_unpatched_driver_or_one_with_half_the_patch_takes_neither(tmp_path: Path):
    source = tmp_path / "computer.py"
    for text in (PATCHED.replace(', observe="default"', ""), PATCHED.replace(', settle="default"', ""),
                 # the options on another class or method do not count
                 PATCHED.replace("class App", "class Element").replace("def click", "def tap"), "not python (",
                 ""):
        source.write_text(text)
        assert not driver_options.takes_options(source), text
    assert not driver_options.takes_options(None)
    assert not driver_options.takes_options(tmp_path / "missing.py")


def test_without_the_driver_installed_it_says_once_to_run_setup_again(monkeypatch, caplog):
    monkeypatch.setattr(driver_options, "_source", lambda: None)
    monkeypatch.setattr(driver_options, "supported", REAL_SUPPORTED)
    driver_options.supported.cache_clear()
    try:
        with caplog.at_level(logging.WARNING):
            assert driver_options.supported() is False
            assert driver_options.supported() is False
    finally:
        driver_options.supported.cache_clear()
    assert [r.getMessage() for r in caplog.records].count(driver_options.UNPATCHED) == 1
    assert "Run the setup again" in driver_options.UNPATCHED


def test_an_unpatched_driver_in_another_python_is_not_sent_to_the_setup(monkeypatch, caplog):
    monkeypatch.setenv(driver_patches.DRIVER_PYTHON, "/opt/driver/python")
    monkeypatch.setattr(driver_patches, "driver_source", lambda: "")
    REAL_SUPPORTED.cache_clear()
    try:
        with caplog.at_level(logging.WARNING):
            assert REAL_SUPPORTED() is False
    finally:
        REAL_SUPPORTED.cache_clear()
    assert [r.getMessage() for r in caplog.records] == [driver_options.UNPATCHED_ELSEWHERE]
    assert "OPENSKYDIVE_DRIVER_PYTHON" in caplog.text and "Run the setup" not in caplog.text


def test_the_driver_python_that_is_asked_is_the_one_that_is_started(monkeypatch, tmp_path):
    @dataclass
    class Program:
        command: str = "the bridge's"

    @dataclass
    class Config:
        mcp: Program = field(default_factory=Program)

        def mcp_config(self):
            return self.mcp

    def run(python, *args, **options):
        asked.append(python)
        raise OSError

    asked, real, named = [], tmp_path / "real-python", tmp_path / "path" / "driver-python"
    named.parent.mkdir()
    real.touch()
    real.chmod(0o755)
    if sys.platform == "win32":
        named = named.with_suffix(".exe")
        named.touch()
    else:
        named.symlink_to(real)
    monkeypatch.setenv("PATH", str(named.parent) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv(driver_patches.DRIVER_PYTHON, "driver-python")
    monkeypatch.setattr(driver_patches, "_run", run)
    with pytest.raises(AgentFailed):
        driver_patches.require()
    started = driver_patches.with_driver_python(Config()).mcp.command
    assert asked == [started] and os.path.normcase(started) == os.path.normcase(named) and shutil.which(started) == started


def test_the_click_of_an_element_is_looked_for_on_its_own(tmp_path: Path):
    source = tmp_path / "computer.py"
    source.write_text(PATCHED)
    for option in (driver_options.UNSEEN, driver_options.REPORTED):
        assert not driver_options.takes_element_click(source, option)  # patch 0002 alone
    source.write_text(PATCHED + '''
class Element:
    def click(self, options=None, *, settle="default", observe="default"):
        pass
''')
    assert driver_options.takes_options(source)
    for option in (driver_options.UNSEEN, driver_options.REPORTED):
        assert driver_options.takes_element_click(source, option)


@pytest.mark.parametrize("option, patch", [(driver_options.UNSEEN, "0027"), (driver_options.REPORTED, "0013")])
def test_a_driver_without_the_patch_for_quick_clicks_is_named_once(monkeypatch, caplog, option, patch):
    monkeypatch.setattr(driver_options, "_source", lambda: None)
    REAL_ELEMENT_CLICK.cache_clear()
    try:
        with caplog.at_level(logging.WARNING):
            assert REAL_ELEMENT_CLICK(option) is False
            assert REAL_ELEMENT_CLICK(option) is False
    finally:
        REAL_ELEMENT_CLICK.cache_clear()
    assert [r.getMessage() for r in caplog.records].count(driver_options.UNPATCHED_ELEMENT % patch) == 1


@pytest.mark.parametrize("source, found", [
    ("class Element:\n    def click(self, *, observe=None): ...\n", True),
    ("class Element:\n    def click(self, *, settle=None): ...\n", False),  # patch 0013 without 0027
    (PATCHED, False), ("", False)])
def test_the_click_of_an_element_is_looked_for_in_the_driver_python_that_is_used(monkeypatch, caplog, source, found):
    monkeypatch.setenv(driver_patches.DRIVER_PYTHON, "/opt/driver/python")
    monkeypatch.setattr(driver_patches, "driver_source", lambda: source)
    monkeypatch.setattr(driver_options, "_source", lambda: pytest.fail("the bridge's own driver was read"))
    REAL_ELEMENT_CLICK.cache_clear()
    try:
        with caplog.at_level(logging.WARNING):
            assert REAL_ELEMENT_CLICK(driver_options.UNSEEN) is found
    finally:
        REAL_ELEMENT_CLICK.cache_clear()
    assert [r.getMessage() for r in caplog.records] == ([] if found else [driver_options.UNPATCHED_ELSEWHERE])
