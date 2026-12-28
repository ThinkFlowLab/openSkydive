"""Which Linux apps run their input as commands, from a made-up /proc and made-up desktop entries."""

import os
import shutil
import sys
from pathlib import Path

import pytest

from openskydive_bridge.runs_commands import App, Kind, _kind, chord, command_apps_reader
from openskydive_bridge.runs_commands_linux import LinuxApps, _stat, data_dirs, entry

PTS = 136 << 8
TERMINAL = "Categories=GNOME;System;TerminalEmulator;\n"


class Computer:
    """systemd (1), the user's own (900), gnome-shell (1000), and the entries of a few apps."""

    def __init__(self, folder: Path) -> None:
        self.proc, self.data, self.front = folder / "proc", folder / "share", None
        self.windows: list = []
        self.run(1, "/usr/lib/systemd/systemd", 0)
        self.run(900, "/usr/lib/systemd/systemd", 1)
        self.run(1000, "/usr/bin/gnome-shell", 900)
        self.entry("org.gnome.Terminal", "Terminal", "gnome-terminal", TERMINAL + "Name[zh_CN]=终端\n")
        self.entry("org.gnome.gedit", "Text Editor", "gedit %U", "Name[zh_CN]=文本编辑器\nGenericName=Editor\n")
        self.entry("code", "Visual Studio Code", "/usr/share/code/code %F", "StartupWMClass=Code\n")
        self.entry("libreoffice-writer", "LibreOffice Writer", "libreoffice --writer %U",
                   "StartupWMClass=libreoffice-writer\n")

    def entry(self, name: str, shown: str, command: str, more: str = "") -> None:
        path = self.data / "applications" / f"{name}.desktop"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"[Desktop Entry]\nType=Application\nName={shown}\nExec={command}\n{more}"
                        "[Desktop Action new]\nName=New Window\nExec=other\n", encoding="utf-8")

    def run(self, pid: int, exe: str | None, parent: int, *args: str, tty: int = 0, session: int | None = None,
            comm: str | None = None, cgroup: str = "") -> None:
        folder = self.proc / str(pid)
        folder.mkdir(parents=True)
        comm = comm or (exe or "").rsplit("/", 1)[-1][:15]
        fields = ["S", parent, pid, session or pid, tty, -1, 0, *[0] * 12, 100 + pid, 0]
        (folder / "stat").write_text(f"{pid} ({comm}) " + " ".join(map(str, fields)))
        (folder / "cmdline").write_text("".join(f"{word}\0" for word in (args or (exe or comm,))))
        (folder / "cgroup").write_text(f"0::/user.slice/{cgroup}\n")
        if exe:  # another user's cannot be read
            os.symlink(exe, folder / "exe")

    def shell(self, pid: int, parent: int, number: int = 0) -> None:
        self.run(pid, "/usr/bin/bash", parent, "bash", tty=PTS + number)

    def __call__(self):
        return LinuxApps(str(self.proc), [str(self.data)], lambda: self.front, lambda: self.windows)()

    def kind(self, name: str) -> Kind | None:
        return _kind(App(name), self())


@pytest.fixture
def linux(tmp_path):
    return Computer(tmp_path)


def test_a_terminal_counts_before_it_is_open_by_every_name_it_has(linux):
    apps = linux()
    for name in ("Terminal", "终端", "org.gnome.Terminal.desktop", "gnome-terminal", "x-terminal-emulator",
                 str(linux.data / "applications/org.gnome.Terminal.desktop")):
        assert _kind(App(name), apps) is Kind.COMMANDS
    assert not apps.open


def test_an_open_terminal_whose_windows_belong_to_a_server(linux):
    linux.run(2000, "/usr/libexec/gnome-terminal-server", 900)
    assert linux().open  # no shell in it yet
    linux.shell(2001, 2000)
    linux.run(2002, "/usr/bin/ls", 2001, tty=PTS, session=2001)
    linux.front = 2000
    apps = linux()
    assert (apps.open, apps.front, apps.front_known, apps.front_name) == (True, Kind.COMMANDS, True, "Terminal")
    assert "gnome-terminal-server" in apps.commands and not {"bash", "ls"} & (apps.commands | apps.others)


