"""Which of a Windows computer's apps run their input as commands (runs_commands.py).

An app counts when one of these is true now:

- it has a visible window of a console or a terminal (by the window's class), or is a console program with one: its
  file's header says which kind it is;
- it hosts a pseudo console (ConPTY), as the terminal pane of an editor does. ``CreatePseudoConsole`` starts a
  conhost.exe or OpenConsole.exe as a child of the program that calls it, with ``--headless ... --signal 0x..
  --server 0x..`` (microsoft/terminal, src/winconpty/winconpty.cpp). The hidden console of a helper (git.exe, node.exe)
  has a host started with a bare handle (``0x4``) for the helper itself, so it does not count. The app is the nearest
  program above the caller that shows a window: an editor starts its terminal from a process without one. A pseudo
  console used for something else than a pane looks the same, and counts;
- it is a dialog of Explorer's with a field for a line in it: Run is one, and a file's properties count too. One with
  buttons only (whether to delete or replace files) is asked about for typing alone, as a launcher is (``Field``);
- its program is one named in runs_commands_fixed.py, by its file's name or by the names in its file (a portable copy
  is often renamed): PowerShell ISE shows none of the signs above.

An app that a step has just opened shows its window before it starts its shell, by any time. So what counts there is
whether its program can open a pseudo console at all (``_no_console``).

A console program that shows only a window of its own (openSkydive's driver, a debug build of openSkydive, a helper with an
overlay) is no terminal the person has open: a console on the screen is a window of the console's class. So it is not
counted as an open one when a step's app cannot be told. Its name still counts, and so does its window in front.

Those named there count by name also while closed, and a Start menu shortcut by the program it starts.
Not told: a pane whose session is on another machine or in WSL (an editor's remote window has no console here), and a
terminal that is closed, or draws itself with no console on this computer, and is not named there. Nor is another
program that runs code typed into its own window (IDLE, RStudio, a database tool): Windows says of none what it does
with its input, so it counts as an ordinary app.

Everything is read through ctypes, with no permission, and nothing is written. A program whose file cannot be read
(some Store apps) counts by its windows and pseudo consoles alone.
"""

import ctypes
import logging
import mmap
import os
import re
import struct
import threading
import time
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
from typing import Callable, Iterable, Iterator

from .foreground import OWN_PROGRAM, PROCESS_QUERY_LIMITED_INFORMATION
from .runs_commands import Apps, Kind, by_title, names, plain
from .runs_commands_fixed import (
    WINDOWS_ALWAYS, WINDOWS_CONSOLE_HOSTS, WINDOWS_DIALOG, WINDOWS_EXPLORER, WINDOWS_HOSTS, WINDOWS_LAUNCHER_KEYS,
    WINDOWS_LAUNCHER_NAMES, WINDOWS_LAUNCHERS, WINDOWS_RUN_KEYS, WINDOWS_SWITCH_KEYS, WINDOWS_TERMINAL_WINDOWS)

log = logging.getLogger(__name__)

CONSOLE_PROGRAM = 3  # IMAGE_SUBSYSTEM_WINDOWS_CUI
START_MENUS = tuple(os.path.join(os.environ.get(root, ""), "Microsoft", "Windows", "Start Menu", "Programs")
                    for root in ("PROGRAMDATA", "APPDATA"))
ANSI = "mbcs" if os.name == "nt" else "utf-8"  # the computer's own code page, which older texts in a file are in
MAX_BESIDE = 20_000  # files beside a program that are looked through by name
RESCAN = 60.0  # seconds the list of shortcuts is kept; an app installed since is asked about


@dataclass(frozen=True)
class Process:
    pid: int
    parent: int
    program: str  # its file's name


@dataclass(frozen=True)
class Window:
    handle: int
    pid: int
    kind: str  # its class
    title: str = ""


WINDOWS_FOLDERS = ("CabinetWClass", "ExploreWClass")
FILE_NAME_FIELDS = (1001, 1148, 1152)  # the numbers of the field for the file's name in Windows' dialogs that save and open one
DRAWN_PARTS = "DesktopChildSiteBridge"  # in the class of a window whose parts are drawn, with no window of their own


class Field(Enum):
    """What one of Explorer's windows has open for typing."""

    LINE = "what is typed may start something"
    ANSWER = "a letter or Space answers a question, such as whether to delete or replace files"
    NAME = "a file's name, in the file list"


