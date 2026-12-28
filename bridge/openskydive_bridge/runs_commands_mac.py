"""Which of a Mac's apps run their input as commands (runs_commands.py).

An app counts when it has a process on a terminal device under it now (Terminal, iTerm, the terminal pane of an
editor); when it says in its Info.plist that it is a shell for executables, which macOS uses to choose what opens a
``.command`` file; or when it is Script Editor or Automator, which run AppleScript in their own process and show
neither sign.

Read from files every app can read, ``ps`` and ``lsappinfo``: no permission is needed and nothing is written.
"""

import os
import plistlib
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping
from xml.parsers.expat import ExpatError

from .foreground import OWN_BUNDLE_ID
from .runs_commands import Apps, Kind, names
from .runs_commands_fixed import EDITORS, MAC_EDITORS, MAC_NOT_TEXT, MAC_RUN_KEYS, MAC_RUNS_SCRIPTS, MAC_SWITCH_KEYS, NOT_TEXT, WINDOWS_HOSTS

FOLDERS = ("/Applications", "~/Applications", "/System/Applications", "/System/Library/CoreServices",
           "/System/Volumes/Preboot/Cryptexes/App/System/Applications")
DEPTH = 2  # folders inside those, as /Applications/Utilities
_TIMEOUT = 2.0
_SHOWN = re.compile(r'^\s*\d+\) "(.*)" ASN:', re.M)
_PATH = re.compile(r'bundle path="([^"]+)"|"LSBundlePath"\s*=\s*"([^"]+)"')

_XML_LINE = re.compile(r"\A\s*<\?xml[^>]*\?>")
_OLDER_FORM = re.compile(r'"?CFBundle(?:Display)?Name"?\s*=\s*"([^"]+)"')
# What plistlib raises for broken files: a wrong value or date, an encoding or a place that is not there, endless nesting.
_UNREADABLE = (ValueError, AttributeError, TypeError, LookupError, RecursionError, ExpatError)


@dataclass(frozen=True)
class Bundle:
    path: str
    id: str = ""
    names: frozenset[str] = field(default_factory=frozenset)
    shell: bool = False  # tells macOS that it runs executables
    developer: bool = False  # tells macOS that it is a developer tool
    unread: bool = False  # what it tells macOS cannot be read, so it may be a shell

    @property
    def runs_input(self) -> bool:
        return self.shell or self.unread or self.id.casefold() in MAC_RUNS_SCRIPTS


def bundle(path: str) -> Bundle:
    """An app's names, in every language it has one, and what it says it is."""
    contents = Path(path, "Contents")
    info, unread = _own(contents / "Info.plist")
    shown = [info.get(key) for key in ("CFBundleName", "CFBundleDisplayName", "CFBundleIdentifier")]
    shown += _translated(contents / "Resources")
    types = info.get("CFBundleDocumentTypes")
    shell = any(isinstance(kind, dict) and kind.get("CFBundleTypeRole") == "Shell"
                and _executables(kind) for kind in (types if isinstance(types, list) else []))
    return Bundle(path, next(iter(_strings(info.get("CFBundleIdentifier"))), ""),
                  names([path, Path(path).name], [n for n in shown if isinstance(n, str)]), shell,
                  info.get("LSApplicationCategoryType") == "public.app-category.developer-tools", unread)


def _own(file: Path) -> tuple[dict, bool]:
    """What an app's Info.plist says, and whether there is one that cannot be read."""
    try:
        table = _table(file.read_bytes())
    except (FileNotFoundError, NotADirectoryError):  # an app without one, or a running program that is no bundle
        return {}, False
    except OSError:
        return {}, True
    return table or {}, table is None


def _strings(value: object) -> list[str]:
    """The strings in a list from a property list, or the one that stands in its place. Anything else is left out."""
    return [one for one in (value if isinstance(value, list) else [value]) if isinstance(one, str)]


def _executables(kind: dict) -> bool:
    types, endings = _strings(kind.get("LSItemContentTypes")), _strings(kind.get("CFBundleTypeExtensions"))
    return "public.unix-executable" in types or "command" in endings or "tool" in endings


def _bytes(file: Path) -> bytes:
    try:
        return file.read_bytes()
    except OSError:
        return b""


def _text(raw: bytes) -> str:
    return raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8", errors="replace")


def _table(raw: bytes) -> dict | None:
    """A property list's table, or None when it cannot be read: these are other people's files."""
    try:
        table = plistlib.loads(raw)
    except _UNREADABLE:
        try:  # XML whose first line names another encoding than it has, as iTerm's UTF-16 file that says UTF-8
            table = plistlib.loads(_XML_LINE.sub("", _text(raw)).encode(), fmt=plistlib.FMT_XML)
        except _UNREADABLE:
            return None
    return table if isinstance(table, dict) else None


def _translated(resources: Path) -> list:
    languages = _table(_bytes(resources / "InfoPlist.loctable")) or {}
    tables = [one for one in languages.values() if isinstance(one, dict)]
    found = []
    try:
        folders = list(resources.glob("*.lproj/InfoPlist.strings"))
    except OSError:
        folders = []
    for strings in folders:
        raw = _bytes(strings)
        tables.append(_table(raw) or {})
        found += _OLDER_FORM.findall(_text(raw))
    return found + [one.get(key) for one in tables for key in ("CFBundleName", "CFBundleDisplayName")]


