"""Whether the computer-use driver in use has openSkydive's patches (scripts/computer-use-patches) that the
bridge relies on, read from the installed driver's own files, not from the setup's version number.

Without patch 0003 a reset kills the driver's worker only, and what a call's code left running (a thread, another
program) goes on acting with nobody checking; the bridge would rely on it and be wrong, so it says so and runs
nothing instead (review 12-18). ``scripts/setup-agent.sh`` applies the patches.
"""

import importlib.util
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
from concurrent.futures import Future
from pathlib import Path
from typing import Mapping

from .messages import Message
from .openjiuwen_shapes import AgentFailed

_LOG = logging.getLogger(__name__)
# Each patch the bridge relies on: a file of the driver's MCP package that only it adds, and the lowest REVISION
# written in that file that the bridge can rely on (an older patch passed a check for the file alone, review 12-18).
# Revision 7 knows the Windows driver's own exit watcher. Earlier cleanup can reset a healthy driver.
REQUIRED = {"0003-end-what-a-call-leaves-running.patch": ("leftover.py", 7)}
_REVISION = re.compile(r"^REVISION = (\d+)$", re.MULTILINE)

_find = importlib.util.find_spec  # where the driver's package is, without importing it (tests stand in for it)

DRIVER_PYTHON = "OPENSKYDIVE_DRIVER_PYTHON"
SOURCE = "client/computer.py"
PREFIX = "prefix"
_WORKER = " -m computer_use_mcp"
_ASK_SECONDS = 20
_SAID_MOST = 1000
_ASK_FILES = """import importlib.util, json, pathlib, sys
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
found["prefix"] = [sys.prefix] if sys.prefix != sys.base_prefix else []
print(json.dumps(found))
"""
_ASK_HELPER = """import json
from computer_use.paths import installed_backend_unavailable_reason
print(json.dumps(installed_backend_unavailable_reason()))
"""


def driver_python(env: Mapping[str, str] | None = None) -> str | None:
    named = ((os.environ if env is None else env).get(DRIVER_PYTHON) or "").strip()
    return (shutil.which(named) or named) if named else None


def with_driver_python(config, env: Mapping[str, str] | None = None):
    python = driver_python(env)
    if python is None:
        return config
    import dataclasses

    return dataclasses.replace(config, mcp=dataclasses.replace(config.mcp_config(), command=python))


