"""Which Mac apps run their input as commands, from a made-up disk, process table and ``lsappinfo``."""

import plistlib
from pathlib import Path

import pytest

from openskydive_bridge.runs_commands import Kind, chord, command_apps_reader
from openskydive_bridge.runs_commands_mac import MacApps, bundle, with_terminal

SHELL = [{"CFBundleTypeRole": "Shell", "LSItemContentTypes": ["public.unix-executable"]}]
PS = "/bin/ps"


def app(folder: Path, name: str, bundle_id: str, **info) -> str:
    contents = folder / f"{name}.app" / "Contents"
    (contents / "Resources").mkdir(parents=True)
    (contents / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": bundle_id, **info}))
    return str(contents.parent)


@pytest.fixture
def mac(tmp_path):
    """Terminal, Script Editor, Code (its terminal pane is a shell under a helper), Notes."""
    paths = {
        "terminal": app(tmp_path / "Utilities", "Terminal", "com.apple.Terminal", CFBundleDocumentTypes=SHELL),
        "scripts": app(tmp_path, "Script Editor", "com.apple.ScriptEditor2"),
        "code": app(tmp_path, "Code", "com.microsoft.VSCode", CFBundleDisplayName="Visual Studio Code"),
        "notes": app(tmp_path, "Notes", "com.apple.Notes"),
    }
    table = {"CFBundleDisplayName": "备忘录"}
    Path(paths["notes"], "Contents/Resources/InfoPlist.loctable").write_bytes(plistlib.dumps({"zh_CN": table}))
    return tmp_path, paths


def reader(folder, running, front, ps=""):
    def run(*command):
        if command[0] == PS:
            return ps
        if command[1] == "list":
            return "".join(f' {n}) "Shown {Path(p).stem}" ASN:0x0-0x{n}:\n    bundle path="{p}"\n'
                           for n, p in enumerate(running, 1))
        if command[1] == "front":
            return "ASN:0x0-0x1:\n" if front else "\n"
        return f'bundle path="{front}"\n'
    return MacApps(run, (str(folder),))


def test_a_terminal_by_what_it_declares_and_script_editor_by_its_id(mac):
    folder, paths = mac
    apps = reader(folder, [paths["notes"]], paths["notes"])()
    assert {"terminal", "com.apple.terminal", "script editor", "com.apple.scripteditor2"} <= apps.commands
    assert {"notes", "备忘录", "com.apple.notes", "code", "shown notes"} <= apps.others
    assert (apps.open, apps.front, apps.front_known) == (False, None, True)


def test_an_open_terminal_in_front(mac):
    folder, paths = mac
    apps = reader(folder, [paths["terminal"], paths["notes"]], paths["terminal"])()
    assert (apps.open, apps.front, apps.front_name) == (True, Kind.COMMANDS, "Terminal")


def test_an_editor_counts_while_its_terminal_pane_has_a_shell(mac):
    folder, paths = mac
    helper = f"{paths['code']}/Contents/Frameworks/Code Helper.app/Contents/MacOS/Code Helper"
    ps = (f"  100     1 ??       {paths['code']}/Contents/MacOS/Code\n  101   100 ??       {helper}\n"
          "  102   101 ttys004  /bin/zsh\n  103   102 ttys004  ls\n")
    apps = reader(folder, [paths["code"]], paths["code"], ps)()
    assert "visual studio code" in apps.commands and apps.open and apps.front is Kind.COMMANDS
    assert "code" in reader(folder, [paths["code"]], paths["code"])().others  # its pane closed


def test_the_app_that_gave_a_shell_its_device_not_one_started_from_that_shell():
    term, player = "/A/Term.app/Contents/MacOS/Term", "/A/Player.app/Contents/MacOS/Player"
    login = f"1 0 ?? /sbin/launchd\n5 1 ?? {term}\n6 5 ttys001 login\n7 6 ttys001 -zsh\n8 7 ttys001 {player}\n"
    assert with_terminal(login) == {"/A/Term.app"}
    assert with_terminal(login + "9 7 ttys001 tmux\n10 9 ttys002 -zsh\n") == {"/A/Term.app"}


def test_a_front_app_that_cannot_be_read_is_said_to_be_unknown(mac):
    folder, paths = mac
    assert not reader(folder, [paths["notes"]], None)().front_known


def test_no_answer_from_the_system_is_an_error_not_an_empty_list(mac):
    with pytest.raises(OSError):
        reader(mac[0], [], None)()


def test_an_app_with_no_readable_info_keeps_its_name(tmp_path):
    (tmp_path / "Odd.app").mkdir()
    assert "odd" in bundle(str(tmp_path / "Odd.app")).names


def test_the_names_an_older_app_has_in_other_languages(tmp_path):
    path = app(tmp_path, "Old", "x.old")
    folder = Path(path, "Contents/Resources/zh_CN.lproj")
    folder.mkdir()
    (folder / "InfoPlist.strings").write_text('"CFBundleDisplayName" = "旧应用";', encoding="utf-16")
    assert "旧应用" in bundle(path).names


def test_each_system_has_its_reader():
    assert isinstance(command_apps_reader("darwin"), MacApps)


def test_a_developer_tool_may_open_a_command_line(tmp_path):
    kind = {"LSApplicationCategoryType": "public.app-category.developer-tools"}
    code = app(tmp_path, "Code", "com.microsoft.VSCode", **kind)
    apps = reader(tmp_path, [code], code)()
    assert "code" in apps.hosts - apps.commands - apps.others
    assert (apps.open, apps.front) == (False, Kind.HOST)
    assert {chord("cmd+tab"), chord("cmd+o"), chord("cmd+down")} <= apps.switch_keys and chord("ctrl+`") in apps.run_keys
    pane = reader(tmp_path, [code], code, f"  100     1 ??       {code}/Contents/MacOS/Code\n"
                                          "  102   100 ttys004  /bin/zsh\n")()
    assert "code" in pane.commands - pane.hosts and pane.front is Kind.COMMANDS