def test_an_editor_counts_while_its_terminal_pane_has_a_shell(linux):
    linux.run(3000, "/usr/share/code/code", 1000)
    linux.run(3001, "/usr/share/code/code", 3000, "/usr/share/code/code --type=utility --dir=/home/u/Notes")
    linux.front = 3000
    apps = linux()
    assert _kind(App("Visual Studio Code"), apps) is None and apps.front is None and apps.front_known
    linux.shell(3002, 3001)
    apps = linux()
    assert _kind(App("Visual Studio Code"), apps) is Kind.COMMANDS
    assert (apps.open, apps.front, apps.front_name) == (True, Kind.COMMANDS, "Visual Studio Code")
    assert linux.kind("Text Editor") is None


def test_an_app_run_by_an_interpreter_is_its_script(linux):
    linux.entry("drop", "Drop Down", "drop-term")
    linux.run(3100, "/usr/bin/python3.12", 900, "/usr/bin/python3", "/usr/bin/drop-term", comm="python3")
    linux.run(3200, "/usr/bin/python3.12", 900, "/usr/bin/python3", "/usr/bin/other", comm="python3")
    linux.shell(3101, 3100)
    apps = linux()
    assert "drop down" in apps.commands and "other" in apps.others
    assert not {"python3", "python3.12"} & (apps.commands | apps.others)


@pytest.fixture
def linux_paths(monkeypatch):
    """Paths as Linux writes them, when the tests run on Windows: no drive, "/" between folders."""
    if sys.platform != "win32":
        return
    real = os.path.realpath
    monkeypatch.setattr(os.path, "realpath", lambda path, **options: os.path.splitdrive(real(path, **options))[1].replace("\\", "/"))
    monkeypatch.setattr(shutil, "which", lambda program: program if os.path.isfile(program) else None)


def test_an_app_found_by_its_own_folder_or_by_its_scope(linux, linux_paths, tmp_path):
    program = tmp_path / "idea" / "bin" / "idea.sh"
    program.parent.mkdir(parents=True)
    program.touch(0o755)
    linux.entry("jetbrains-idea", "IntelliJ IDEA", f'"{program}" %f')
    linux.run(3300, f"{os.path.realpath(tmp_path)}/idea/jbr/bin/java", 1000)
    linux.shell(3301, 3300)
    linux.entry("code-oss", "Code - OSS", "code-oss")
    linux.run(3400, "/usr/lib/electron32/electron", 1000, cgroup=r"app.slice/app-gnome-code\x2doss-3400.scope")
    linux.shell(3401, 3400, 1)
    linux.entry("pad_edit", "Pad", "/snap/bin/pad-edit")
    linux.run(3500, "/snap/pad/1/usr/bin/java", 1000, cgroup="snap.pad.edit-0a1b2c3d-1111-2222-3333-444455556666.scope")
    linux.shell(3501, 3500, 2)
    apps = linux()
    assert {"intellij idea", "code - oss", "pad"} <= apps.commands and "visual studio code" in apps.others


def test_a_terminal_started_from_another_counts_too(linux):
    linux.run(2000, "/usr/libexec/gnome-terminal-server", 900)
    linux.shell(2001, 2000)
    linux.run(2002, "/home/u/odd", 2001, tty=PTS, session=2001)
    linux.shell(2003, 2002, 1)
    assert {"odd", "terminal"} <= linux().commands


def test_a_session_over_ssh_or_under_a_multiplexer_makes_no_app_count(linux):
    linux.run(4000, None, 1, "sshd: u@pts/0", comm="sshd-session")
    linux.shell(4001, 4000)
    linux.run(4100, "/usr/bin/tmux", 900, "tmux", comm="tmux: server")
    linux.shell(4101, 4100, 1)
    linux.run(4200, "/usr/bin/sleep", 900, tty=PTS + 2)  # what gave it its terminal is gone
    apps = linux()
    assert not apps.open and not {"sshd-session", "tmux", "sleep"} & (apps.commands | apps.others)


