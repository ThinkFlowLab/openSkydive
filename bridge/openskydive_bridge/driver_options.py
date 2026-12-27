"""Driver input policy and the options of patches 0002, 0013 and 0027 (scripts/computer-use-patches).

Setup and the installers apply the patch, but a Windows development setup made before it does not re-run on its
own (SETUP_VERSION is read by start.sh, on macOS and Linux), and a setup that stops after installing the driver
(an editable install) leaves it unpatched. An unpatched driver refuses the options with a TypeError: nothing is
clicked, and the loop ends with an error nobody can read. So the bridge looks first, and without them clicks
the slow way, saying why once.

It reads the driver's source rather than importing it: ``Computer.click`` must take ``observe`` and
``App.read`` must take ``settle`` (computer_use/client/computer.py, the package the agent itself runs).
"""

import ast
import functools
import importlib.util
import logging
import os
import sys
from pathlib import Path
from typing import Mapping

from . import driver_patches
from .openjiuwen_shapes import AgentFailed

_LOG = logging.getLogger(__name__)

UNPATCHED = ("The computer-use driver installed here does not have openSkydive's patches "
             "(scripts/computer-use-patches), so watch_and_click clicks without its quick options, more slowly. "
             "Run the setup again (scripts\\setup-agent.ps1 on Windows).")
UNPATCHED_ELSEWHERE = ("The computer-use driver in the Python that OPENSKYDIVE_DRIVER_PYTHON names does not have all of "
                       "openSkydive's patches (scripts/computer-use-patches), so some clicks wait longer than they need to. "
                       "openSkydive's setup does not change that Python: install a driver with the patches there.")


PLAN_QUICK_CLICKS = "OPENSKYDIVE_PLAN_QUICK_CLICKS"
# What a plan's quick click says to the driver (plan_quick_clicks): no picture after it (Windows, patch 0027), or an
# answer as soon as the application has reported a change (Linux, patches 0013 and 0034).
UNSEEN = 'observe="none"'
REPORTED = 'settle="reported"'
UNPATCHED_ELEMENT = ("The computer-use driver installed here does not have openSkydive's patch %s "
                     "(scripts/computer-use-patches), so run_plan waits longer after some clicks than it needs to. "
                     "Run the setup again (scripts\\setup-agent.ps1 on Windows, scripts/setup-agent.sh elsewhere).")


def background_input(env: Mapping[str, str] | None = None, system: str | None = None) -> bool:
    """Windows App/Element input only. The app restarts the bridge when this setting changes."""
    settings = os.environ if env is None else env
    return (system or sys.platform) == "win32" and settings.get("OPENSKYDIVE_BACKGROUND_INPUT") == "1"


def plan_quick_clicks(env: Mapping[str, str] | None = None, system: str | None = None) -> str:
    """How the driver may cut short what it does after a plan's click whose picture nobody looks at; "" for not at all.

    On Windows ``UNSEEN``: the picture is left out, with the driver's half second before it (``PlanRun._unseen``). On
    Linux ``REPORTED``, only for a click that is quick (``PlanRun._quick``): with patch 0034 the driver leaves out
    reading the whole window once the application has reported a change (when none is reported it reads it, as a driver
    without 0034 does and as after a click by the mouse or on a web page). On when the driver takes the option; 0 turns
    it off. Not on macOS, where neither changes anything."""
    settings = os.environ if env is None else env
    option = {"win32": UNSEEN, "linux": REPORTED}.get(system or sys.platform, "")
    on = option and (settings.get(PLAN_QUICK_CLICKS) or "").strip() != "0" and element_click_supported(option)
    return option if on else ""


def unseen_click() -> str:
    """A click can omit the post-click observation when the bridge checks the element itself."""
    return UNSEEN if sys.platform == "darwin" and element_click_supported(UNSEEN) else plan_quick_clicks()


def _source() -> Path | None:
    spec = importlib.util.find_spec("computer_use")  # the top-level package: nothing is imported
    if spec is None or not spec.submodule_search_locations:
        return None
    path = Path(next(iter(spec.submodule_search_locations))) / "client" / "computer.py"
    return path if path.is_file() else None


def _takes(tree: ast.Module, cls: str, method: str, name: str) -> bool:
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == cls:
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == method:
                    args = item.args
                    return any(a.arg == name for a in (*args.posonlyargs, *args.args, *args.kwonlyargs))
    return False


def _all_taken(source: Path | str | None, *options: tuple[str, str, str]) -> bool:
    """Whether the driver source at ``source`` has every (class, method, option)."""
    if source is None:
        return False
    try:
        tree = ast.parse(source if isinstance(source, str) else source.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError, UnicodeDecodeError):
        return False
    return all(_takes(tree, *option) for option in options)


def takes_options(source: Path | str | None) -> bool:
    """Whether the driver source at ``source`` has both options of patch 0002."""
    return _all_taken(source, ("Computer", "click", "observe"), ("App", "read", "settle"))


def takes_element_click(source: Path | str | None, option: str) -> bool:
    """Whether the driver source at ``source`` takes ``Element.click`` with this option (``UNSEEN``, ``REPORTED``)."""
    return _all_taken(source, ("Element", "click", option.partition("=")[0]))


def _installed() -> Path | str | None:
    elsewhere = driver_patches.driver_source()
    return _source() if elsewhere is None else elsewhere


@functools.cache
def supported() -> bool:
    """Whether the installed driver takes ``click(observe=)`` and ``read(settle=)``; logged once when it does not."""
    try:
        found = takes_options(_installed())
    except (ImportError, ValueError, AgentFailed):
        found = False
    if not found:
        _LOG.warning(UNPATCHED if driver_patches.driver_python() is None else UNPATCHED_ELSEWHERE)
    return found


@functools.cache
def key_observation_supported() -> bool:
    try:
        return _all_taken(_installed(), ("App", "press_key", "observe"))
    except (ImportError, ValueError, AgentFailed):
        return False


def plan_fast_keys(env: Mapping[str, str] | None = None, system: str | None = None) -> bool:
    settings = os.environ if env is None else env
    return ((system or sys.platform) == "win32" and settings.get("OPENSKYDIVE_PLAN_FAST_KEYS") == "1"
            and key_observation_supported())


@functools.cache
def element_click_supported(option: str) -> bool:
    """Whether the installed driver takes this option (``UNSEEN``: patch 0027, ``REPORTED``: 0013); logged once when
    it does not (not asked on macOS)."""
    try:
        found = takes_element_click(_installed(), option)
    except (ImportError, ValueError, AgentFailed):
        found = False
    if not found:
        _LOG.warning(UNPATCHED_ELEMENT % ("0027" if option == UNSEEN else "0013")
                     if driver_patches.driver_python() is None else UNPATCHED_ELSEWHERE)
    return found