def stem(program: str) -> str:
    return plain(program.replace("\\", "/").rsplit("/", 1)[-1])


def _process(process: Process) -> str:
    """Its name in ``Apps.windows``. The program is in it, since Windows gives an ended process's number to another."""
    return f"process {process.pid} {process.program}"


def subsystem(path: str) -> int | None:
    """What kind of program a file is, from its header (2: windows, 3: console); None when it cannot be read."""
    try:
        with open(path, "rb") as file:
            start = file.read(64)
            if start[:2] != b"MZ":
                return None
            file.seek(struct.unpack_from("<I", start, 60)[0])
            header = file.read(94)  # the signature (4), the file header (20), the optional header up to the field (70)
        return struct.unpack_from("<H", header, 92)[0] if header[:4] == b"PE\0\0" else None
    except (OSError, ValueError, struct.error):
        return None


def shortcut(data: bytes) -> str:
    """The program a ``.lnk`` file starts ([MS-SHLLINK]); "" when it names none (a Store app, an installer's)."""
    flags, at = struct.unpack_from("<I", data, 20)[0], 76
    if flags & 1:  # the target as the shell's own list of ids
        at += 2 + struct.unpack_from("<H", data, at)[0]
    if flags & 2:
        size, header, has, _, base = struct.unpack_from("<5I", data, at)
        info = data[at:at + size]
        at += size
        if has & 1:
            if header >= 0x24:  # also in Unicode
                wide = info[struct.unpack_from("<I", info, 28)[0]:].decode("utf-16-le", errors="replace")
                return wide.split("\0", 1)[0]
            return info[base:].split(b"\0", 1)[0].decode(ANSI, errors="replace")
    relative = ""
    for bit in (4, 8, 16, 32, 64):  # name, relative path, folder, arguments, icon
        if flags & bit:
            length = struct.unpack_from("<H", data, at)[0] * (2 if flags & 128 else 1)
            text, at = data[at + 2:at + 2 + length], at + 2 + length
            if bit == 8:
                relative = text.decode("utf-16-le" if flags & 128 else ANSI, errors="replace")
    while at + 8 <= len(data):  # a target with %windir% in it is in a block of its own
        size, signature = struct.unpack_from("<2I", data, at)
        if size < 8:
            break
        if signature == 0xA0000001:
            wide = data[at + 268:at + 788].decode("utf-16-le", errors="replace")
            return os.path.expandvars(wide.split("\0", 1)[0])
        at += size
    return relative