def test_a_session_whose_app_cannot_be_seen_counts_as_an_open_one(linux):
    linux.shell(4300, 4299)
    assert linux().open


def test_ordinary_apps_are_known_by_every_name(linux):
    linux.run(5000, "/usr/lib/libreoffice/program/soffice.bin", 1000)
    linux.run(5001, None, 1000, "/usr/bin/nautilus", "--gapplication-service", comm="nautilus")
    linux.entry("org.mozilla.firefox", "Firefox", "flatpak run --command=firefox-bin org.mozilla.firefox @@u")
    linux.entry("tool_tool", "Tool", "env HINT=/x/tool.desktop /snap/bin/tool %U", "X-GNOME-FullName[de]=Werkzeug\n")
    apps = linux()
    for name in ("gedit", "Text Editor", "文本编辑器", "org.gnome.gedit", "LibreOffice Writer", "soffice.bin", "soffice",
                 "nautilus", "Firefox", "firefox-bin", "org.mozilla.firefox", "tool", "Werkzeug"):
        assert _kind(App(name), apps) is None, name
    assert not {"editor", "new window", "flatpak", "env", "other"} & apps.others
    assert {"remmina", "nautilus", "code"} <= apps.not_text and "gedit" in apps.editors - apps.not_text
    assert _kind(App("something else"), apps) is Kind.UNLISTED


def test_an_app_no_entry_has_is_told_by_the_process_of_its_window(linux):
    """A browser under the name its toolkit reports, started from a terminal that is open."""
    linux.run(4000, "/usr/libexec/gnome-terminal-server", 900)
    linux.shell(4001, 4000)
    linux.run(7000, "/opt/cft/chrome", 4001, session=4001)
    linux.windows = [(7000, ("Shop - Google Chrome for Testing", "google-chrome-for-testing", "Google-chrome-for-testing")),
                     (4000, ("me@desk: ~", "gnome-terminal-server", "Gnome-terminal"))]
    apps = linux()
    assert apps.open and "me@desk: ~" in apps.windows
    for name in ("Google Chrome for Testing", "Google-chrome-for-testing", "Shop - Google Chrome for Testing"):
        assert _kind(App(name), apps) is None, name
    assert _kind(App("me@desk: ~"), apps) is Kind.COMMANDS


@pytest.mark.parametrize("window, owner", [(8000, 8001), (8001, 8000), (8001, 8001)])
def test_a_terminal_no_entry_has_counts_by_its_window_whichever_of_its_processes_shows_it(linux, window, owner):
    linux.run(8000, "/opt/hyper/hyper", 1000)
    linux.run(8001, "/opt/hyper/helper", 8000)
    linux.shell(8002, owner)
    linux.windows = [(window, ("~ - Hyper Preview", "hyper", "Hyper"))]
    assert linux.kind("Hyper Preview") is Kind.COMMANDS


def test_a_window_whose_process_is_not_the_users_own_is_not_told(linux):
    """A sandboxed app's window gives the id its process has inside: here that is one of the system's."""
    linux.run(47, None, 1, "/usr/sbin/cupsd", comm="cupsd")
    linux.windows = [(47, ("Boxed Terminal", "boxed", "Boxed")), (99999, ("Gone", "gone", "Gone"))]
    assert linux.kind("Boxed Terminal") is linux.kind("Gone") is Kind.UNLISTED


def test_an_app_opened_in_a_terminal_counts(linux):
    linux.entry("vim", "Vim", "vim %F", "Terminal=true\n")
    linux.entry("notes", "Notes", "sh -c 'cd ~ && gnome-terminal -- notes'")
    assert {"vim", "notes"} <= linux().commands


def test_a_name_a_terminal_shares_with_an_ordinary_app_counts(linux):
    linux.entry("player", "Terminal", "player")
    apps = linux()
    assert "terminal" in apps.commands and "terminal" not in apps.others and "player" in apps.others


