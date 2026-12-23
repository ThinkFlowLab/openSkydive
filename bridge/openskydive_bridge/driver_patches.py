"""Whether the computer-use driver in use has openSkydive's patches (scripts/computer-use-patches) that the
bridge relies on, read from the installed driver's own files, not from the setup's version number.

Without patch 0003 a reset kills the driver's worker only, and what a call's code left running (a thread, another
program) goes on acting with nobody checking; the bridge would rely on it and be wrong, so it says so and runs
nothing instead (review 12-18). ``scripts/setup-agent.sh`` applies the patches.
"""

import functools
import importlib.util
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Mapping

from .openjiuwen_shapes import AgentFailed

# Each patch the bridge relies on: a file of the driver's MCP package that only it adds, and the lowest REVISION
# written in that file that the bridge can rely on (an older patch passed a check for the file alone, review 12-18).
# Revision 7 knows the Windows driver's own exit watcher. Earlier cleanup can reset a healthy driver.
REQUIRED = {"0003-end-what-a-call-leaves-running.patch": ("leftover.py", 7)}
_REVISION = re.compile(r"^REVISION = (\d+)$", re.MULTILINE)

_find = importlib.util.find_spec  # where the driver's package is, without importing it (tests stand in for it)

UNPATCHED = ("The computer-use driver installed here lacks openSkydive's patch {names}, or has an older version of "
             "it. The driver needs compatible worker cleanup. Run scripts\\setup-agent.ps1 on Windows, "
             "or scripts/setup-agent.sh on macOS and Linux.")


DRIVER_PYTHON = "OPENSKYDIVE_DRIVER_PYTHON"
UNREADABLE = "The driver's Python in OPENSKYDIVE_DRIVER_PYTHON could not be asked for its driver: {why}"
SOURCE = "client/computer.py"
_ASK_SECONDS = 120
_ASK = """import importlib.util, json, pathlib, sys
found = {}
for name, marker in json.loads(sys.argv[1]):
    spec = importlib.util.find_spec(name)
    texts = []
    for folder in (spec.submodule_search_locations or ()) if spec else ():
        try:
            texts.append((pathlib.Path(folder) / marker).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            pass
    found[f"{name}/{marker}"] = texts
print(json.dumps(found))
"""
_ASK_HELPER = """import json
from computer_use.paths import installed_backend_unavailable_reason
print(json.dumps(installed_backend_unavailable_reason()))
"""


def driver_python(env: Mapping[str, str] | None = None) -> str | None:
    return ((os.environ if env is None else env).get(DRIVER_PYTHON) or "").strip() or None


def with_driver_python(config, env: Mapping[str, str] | None = None):
    python = driver_python(env)
    if python is None:
        return config
    import dataclasses

    return dataclasses.replace(config, mcp=dataclasses.replace(config.mcp_config(), command=python))


def _run(python: str, *args: str, more: Mapping[str, str] | None = None) -> str:
    from mcp.client.stdio import get_default_environment

    done = subprocess.run([python, "-c", *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          encoding="utf-8", timeout=_ASK_SECONDS, check=True,
                          env={**get_default_environment(), **(more or {})})
    return done.stdout


def _of_the_desktop() -> dict[str, str]:
    from computer_use_agent import connection

    names = getattr(connection, "_DESKTOP_ENV", ())
    return {name: value for name, value in os.environ.items() if name.startswith("COMPUTER_USE_") or name in names}


def helper_problem(python: str) -> str | None:
    try:
        return json.loads(_run(python, _ASK_HELPER, more=_of_the_desktop()).splitlines()[-1])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as error:
        return UNREADABLE.format(why=type(error).__name__)


@functools.lru_cache(maxsize=4)
def _asked(python: str) -> Mapping[str, list[str]]:
    wanted = [("computer_use_mcp", marker) for marker, _ in REQUIRED.values()]
    wanted += [("computer_use", ELEMENT_BASELINE[0]), ("computer_use", SOURCE)]
    try:
        found = json.loads(_run(python, _ASK, json.dumps(wanted)))
        names = [f"{package}/{marker}" for package, marker in wanted]
        return {name: [str(text) for text in found[name]] for name in names}
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as error:
        raise AgentFailed(UNREADABLE.format(why=type(error).__name__)) from error


def driver_source() -> str | None:
    python = driver_python()
    return next(iter(_asked(python)[f"computer_use/{SOURCE}"]), "") if python is not None else None


def _highest(texts: list[str]) -> int:
    return max((int(found.group(1)) for text in texts if (found := _REVISION.search(text))), default=0)


def missing() -> list[str]:
    """The patches in ``REQUIRED`` the installed driver lacks, or has at an older revision; all of them when its MCP
    package is not found."""
    if (python := driver_python()) is not None:
        return [patch for patch, (marker, revision) in REQUIRED.items()
                if _highest(_asked(python)[f"computer_use_mcp/{marker}"]) < revision]
    try:
        spec = _find("computer_use_mcp")
    except (ImportError, ValueError):
        spec = None
    folders = [Path(folder) for folder in (spec.submodule_search_locations or ())] if spec is not None else []
    return [patch for patch, (marker, revision) in REQUIRED.items()
            if not any(_revision(folder / marker) >= revision for folder in folders)]


def _revision(path: Path) -> int:
    """The REVISION written in the patch's file; 0 when the file or the line is not there."""
    try:
        found = _REVISION.search(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return 0
    return int(found.group(1)) if found else 0


# Patch 0009, which the bridge uses where the driver has it and does without where it does not: the driver keeps what
# the model last saw of each element number and refuses an action on one whose role or name changed since. Its file in
# the driver's engine package (``computer_use``), and the lowest revision the bridge's marks fit.
ELEMENT_BASELINE = ("session/element_baseline.py", 1)
ELEMENT_BASELINE_ENV = {"COMPUTER_USE_ELEMENT_BASELINE": "1"}


def offers_element_baseline() -> bool:
    """Whether the installed driver has patch 0009 (read from its files, not by importing it)."""
    python = driver_python()
    if python is not None and _highest(_asked(python)[f"computer_use/{ELEMENT_BASELINE[0]}"]) < ELEMENT_BASELINE[1]:
        return False
    try:
        spec = _find("computer_use")
    except (ImportError, ValueError):
        return False
    marker, revision = ELEMENT_BASELINE
    folders = [Path(folder) for folder in (spec.submodule_search_locations or ())] if spec is not None else []
    return any(_revision(folder / marker) >= revision for folder in folders)


def require() -> None:
    """Raise AgentFailed, saying which patch and what to do, when the installed driver lacks one."""
    gone = missing()
    if gone:
        raise AgentFailed(UNPATCHED.format(names=", ".join(gone)))