def with_terminal(table: str) -> set[str]:
    """The apps with a process on a terminal device under them, from ``ps -o pid=,ppid=,tty=,comm=``.

    A terminal app opens a device and starts a shell on it, so the shell's nearest ancestor on another device, or on
    none, is what runs the session. The app is the outermost ``.app`` that ancestor's program lies in, or an ancestor
    of its own does: an editor starts its terminal from a helper inside its bundle."""
    processes = {}
    for line in table.splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4 and parts[0].isdigit() and parts[1].isdigit():
            processes[int(parts[0])] = (int(parts[1]), None if parts[2].startswith("?") else parts[2], parts[3])
    apps = set()
    for pid, (parent, device, _) in processes.items():
        if device is None:
            continue
        seen = {pid}
        while parent in processes and parent not in seen:
            seen.add(parent)
            above, its_device, program = processes[parent]
            if its_device != device and (app := _outermost(program)):
                apps.add(app)
                break
            parent = above
    return apps


def _running(listed: str) -> dict[str, set[str]]:
    """The bundles ``lsappinfo list`` names, each with the names its running apps show."""
    found: dict[str, set[str]] = {}
    starts = [*_SHOWN.finditer(listed)]
    for match, end in zip(starts, [*(m.start() for m in starts[1:]), len(listed)]):
        if path := _PATH.search(listed, match.end(), end):
            found.setdefault(path[1] or path[2], set()).add(match[1])
    return found


def _all_names(one: Bundle | None, shown_as: Mapping[str, set[str]]) -> frozenset[str]:
    return names(one.names | shown_as.get(one.path, set())) if one is not None else frozenset()


def _called(ids: frozenset[str], bundles: Mapping[str, Bundle], shown_as: Mapping[str, set[str]]) -> frozenset[str]:
    """Every name of the apps with these ids."""
    return names(*(one.names | shown_as.get(path, set()) for path, one in bundles.items() if one.id.casefold() in ids))


def _outermost(program: str) -> str | None:
    match = re.match(r"(/.*?\.app)/", program)
    return match[1] if match else None


def _run(*command: str) -> str:
    done = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=_TIMEOUT, check=True)
    return done.stdout


class MacApps:
    def __init__(self, run: Callable[..., str] = _run, folders: tuple[str, ...] = FOLDERS) -> None:
        self._run = run
        self._folders = [os.path.expanduser(folder) for folder in folders]
        self._bundles: dict[str, tuple[float, Bundle]] = {}  # by path, with the time its Info.plist changed
        self._pool = ThreadPoolExecutor(3, thread_name_prefix="command-apps")

    def __call__(self) -> Apps:
        processes = self._pool.submit(self._run, "/bin/ps", "-axww", "-o", "pid=,ppid=,tty=,comm=")
        running = self._pool.submit(self._run, "/usr/bin/lsappinfo", "list")
        front = self._pool.submit(self._front)
        installed = [self._bundle(path) for path in self._installed()]
        sessions = with_terminal(processes.result())
        shown_as = _running(running.result())  # by path: the names the open apps show
        open_now = set(shown_as)
        if not open_now:
            raise OSError("lsappinfo named no running app")
        bundles = {one.path: one for one in [*installed, *(self._bundle(path) for path in open_now | sessions)]}
        commands = {path for path, one in bundles.items() if one.runs_input or path in sessions}
        hosts = {path for path, one in bundles.items() if one.developer} - commands
        in_front = front.result()
        shown = self._bundle(in_front) if in_front else None
        return Apps(
            commands=names(*(bundles[path].names | shown_as.get(path, set()) for path in commands)),
            others=names(*(one.names | shown_as.get(path, set())
                           for path, one in bundles.items() if path not in commands | hosts)),
            hosts=names(*(bundles[path].names | shown_as.get(path, set()) for path in hosts)),
            not_text=NOT_TEXT | WINDOWS_HOSTS | _called(MAC_NOT_TEXT, bundles, shown_as),
            editors=EDITORS | _called(MAC_EDITORS, bundles, shown_as),
            open=bool(commands & (open_now | sessions)),
            front=(Kind.COMMANDS if in_front in commands or shown is not None and shown.runs_input else
                   Kind.HOST if shown is not None and shown.developer else None),
            front_known=in_front is not None,
            front_name=Path(in_front).stem if in_front else "",
            front_names=_all_names(shown, shown_as),
            run_keys=MAC_RUN_KEYS,
            switch_keys=MAC_SWITCH_KEYS,
        )

    def _front(self) -> str | None:
        """The bundle of the app in front; None when that cannot be told, or it is openSkydive's own bar: keys then
        go to an app this does not name."""
        shown = self._run("/usr/bin/lsappinfo", "front").strip()
        if not shown:
            return None
        info = self._run("/usr/bin/lsappinfo", "info", "-only", "bundlepath", "-only", "bundleid", shown)
        match = _PATH.search(info)
        return (match[1] or match[2]) if match and OWN_BUNDLE_ID not in info else None

    def _installed(self) -> list[str]:
        found: list[str] = []

        def look(folder: str, depth: int) -> None:
            try:
                entries = list(os.scandir(folder))
            except OSError:
                return
            for entry in entries:
                if entry.name.endswith(".app"):
                    found.append(entry.path)
                elif depth and not entry.name.startswith(".") and _is_folder(entry):
                    look(entry.path, depth - 1)

        for folder in self._folders:
            look(folder, 0 if folder.endswith("CoreServices") else DEPTH)
        return found

    def _bundle(self, path: str) -> Bundle:
        try:
            changed = os.stat(os.path.join(path, "Contents", "Info.plist")).st_mtime
        except OSError:
            changed = 0.0
        known = self._bundles.get(path)
        # A permission given later leaves the time of change as it was, so an unread app is read each time.
        if known is None or known[0] != changed or known[1].unread:
            known = self._bundles[path] = (changed, bundle(path))
        return known[1]


def _is_folder(entry: os.DirEntry) -> bool:
    try:
        return entry.is_dir()
    except OSError:
        return False