def test_a_launcher_counts_for_what_is_typed(linux):
    linux.entry("org.kde.krunner", "KRunner", "/usr/bin/krunner")
    linux.front = 1000
    apps = linux()
    assert _kind(App("KRunner"), apps) is _kind(App("gnome-shell"), apps) is Kind.LAUNCHER
    assert (apps.front, apps.front_known, apps.front_name) == (Kind.LAUNCHER, True, "gnome-shell")
    assert {chord("Alt+F2"), chord("ctrl+alt+t"), chord("super")} <= apps.run_keys


def test_the_front_app_is_unknown_on_wayland_in_a_sandbox_and_behind_the_bar(linux):
    linux.run(6000, "/usr/bin/openskydive", 1000)
    linux.entry("openSkydive", "openSkydive", "openskydive")
    linux.run(47, "/usr/sbin/cupsd", 1)  # a sandboxed window gives the id it has inside, 47
    for front in (None, 6000, 47, 99999):
        linux.front = front
        apps = linux()
        assert (apps.front, apps.front_known) == (None, False), front


def test_an_ordinary_app_in_front(linux):
    linux.run(6100, "/usr/bin/gedit", 1000)
    linux.front = 6100
    apps = linux()
    assert (apps.front, apps.front_known, apps.front_name) == (None, True, "Text Editor")
    assert "text editor" in apps.front_names


def test_a_process_name_with_brackets_and_spaces():
    one = _stat(f"7 (a) b (c) S 5 7 6 {PTS + 3} -1 0 " + "0 " * 12 + "99 0")
    assert (one.pid, one.comm, one.parent, one.session, one.on_pts, one.started) == (7, "a) b (c", 5, 6, True, "99")
    assert not _stat("7 (x) S 5 7 6 1025 -1 0 " + "0 " * 12 + "99 0").on_pts  # tty1
    assert _stat("7 (kthread) S 2 0 0 0 -1 2129984 " + "0 " * 12 + "99 0") is None


def test_no_process_table_is_an_error_not_an_empty_list(linux, tmp_path):
    (tmp_path / "empty").mkdir()
    for proc in ("missing", "empty"):
        with pytest.raises(OSError):
            LinuxApps(str(tmp_path / proc), [str(linux.data)], lambda: None)()


def test_a_process_that_ends_meanwhile_and_a_broken_entry_are_passed_over(linux):
    (linux.proc / "77").mkdir()
    os.symlink("/nowhere", linux.data / "applications" / "gone.desktop")
    (linux.data / "applications" / "odd.desktop").write_bytes(b"\xff\xfe\nExec='\n[Desktop Entry]\nExec='x\n")
    assert "odd" in linux().others


def test_an_entry_that_changes_is_read_again(linux):
    read = LinuxApps(str(linux.proc), [str(linux.data)], lambda: None)
    assert "text editor" in read().others
    linux.entry("org.gnome.gedit", "Text Editor", "gedit", TERMINAL)
    assert "text editor" in read().commands


def test_entries_in_folders_and_where_they_are_looked_for(linux):
    linux.entry("wine/Programs/Paint", "Paint", "wine paint")
    assert {"paint", "wine-programs-paint"} <= linux().others
    assert entry(str(linux.data / "applications/wine/Programs/Paint.desktop"), "x.desktop").title == "Paint"
    found = data_dirs({"XDG_DATA_HOME": "/h", "XDG_DATA_DIRS": "/a:/usr/share"})
    assert found[:3] == ["/h", "/a", "/usr/share"] and "/var/lib/flatpak/exports/share" in found


def test_linux_has_this_reader():
    assert isinstance(command_apps_reader("linux"), LinuxApps)


def test_a_developer_tool_may_open_a_command_line(linux):
    linux.entry("devtool", "Dev Tool", "/opt/devtool/devtool", "Categories=Development;IDE;\n")
    linux.run(3100, "/opt/devtool/devtool", 1000)
    linux.front = 3100
    apps = linux()
    assert "dev tool" in apps.hosts - apps.commands - apps.others
    assert (apps.open, apps.front) == (False, Kind.HOST)
    assert chord("alt+tab") in apps.switch_keys and chord("ctrl+`") in apps.run_keys