class WindowsApps:
    def __init__(self, system: "System | None" = None, folders: Iterable[str] = START_MENUS,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._system = system if system is not None else System()
        self._folders = tuple(folders)
        self._clock = clock
        self._files: dict[tuple[Callable, str], tuple[float, object]] = {}
        self._shortcuts: list[tuple[str, str, bool | None]] = []  # the name shown, the program, ``_starts_commands``
        self._scanned: float | None = None
        self._behind: threading.Thread | None = None

    def __call__(self) -> Apps:
        """Every app with a window, and the Start menu's."""
        self._scan_start_menu()
        return self._steady(None, front=True)

    def of(self, wanted: frozenset[str], front: bool) -> Apps:
        """What a step needs, at once: the apps of these names, and the one in front if keys go there. Windows says
        which windows and processes there are in some 25 ms; what takes long is opening each program's file and the
        Start menu's (6 s for the first time, measured 12-26, and any time on a busy disk or a network that is gone).
        So only the files of what is wanted are opened here. The rest is read behind, and is in here once it is known."""
        self._read_behind()
        return self._steady(wanted, front)

    def holds_no_console(self, wanted: frozenset[str]) -> bool:
        """Whether the programs of the open apps of these names cannot open a command line: for an app just opened, whose
        shell may start long after its window."""
        system = self._system
        windows = system.windows()
        paths = {path for pid in {window.pid for window in windows} if wanted & names(
            [path := system.path(pid), stem(path)], [system.app_id(pid)],
            _titles(window for window in windows if window.pid == pid))}
        return bool(paths) and all(self._file(_no_console, path) for path in paths)

    def _read_behind(self) -> None:
        """Get to know the other programs with a window, and the Start menu, with no step waiting."""
        if self._behind is None or not self._behind.is_alive():
            self._behind = threading.Thread(target=self._learn, name="open-apps", daemon=True)
            self._behind.start()

    def _learn(self) -> None:
        try:
            for path in {self._system.path(window.pid) for window in self._system.windows()}:
                self._file(subsystem, path)
                self._file(self._system.about, path)
            self._scan_start_menu()
        except Exception:  # noqa: BLE001 - what stays unknown is read when a step needs it
            log.warning("Could not read all open apps ahead", exc_info=True)

    def _steady(self, wanted: frozenset[str] | None, front: bool) -> Apps:
        """Reads again when another window came to the front meanwhile: the keys would go there."""
        in_front = self._system.front()
        for _ in range(3):
            apps, before = self._read(in_front, wanted, front), in_front
            in_front = self._system.front()
            if not front or (in_front and in_front.handle) == (before and before.handle):
                return apps
        return replace(apps, front=None, front_known=False, front_name="")

    def _read(self, in_front: Window | None, wanted: frozenset[str] | None, front: bool) -> Apps:
        """``wanted``: None for all."""
        system = self._system
        # The processes last, so that the program of every window is among them.
        windows = system.windows()
        processes = {process.pid: process for process in system.processes()}
        if not processes or not windows:  # Explorer's desktop alone is one
            raise OSError("Windows listed no process or no window")
        paths = {pid: system.path(pid) for pid in processes}
        shown = {window.pid for window in windows}

        def is_wanted(pid: int) -> bool:
            if wanted is None:
                return pid in shown
            called = names([processes[pid].program, stem(processes[pid].program), paths[pid], _process(processes[pid])],
                           [system.app_id(pid)] if pid in shown else (),
                           _titles(window for window in windows if window.pid == pid))
            return bool(called & wanted) or front and in_front is not None and pid == in_front.pid

        # The programs whose files are read: those wanted, now; and those read before, as they were then.
        read_now = {pid for pid in processes if is_wanted(pid)}
        told = read_now | {pid for pid in shown & paths.keys()
                           if all((read, paths[pid]) in self._files for read in (subsystem, system.about))}

        def of_file(read: Callable, pid: int):
            if pid in read_now:
                return self._file(read, paths[pid])
            return self._files[read, paths[pid]][1] if pid in told else None

        def is_known(pid: int) -> bool:
            """Whether it is a program named in runs_commands_fixed.py."""
            return bool(names([stem(processes[pid].program)], of_file(system.about, pid) or ()) & WINDOWS_ALWAYS)

        kinds = {pid: of_file(subsystem, pid) for pid in told}
        explorers = {pid for pid, process in processes.items() if stem(process.program) in WINDOWS_EXPLORER}
        fields = {window: system.field(window) for window in windows if window.pid in explorers}
        lines = {window for window, field in fields.items() if field is Field.LINE}
        typed_into = {window.pid for window, field in fields.items() if field in (Field.LINE, Field.ANSWER)}
        dialogs = [window for window in windows if window.kind == WINDOWS_DIALOG and window.pid not in explorers]
        asking = {window.pid: file for window in dialogs if (file := system.asks_over_a_file(window)) is not None}
        choosing = {window.pid for window in dialogs if system.chooses_a_file(window)}
        launchers = typed_into | {
            pid for pid, process in processes.items() if stem(process.program) in WINDOWS_LAUNCHERS}
        hosted = launchers | explorers  # what is started from these is none of their own
        commands = {window.pid for window in windows if window.pid not in hosted
                    and (window.kind.casefold() in WINDOWS_TERMINAL_WINDOWS
                         or kinds.get(window.pid) == CONSOLE_PROGRAM
                         or window.pid in processes
                         and is_known(window.pid))}
        sessions = self._sessions(processes, kinds, shown, hosted)
        commands |= sessions

        def runs(window: Window) -> bool:
            return (window.pid in commands or window.kind.casefold() in WINDOWS_TERMINAL_WINDOWS
                    or window.kind == WINDOWS_DIALOG and window in lines)

        shortcuts: dict[str, set[str]] = {}  # by the program they start: names of that app too
        for name, program, _ in self._shortcuts:
            shortcuts.setdefault(program.casefold(), set()).add(name)

        def named(pid: int) -> frozenset[str]:
            """Every name of the app but its windows' titles."""
            if pid not in processes:
                return frozenset()
            return names([processes[pid].program, stem(processes[pid].program), paths[pid], _process(processes[pid])], of_file(system.about, pid) or (),
                         shortcuts.get(paths[pid].casefold(), ()), [system.app_id(pid)] if pid in shown else ())

        def shown_as(pid: int) -> frozenset[str]:
            return named(pid) | names(_titles(window for window in windows if window.pid == pid))

        run_now = [window for window in windows if runs(window)]
        own_windows = {window.pid for window in run_now if kinds.get(window.pid) == CONSOLE_PROGRAM} - sessions - {
            window.pid for window in run_now if window.kind.casefold() in WINDOWS_TERMINAL_WINDOWS
            or window.kind == WINDOWS_DIALOG
            or window.pid in processes and is_known(window.pid)}
        others = [window for window in windows if not runs(window)]
        command_paths = {paths[pid].casefold() for pid in commands if paths.get(pid)}
        menu: dict[bool | None, set[str]] = {True: set(), False: set(), None: set()}  # the last are asked about
        for name, program, starts in self._shortcuts:
            menu[True if program.casefold() in command_paths else starts].add(name)
        # Left out of every set: a program not read, and a console one without a window, which opened by its name would
        # be a console.
        quiet = {pid for pid in told if pid not in commands | launchers
                 and (pid in shown or kinds[pid] not in (None, CONSOLE_PROGRAM))}
        running = names(WINDOWS_ALWAYS, menu[True], _titles(run_now), *map(named, commands))
        # A developer tool's window titles name it too: they are what the driver may show it by.
        # Explorer is one too: a key or a click may open its address bar.
        developer = {pid for pid in quiet if pid in explorers or named(pid) & WINDOWS_HOSTS}
        # Beside an app with a command line whose file is not read, a developer tool's own name may be that app's.
        hosts = names(WINDOWS_HOSTS if commands <= told else (), () if typed_into else WINDOWS_EXPLORER, *map(named, developer),
                      _titles(w for w in others if w.pid in developer)) - running
        return Apps(
            commands=running,
            launchers=names(WINDOWS_LAUNCHER_NAMES, WINDOWS_EXPLORER if typed_into else (),
                            _titles(w for w in others if w.pid in launchers),
                            *map(named, launchers)),
            hosts=hosts,
            answering={name: file for pid, file in asking.items() for name in shown_as(pid)},
            choosing=frozenset().union(*map(shown_as, choosing)),
            naming=_titles(window for window, field in fields.items() if field is Field.NAME),
            all_naming=Field.NAME in fields.values() and all(
                field is Field.NAME for window, field in fields.items() if window.kind in WINDOWS_FOLDERS),
            files=names(WINDOWS_EXPLORER, *map(named, explorers),
                        _titles(w for w in windows if w.pid in explorers and w.kind != WINDOWS_DIALOG)),
            others=names(menu[False], _titles(w for w in others if w.pid in quiet),
                         *map(named, quiet)) - hosts - running,
            whole=self._scanned is not None and shown & paths.keys() <= told,
            windows=by_title((window.title, _process(processes[window.pid])) for window in windows if window.pid in processes),
            open=bool(sessions or [window for window in run_now if window.pid not in own_windows]),
            run_keys=WINDOWS_RUN_KEYS | {WINDOWS_LAUNCHER_KEYS[name] for name in WINDOWS_LAUNCHER_KEYS.keys()
                                 & {stem(processes[pid].program) for pid in launchers}},
            switch_keys=WINDOWS_SWITCH_KEYS,
            **self._front(in_front, processes, launchers, developer, runs),
        )

    @staticmethod
    def _front(window: Window | None, processes: dict[int, Process], launchers: set[int],
               developer: set[int], runs: Callable[[Window], bool]) -> dict:
        """Not known when no window has the focus, or openSkydive's own bar has: keys then go to another app."""
        if window is None or not window.kind or window.pid not in processes:
            return {"front_known": False}
        program = processes[window.pid].program
        if stem(program) == OWN_PROGRAM:
            return {"front_known": False}
        kind = (Kind.COMMANDS if runs(window) else Kind.LAUNCHER if window.pid in launchers
                else Kind.HOST if window.pid in developer else None)
        return {"front": kind, "front_name": window.title if window.kind == WINDOWS_DIALOG and window.title
                else re.sub(r"\.exe$", "", program, flags=re.I)}

    def _sessions(self, processes: dict[int, Process], kinds: dict[int, int | None], shown: set[int],
                  launchers: set[int]) -> set[int]:
        """The processes of the apps that host a pseudo console."""
        found: set[int] = set()
        for process in processes.values():
            name = stem(process.program)
            if name in WINDOWS_CONSOLE_HOSTS:
                line = self._system.command_line(process.pid)
                # Unread: only a program that is not a console one starts a host for others.
                pane = ("--headless" in line or "--signal" in line) if line is not None \
                    else self._file(subsystem, self._system.path(process.parent)) != CONSOLE_PROGRAM
            else:
                pane = name == "winpty-agent"  # does the same for older editors, over a hidden console
            if not pane:
                continue
            above = list(_above(process, processes, launchers))
            # With no window shown (an app closed to the tray), any of them may be the app.
            found |= {next(pid for pid in above if pid in shown)} if shown.intersection(above) else set(above)
        return found

    def _starts_commands(self, program: str) -> bool | None:
        """None when that cannot be told."""
        folded = program.casefold()
        if stem(program) in WINDOWS_ALWAYS or folded.endswith((".bat", ".cmd")):
            return True
        if not program or program.startswith("\\\\"):  # on another computer: looking at it may take seconds
            return None
        kind = self._file(subsystem, program)
        if kind is None and folded.endswith(".exe"):
            return None
        return kind == CONSOLE_PROGRAM or kind is not None and bool(
            names(self._file(self._system.about, program) or ()) & WINDOWS_ALWAYS)

    def _scan_start_menu(self) -> None:
        if self._scanned is None or self._clock() - self._scanned > RESCAN:
            links = [os.path.join(folder, file) for root in self._folders if os.path.isabs(root)
                     for folder, _, files in os.walk(root) for file in files if file.casefold().endswith(".lnk")]
            read = ((Path(link).stem, self._file(_target, link)) for link in links)
            # One that cannot be read is left out, so its name is asked about.
            self._shortcuts = [(name, program, self._starts_commands(program))
                               for name, program in read if isinstance(program, str)]
            self._scanned = self._clock()

    def _file(self, read: Callable, path: str):
        """What ``read`` says of a file, read again only when the file changed."""
        if not path:
            return None
        try:
            changed = os.stat(path).st_mtime
        except OSError:
            changed = 0.0
        known = self._files.get((read, path))
        if known is None or known[0] != changed:
            known = self._files[read, path] = (changed, read(path))
        return known[1]


def _target(link: str) -> str | None:
    try:
        return shortcut(Path(link).read_bytes())
    except (OSError, ValueError, struct.error):
        return None


def _no_console(path: str) -> bool:
    """Whether neither a program's file nor one beside it has what opens a pseudo console: Windows' own call for it, or
    winpty. A program finds that call by its name, which is therefore in its file, or in that of a library with it."""
    try:
        with open(path, "rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
            if any(data.find(name.encode(form)) >= 0 for name in ("CreatePseudoConsole", "winpty") for form in ("ascii", "utf-16-le")):
                return False
        folder = os.path.dirname(path)
        if os.path.normcase(path).startswith(os.path.normcase(os.path.join(os.environ.get("SYSTEMROOT", ""), "")) or "?"):
            return True  # Windows' own folder has the libraries of everything
        seen = 0
        for _, folders, files in os.walk(folder):
            seen += len(folders) + len(files)
            if seen > MAX_BESIDE or any(re.search(r"conpty|winpty|node-pty|openconsole", name, re.I) for name in folders + files):
                return False
        return True
    except (OSError, ValueError):
        return False


def _above(process: Process, processes: dict[int, Process], launchers: set[int]) -> Iterator[int]:
    """The processes above one, nearest first, up to Explorer: it starts most apps, and hosts none of them."""
    seen, pid = {process.pid}, process.parent
    while pid in processes and pid not in seen and pid not in launchers:
        yield pid
        seen.add(pid)
        pid = processes[pid].parent


def _titles(windows: Iterable[Window]) -> set[str]:
    """Titles, and the app's name most end with (``Untitled - Notepad``): Store apps show it only there."""
    return {name for window in windows for name in (window.title, re.split(r"\s[-–—|]\s", window.title)[-1])}


class System:
    """The calls to Windows. Those about one process or window say "" or None when it is gone or closed to us; those
    that list them raise."""

    def __init__(self) -> None:
        from ctypes import wintypes as w

        loader = getattr(ctypes, "WinDLL", None)
        if loader is None:
            raise OSError("This is not Windows")
        self._user, self._kernel, self._nt, self._version = (
            loader(name, use_last_error=True) for name in ("user32", "kernel32", "ntdll", "version"))

        class Entry(ctypes.Structure):  # PROCESSENTRY32W
            _fields_ = [("size", w.DWORD), ("usage", w.DWORD), ("pid", w.DWORD), ("heap", ctypes.c_size_t),
                        ("module", w.DWORD), ("threads", w.DWORD), ("parent", w.DWORD), ("priority", w.LONG),
                        ("flags", w.DWORD), ("program", w.WCHAR * 260)]

        class Focus(ctypes.Structure):  # GUITHREADINFO
            _fields_ = [("size", w.DWORD), ("flags", w.DWORD), *((name, w.HWND) for name in (
                "active", "focus", "capture", "menu", "moved", "caret")), ("place", w.RECT)]

        self._Entry, self._Focus = Entry, Focus
        self._Each = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        size, buffer = ctypes.POINTER(w.DWORD), ctypes.c_void_p
        for library, call, result, *arguments in (
            (self._user, "EnumWindows", w.BOOL, self._Each, w.LPARAM),
            (self._user, "EnumChildWindows", w.BOOL, w.HWND, self._Each, w.LPARAM),
            (self._user, "GetParent", w.HWND, w.HWND),
            (self._user, "GetWindow", w.HWND, w.HWND, w.UINT),
            (self._user, "GetDlgCtrlID", ctypes.c_int, w.HWND),
            (self._user, "SendMessageTimeoutW", ctypes.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPWSTR, w.UINT, w.UINT, buffer),
            (self._user, "GetGUIThreadInfo", w.BOOL, w.DWORD, ctypes.POINTER(Focus)),
            (self._user, "GetForegroundWindow", w.HWND),
            (self._user, "IsWindowVisible", w.BOOL, w.HWND),
            (self._user, "GetClassNameW", ctypes.c_int, w.HWND, w.LPWSTR, ctypes.c_int),
            (self._user, "GetWindowTextW", ctypes.c_int, w.HWND, w.LPWSTR, ctypes.c_int),
            (self._user, "GetWindowThreadProcessId", w.DWORD, w.HWND, size),
            (self._kernel, "CreateToolhelp32Snapshot", w.HANDLE, w.DWORD, w.DWORD),
            (self._kernel, "Process32FirstW", w.BOOL, w.HANDLE, ctypes.POINTER(Entry)),
            (self._kernel, "Process32NextW", w.BOOL, w.HANDLE, ctypes.POINTER(Entry)),
            (self._kernel, "ProcessIdToSessionId", w.BOOL, w.DWORD, size),
            (self._kernel, "OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD),
            (self._kernel, "CloseHandle", w.BOOL, w.HANDLE),
            (self._kernel, "QueryFullProcessImageNameW", w.BOOL, w.HANDLE, w.DWORD, w.LPWSTR, size),
            (self._kernel, "GetApplicationUserModelId", w.LONG, w.HANDLE, size, w.LPWSTR),
            (self._nt, "NtQueryInformationProcess", w.LONG, w.HANDLE, ctypes.c_int, buffer, w.ULONG, size),
            (self._version, "GetFileVersionInfoSizeW", w.DWORD, w.LPCWSTR, size),
            (self._version, "GetFileVersionInfoW", w.BOOL, w.LPCWSTR, w.DWORD, w.DWORD, buffer),
            (self._version, "VerQueryValueW", w.BOOL, buffer, w.LPCWSTR, ctypes.POINTER(buffer),
             ctypes.POINTER(w.UINT)),
        ):
            function = getattr(library, call)
            function.restype, function.argtypes = result, arguments

    def processes(self) -> list[Process]:
        """Those of this sign-in; services have no window here."""
        k = self._kernel
        listed = k.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
        if listed in (None, ctypes.c_void_p(-1).value):
            raise ctypes.WinError(ctypes.get_last_error())
        found, ours = [], self._session(os.getpid())
        try:
            entry = self._Entry(size=ctypes.sizeof(self._Entry))
            more = k.Process32FirstW(listed, ctypes.byref(entry))
            while more:
                if self._session(entry.pid) in (ours, None):
                    found.append(Process(entry.pid, entry.parent, entry.program))
                more = k.Process32NextW(listed, ctypes.byref(entry))
            if ctypes.get_last_error() != 18:  # ERROR_NO_MORE_FILES: the list's end; else it is cut short
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            k.CloseHandle(listed)
        return found

    def _session(self, pid: int) -> int | None:
        session = ctypes.c_ulong(0)
        return session.value if self._kernel.ProcessIdToSessionId(pid, ctypes.byref(session)) else None

    def windows(self) -> list[Window]:
        """The visible top-level windows, minimized ones too."""
        handles: list[int] = []

        def each(handle, _):
            handles.append(handle)
            return True

        if not self._user.EnumWindows(self._Each(each), 0):
            raise ctypes.WinError(ctypes.get_last_error())
        return [self._window(handle) for handle in handles if self._user.IsWindowVisible(handle)]

    def front(self) -> Window | None:
        handle = self._user.GetForegroundWindow()
        return self._window(handle) if handle else None

    def field(self, window: Window) -> Field | None:
        """What one of Explorer's windows has open for typing. While a menu is open a letter chooses in it. Else only
        two fields start what they are given: the Run dialog's and that of a folder's address bar, which is hidden until
        a click or a key opens it. A name being changed has a field in the file list; the search box has none of this
        kind. (Seen on Windows 10, 12-26, in a file dialog, which has the same parts.) Where the address bar is drawn
        without such a field (Windows 11), only the focus in the file list says that it is not open."""
        about = self._focus(window.handle)
        if about is None or about.flags & 0x4:  # GUI_INMENUMODE
            return Field.LINE
        kinds = {handle: self._kind(handle) for handle in self._parts_in(window.handle)}
        fields = [self._in_files(handle) for handle, kind in kinds.items()
                  if kind == "Edit" and self._user.IsWindowVisible(handle)]
        if not all(fields):
            return Field.LINE
        if window.kind in (WINDOWS_DIALOG, "OperationStatusWindow"):
            return Field.ANSWER
        if fields:  # the name closes when anything else takes the focus
            return Field.NAME
        known = not any(DRAWN_PARTS in kind for kind in kinds.values()) and any(
            kind == "Address Band Root" and self._user.IsWindowVisible(handle) for handle, kind in kinds.items())
        folder = window.kind in WINDOWS_FOLDERS
        return Field.LINE if folder and not known and not self._in_files(about.focus) else None

    def chooses_a_file(self, window: Window) -> bool:
        """Whether this is Windows' own dialog that saves or opens a file, by what it is built from, in any language."""
        return window.kind == WINDOWS_DIALOG and any(
            self._kind(part) in ("SHELLDLL_DefView", "DUIViewWndClassName") for part in self._parts_in(window.handle))

    def asks_over_a_file(self, window: Window) -> str | None:
        """The name typed in the dialog that saves or opens a file, "" where it cannot be read, when this window is a
        question open over that dialog: whether to replace the file, say. None for any other window. It goes by whose window
        it is, not by its words. One with a single button only tells something."""
        owner = self._user.GetWindow(window.handle, 4)  # GW_OWNER
        if not owner or self.chooses_a_file(window) or not self.chooses_a_file(self._window(owner)):
            return None
        buttons = [part for part in self._parts_in(window.handle) if self._kind(part) == "Button" and self._user.IsWindowVisible(part)]
        if len(buttons) == 1:
            return None
        fields = [part for part in self._parts_in(owner) if self._kind(part) == "Edit" and self._user.IsWindowVisible(part)
                  and self._numbered(part, owner, FILE_NAME_FIELDS)]
        return self._typed_in(fields[0]).replace("/", "\\").rsplit("\\", 1)[-1] if len(fields) == 1 else ""

    def _numbered(self, part: int, inside: int, numbers: tuple[int, ...]) -> bool:
        """Whether this part of a dialog, or the box around it, has one of these numbers."""
        while part and part != inside:
            if self._user.GetDlgCtrlID(part) in numbers:
                return True
            part = self._user.GetParent(part)
        return False

    def _typed_in(self, field: int) -> str:
        text = ctypes.create_unicode_buffer(1024)
        sent = self._user.SendMessageTimeoutW(field, 0x0D, len(text), text, 0x2, 200, None)  # WM_GETTEXT, unless it hangs
        return text.value if sent else ""

    def _parts_in(self, handle: int) -> list[int]:
        parts: list[int] = []

        def each(part, _):
            parts.append(part)
            return True

        self._user.EnumChildWindows(handle, self._Each(each), 0)
        return parts

    def _in_files(self, handle: int | None) -> bool:
        while handle:
            if self._kind(handle) == "SHELLDLL_DefView":
                return True
            handle = self._user.GetParent(handle)
        return False

    def _focus(self, handle: int) -> ctypes.Structure | None:
        about = self._Focus(size=ctypes.sizeof(self._Focus))
        thread = self._user.GetWindowThreadProcessId(handle, None)
        return about if self._user.GetGUIThreadInfo(thread, ctypes.byref(about)) else None

    def _kind(self, handle: int) -> str:
        kind = ctypes.create_unicode_buffer(257)
        self._user.GetClassNameW(handle, kind, len(kind))
        return kind.value

    def _window(self, handle: int) -> Window:
        pid, title = ctypes.c_ulong(0), ctypes.create_unicode_buffer(1024)
        self._user.GetWindowThreadProcessId(handle, ctypes.byref(pid))
        # For another program's window this reads what the system keeps and sends no message, so it cannot hang.
        self._user.GetWindowTextW(handle, title, len(title))
        return Window(handle, pid.value, self._kind(handle), title.value)

    def _ask(self, pid: int, question: Callable[[int], object]):
        process = self._kernel.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not process:
            return None
        try:
            return question(process)
        finally:
            self._kernel.CloseHandle(process)

    def path(self, pid: int) -> str:
        def read(process: int) -> str:
            size, text = ctypes.c_ulong(1024), ctypes.create_unicode_buffer(1024)
            return text.value if self._kernel.QueryFullProcessImageNameW(process, 0, text, ctypes.byref(size)) else ""

        return self._ask(pid, read) or ""

    def app_id(self, pid: int) -> str:
        """A Store app's id, which the driver may name it by."""
        def read(process: int) -> str:
            size, text = ctypes.c_ulong(256), ctypes.create_unicode_buffer(256)
            return "" if self._kernel.GetApplicationUserModelId(process, ctypes.byref(size), text) else text.value

        return self._ask(pid, read) or ""

    def command_line(self, pid: int) -> str | None:
        def read(process: int) -> str | None:
            # ProcessCommandLineInformation gives a UNICODE_STRING (a length in bytes, a pointer) and then its text.
            data = ctypes.create_string_buffer(8192)
            if self._nt.NtQueryInformationProcess(process, 60, data, len(data), None) < 0:
                return None
            length = ctypes.c_ushort.from_buffer(data).value
            text = ctypes.c_void_p.from_buffer(data, ctypes.sizeof(ctypes.c_void_p)).value
            return ctypes.wstring_at(text, length // 2) if text and length else None

        return self._ask(pid, read)

    def about(self, path: str) -> tuple[str, ...]:
        """The names a program's file gives it, in each language in it."""
        v = self._version
        size = v.GetFileVersionInfoSizeW(path, None)
        data = ctypes.create_string_buffer(size or 1)
        if not size or not v.GetFileVersionInfoW(path, 0, size, data):
            return ()

        def value(key: str) -> tuple[int | None, int]:
            at, length = ctypes.c_void_p(), ctypes.c_uint(0)
            found = v.VerQueryValueW(data, key, ctypes.byref(at), ctypes.byref(length))
            return (at.value, length.value) if found else (None, 0)

        at, length = value("\\VarFileInfo\\Translation")
        languages = struct.iter_unpack("<HH", ctypes.string_at(at, length // 4 * 4)) if at else ()
        found = []
        for language, page in languages:
            for key in ("FileDescription", "ProductName"):
                at, length = value(f"\\StringFileInfo\\{language:04x}{page:04x}\\{key}")
                if at and length:
                    found.append(ctypes.wstring_at(at, length).split("\0", 1)[0])
        return tuple(found)