def _run(python: str, *args: str, more: Mapping[str, str] | None = None) -> str:
    from mcp.client.stdio import get_default_environment

    done = subprocess.run([python, "-c", *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=_ASK_SECONDS, check=True,
                          env={**get_default_environment(), **(more or {})})
    return done.stdout


def _unreadable(error: Exception) -> str:
    from .redact import Redactor

    said = getattr(error, "stderr", None) or ""
    said = said.decode(errors="replace") if isinstance(said, bytes) else said
    _LOG.warning("The driver's Python could not be asked: %s %s", type(error).__name__,
                 Redactor.from_env(os.environ).scrub(said).strip()[-_SAID_MOST:])
    return Message("failed.driverUnreadable", why=type(error).__name__)


def _of_the_desktop() -> dict[str, str]:
    from computer_use_agent import connection

    names = getattr(connection, "_DESKTOP_ENV", ())
    return {name: value for name, value in os.environ.items() if name.startswith("COMPUTER_USE_") or name in names}


def helper_problem(python: str) -> str | None:
    try:
        return json.loads(_run(python, _ASK_HELPER, more=_of_the_desktop()).splitlines()[-1])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as error:
        return _unreadable(error)


_answers: dict[str, Mapping[str, list[str]]] = {}
_asking: dict[str, Future] = {}
_lock = threading.Lock()


def _asked(python: str) -> Mapping[str, list[str]]:
    with _lock:
        if (known := _answers.get(python)) is not None:
            return known
        answer = _asking.get(python)
        if first := answer is None:
            answer = _asking[python] = Future()
    if first:
        try:
            found = _ask(python)
        except BaseException as error:
            _answered(python, answer).set_exception(error)
        else:
            _answered(python, answer, None if _lacks(found) else found).set_result(found)
    return answer.result()


def _answered(python: str, answer: Future, keep: Mapping[str, list[str]] | None = None) -> Future:
    with _lock:
        if keep is not None:
            _answers[python] = keep
        del _asking[python]
    return answer


def _ask(python: str) -> Mapping[str, list[str]]:
    wanted = [("computer_use_mcp", marker) for marker, _ in REQUIRED.values()]
    wanted += [("computer_use", ELEMENT_BASELINE[0]), ("computer_use", CLOSED_APPS[0]),
               ("computer_use", AGREED_PASTE[0]), ("computer_use", ASK_FIRST[0]), ("computer_use", READ_WITHIN[0]),
               ("computer_use", BRING_FORWARD[0]), ("computer_use", FRONT_KEYS[0]),
               ("computer_use", LINUX_CLASSES[0]), ("computer_use", SOURCE)]
    try:
        found = json.loads(_run(python, _ASK_FILES, json.dumps(wanted)))
        names = [PREFIX, *(f"{package}/{marker}" for package, marker in wanted)]
        return {name: [str(text) for text in found[name]] for name in names}
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as error:
        problem = _unreadable(error)
    raise AgentFailed(problem)


def runs_the_driver(command: str) -> bool:
    return any(_WORKER in command or any(command.startswith(f"{folder}{os.sep}") for folder in known[PREFIX])
               for known in list(_answers.values()))


def driver_source() -> str | None:
    python = driver_python()
    return next(iter(_asked(python)[f"computer_use/{SOURCE}"]), "") if python is not None else None


def _lacks(found: Mapping[str, list[str]]) -> list[str]:
    return [patch for patch, (marker, revision) in REQUIRED.items() if _highest(found[f"computer_use_mcp/{marker}"]) < revision]


def _highest(texts: list[str]) -> int:
    return max((int(found.group(1)) for text in texts if (found := _REVISION.search(text))), default=0)


def missing() -> list[str]:
    """The patches in ``REQUIRED`` the installed driver lacks, or has at an older revision; all of them when its MCP
    package is not found."""
    if (python := driver_python()) is not None:
        return _lacks(_asked(python))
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
LINUX_CLASSES = ("native/query/directory.py", 1)
# Patch 0011, the same way: ``computer.list_apps(closed=name)`` on Linux and Windows (open_first.py). It also
# gives the installed apps with a longer name, which open_or_why needs to tell "Calculator (Beta)" from "Calculator".
CLOSED_APPS = ("native/query/closed_apps.py", 3)
# Patch 0072: on Windows ``computer.app("place:downloads")`` opens a folder or a Settings page (open_first.PLACES).
PLACES = ("native/query/closed_apps.py", 6)

# Patch 0047: a Linux driver pastes several lines into a terminal only when the bridge says that the person saw exactly
# that text and agreed. Its file in the engine package, and the lowest revision the bridge's word fits.
AGREED_PASTE = ("session/agreed_paste.py", 1)

# Patch 0063: on Windows the bridge names the one chord that a call may press on the person's keyboard.
REAL_KEYS = ("session/real_keys.py", 1)
# Patch 0069, the next revision of that file: the bridge says in which calls the driver may press, on the person's
# keyboard, the keys that a Windows app in front takes no other way.
FRONT_KEYS = ("session/real_keys.py", 2)

# Patch 0071 checks the final shortcut before dispatch.
ASK_FIRST = ("session/ask_first.py", 1)
# Patch 0072: the bridge says how long the reads of its first look may go on collecting on Windows.
READ_WITHIN = ("session/read_within.py", 1)
# Patch 0075: on Windows the driver's own program brings a window forward for the bridge too, without a key.
BRING_FORWARD = ("native/bring_forward.py", 1)

UNREAD_PARENT = "COMPUTER_USE_UNREAD_PARENT"

# The driver's own switch for its library of saved app methods, which the bridge does not use. Always
# off, whatever the environment the bridge starts in says.
NO_SAVED_METHODS_ENV = {"COMPUTER_USE_EXPERIENCE_DISABLED": "1"}


def opened_apps_env(other_apps: bool) -> dict[str, str]:
    """Patch 0040's switch: on Windows an action's result names the other apps that newly show a window. Always given,
    so that an app shared alone (Private mode) keeps it off, whatever the environment the bridge starts in says."""
    return {"COMPUTER_USE_REPORT_OPENED_APPS": "1" if other_apps else "0"}


def offers_element_baseline() -> bool:
    """Whether the installed driver has patch 0009 (read from its files, not by importing it)."""
    return _offers(*ELEMENT_BASELINE)


def checks_linux_classes() -> bool:
    # Planning must not start a subprocess on the session event loop.
    python = driver_python()
    if python is not None and python not in _answers:
        return False
    return _available(python, *LINUX_CLASSES)


def offers_closed_apps() -> bool:
    """Whether the installed driver has patch 0011."""
    return _offers(*CLOSED_APPS)


def offers_agreed_paste() -> bool:
    """Whether the installed driver has patch 0047, which only a Linux driver acts on."""
    return sys.platform.startswith("linux") and _offers(*AGREED_PASTE)


def offers_places() -> bool:
    """Whether the installed driver opens folders and Settings pages by a fixed name (patch 0072)."""
    return sys.platform == "win32" and _offers(*PLACES)


def offers_real_keys() -> bool:
    """Whether the installed driver has patch 0063, which only a Windows driver acts on."""
    return sys.platform == "win32" and _offers(*REAL_KEYS)


def offers_front_keys() -> bool:
    """Whether the installed driver has patch 0069, which only a Windows driver acts on."""
    return sys.platform == "win32" and _offers(*FRONT_KEYS)


def offers_app_shortcuts() -> bool:
    """Whether the installed driver sends an approved shortcut to ordinary programs in front (patch 0094), on Windows only."""
    return sys.platform == "win32" and _offers(FRONT_KEYS[0], 5)


def offers_read_within() -> bool:
    """Whether the installed driver stops collecting in time (patch 0072), which only a Windows driver acts on."""
    return sys.platform == "win32" and _offers(*READ_WITHIN)


def offers_bring_forward() -> bool:
    """Whether the installed driver brings a window forward for the bridge (patch 0075), on Windows only."""
    return sys.platform == "win32" and _offers(*BRING_FORWARD)


def offers_ask_first() -> bool:
    """Whether the installed driver has patch 0071."""
    return _offers(*ASK_FIRST)


def _offers(marker: str, revision: int) -> bool:
    return _available(driver_python(), marker, revision)


def _available(python: str | None, marker: str, revision: int) -> bool:
    if python is not None and _highest(_asked(python)[f"computer_use/{marker}"]) < revision:
        return False
    try:
        spec = _find("computer_use")
    except (ImportError, ValueError):
        return False
    folders = [Path(folder) for folder in (spec.submodule_search_locations or ())] if spec is not None else []
    return any(_revision(folder / marker) >= revision for folder in folders)


def shortcut_driver_ready() -> bool:
    return _offers(FRONT_KEYS[0], 4)


def require() -> None:
    """Raise AgentFailed, saying which patch and what to do, when the installed driver lacks one."""
    gone = missing()
    if not gone and sys.platform == "win32" and not shortcut_driver_ready():
        gone.append("0088-refuse-unsafe-windows-shortcuts.patch")
    if gone:
        raise AgentFailed(Message("failed.unpatched" if driver_python() is None else "failed.unpatchedElsewhere", names=", ".join(gone)))
