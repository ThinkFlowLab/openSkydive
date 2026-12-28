"""Which Mac apps run their input as commands, from a made-up disk, process table and ``lsappinfo``."""

import os
import plistlib
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from openskydive_bridge import runs_commands_mac
from openskydive_bridge.runs_commands import Kind, chord, command_apps_reader
from openskydive_bridge.runs_commands_mac import MacApps, bundle, with_terminal

SHELL = [{"CFBundleTypeRole": "Shell", "LSItemContentTypes": ["public.unix-executable"]}]
PS = "/bin/ps"


def mac_path(path: Path | str) -> str:
    return os.path.splitdrive(path)[1].replace("\\", "/") if sys.platform == "win32" else str(path)


def app(folder: Path, name: str, bundle_id: str, **info) -> str:
    contents = folder / f"{name}.app" / "Contents"
    (contents / "Resources").mkdir(parents=True)
    (contents / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": bundle_id, **info}))
    return mac_path(contents.parent)


@pytest.fixture(autouse=True)
def mac_paths(monkeypatch, tmp_path):
    """On Windows the made-up disk's paths read as a Mac's: "/" between folders, and no drive (the current one is meant)."""
    if sys.platform != "win32":
        return

    def scandir(folder: str) -> list:
        return [SimpleNamespace(name=one.name, path=f"{mac_path(folder)}/{one.name}", is_dir=one.is_dir, is_symlink=one.is_symlink)
                for one in os.scandir(folder)]

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(runs_commands_mac, "os", SimpleNamespace(**{**vars(os), "scandir": scandir}))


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
    assert {"notes", "备忘录", "shown notes"} <= apps.front_names and "terminal" not in apps.front_names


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


XML = """<?xml version="1.0" encoding="{}"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict><key>CFBundleIdentifier</key><string>com.example.term</string>
<key>CFBundleDisplayName</key><string>终端机</string>{}</dict></plist>
"""
MISLABELLED = XML.format("UTF-8", "").encode("utf-16")  # iTerm 3.7.10 has its InfoPlist.strings like this
CUT_OFF = b'<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0"><dict><key>CFBundleName</key>'
NO_DATE = XML.format("UTF-8", "<key>Built</key><date>yesterday</date>").encode()  # plistlib raises AttributeError


def strings_of(path: str) -> Path:
    folder = Path(path, "Contents/Resources/de.lproj")
    folder.mkdir()
    return folder / "InfoPlist.strings"


@pytest.mark.parametrize("raw", (
    MISLABELLED, XML.format("UTF-16", "").encode("utf-8"), XML.format("UTF-8", "").encode(), XML.format("UTF-16", "").encode("utf-16"),
    '/* names */\nCFBundleDisplayName = "终端机";\n'.encode("utf-16"), '"CFBundleDisplayName" = "终端机";'.encode(),
))
def test_a_translated_name_is_read_whatever_encoding_the_file_says_it_has(tmp_path, raw):
    path = app(tmp_path, "Term", "com.example.term")
    strings_of(path).write_bytes(raw)
    assert "终端机" in bundle(path).names


NO_ENCODING = b'<?xml version="1.0" encoding="no-such"?><plist version="1.0"><dict></plist>'
KEY_ALONE = b'<plist version="1.0"><key>CFBundleName</key></plist>'  # IndexError
A_LIST = b'<plist version="1.0"><array/></plist>'


def nested() -> bytes:
    """A binary list in a list and so on, deeper than Python goes: RecursionError."""
    count = 20_000
    objects = [b"\xa1" + (n + 1).to_bytes(2, "big") for n in range(count)] + [b"\xa0"]
    places, at = b"", 8
    for one in objects:
        places, at = places + at.to_bytes(4, "big"), at + len(one)
    return (b"bplist00" + b"".join(objects) + places + bytes(6) + b"\x04\x02" + len(objects).to_bytes(8, "big") + bytes(8)
            + at.to_bytes(8, "big"))


BROKEN = (b"", CUT_OFF, NO_DATE, NO_ENCODING, KEY_ALONE, A_LIST, nested(), b"\xff\xfe", b"\x00\xd8", b"bplist00")


@pytest.mark.parametrize("raw", BROKEN, ids=lambda raw: str(raw[:12] + raw[-20:]))
def test_an_app_whose_own_file_cannot_be_read_may_be_a_shell_and_the_others_stay_known(mac, raw):
    folder, paths = mac
    broken = app(folder, "Broken", "com.example.broken")
    Path(broken, "Contents/Info.plist").write_bytes(raw)
    apps = reader(folder, [broken], broken)()
    assert {"terminal", "broken"} <= apps.commands and "notes" in apps.others
    assert apps.front is Kind.COMMANDS


class Lock:
    def __init__(self) -> None:
        self.taken: dict[Path, int] = {}

    def __call__(self, path: Path) -> None:
        self.taken[path] = path.stat().st_mode
        if sys.platform == "win32":  # there chmod only stops writing: everyone is denied reading, and what is in it too
            self._windows(path, "/deny", f"*S-1-1-0:{'(OI)(CI)' if path.is_dir() else ''}(RD)")
        else:
            path.chmod(0)

    def give_back(self, path: Path) -> None:
        mode = self.taken.pop(path)
        if sys.platform == "win32":
            self._windows(path, "/remove:d", "*S-1-1-0")
        else:
            path.chmod(mode)

    @staticmethod
    def _windows(path: Path, *change: str) -> None:
        subprocess.run(["icacls", str(path), *change], check=True, capture_output=True)


@pytest.fixture
def locked():
    """Takes every permission from a file or folder, and gives them back at the end so that it can be removed."""
    if sys.platform != "win32" and os.geteuid() == 0:
        pytest.skip("root opens every file")
    lock = Lock()
    yield lock
    for path in list(lock.taken):
        lock.give_back(path)


@pytest.mark.parametrize("place", ("Contents/Info.plist", "Contents", ""))
def test_an_app_whose_own_file_may_not_be_opened_may_be_a_shell_and_the_others_stay_known(mac, locked, place):
    folder, paths = mac
    closed = app(folder, "Closed", "com.example.closed")
    locked(Path(closed, place))
    apps = reader(folder, [closed], closed)()
    assert {"terminal", "closed"} <= apps.commands and "notes" in apps.others
    assert (apps.open, apps.front) == (True, Kind.COMMANDS)


def test_an_app_without_a_file_of_its_own_is_an_ordinary_app(mac):
    folder, paths = mac
    phone = folder / "Phone.app"
    (phone / "Wrapper").mkdir(parents=True)
    apps = reader(folder, [str(phone)], str(phone))()
    assert "phone" in apps.others - apps.commands
    assert (apps.open, apps.front, apps.front_known) == (False, None, True)


def test_a_running_program_that_is_no_bundle_is_an_ordinary_app(mac):
    folder, paths = mac
    program = folder / "sharingd"
    program.write_bytes(b"program")
    apps = reader(folder, [str(program)], str(program))()
    assert "sharingd" in apps.others - apps.commands
    assert (apps.open, apps.front) == (False, None)


def test_an_app_is_read_again_only_when_its_file_has_changed(mac):
    folder, paths = mac
    own = Path(paths["notes"], "Contents/Info.plist")
    apps = reader(folder, [paths["notes"]], paths["notes"])
    apps()
    before = own.stat().st_mtime
    own.write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.example.updated"}))
    os.utime(own, (before, before))
    assert "com.apple.notes" in apps().others
    os.utime(own, (before + 60, before + 60))
    assert "com.example.updated" in apps().others


def test_an_app_that_may_be_opened_later_is_read_then(mac, locked):
    folder, paths = mac
    own = Path(paths["notes"], "Contents/Info.plist")
    locked(own)
    apps = reader(folder, [paths["notes"]], paths["notes"])
    assert "notes" in apps().commands
    locked.give_back(own)  # its time of change stays the same
    assert "com.apple.notes" in apps().others and "notes" not in apps().commands


@pytest.mark.parametrize("place", ("InfoPlist.loctable", "de.lproj/InfoPlist.strings"))
def test_a_file_of_names_that_may_not_be_opened_only_leaves_out_its_names(mac, locked, place):
    folder, paths = mac
    closed = app(folder, "Closed", "com.example.closed")
    strings_of(closed)
    names_file = Path(closed, "Contents/Resources", place)
    names_file.write_bytes(plistlib.dumps({"CFBundleName": "关闭"}))
    locked(names_file)
    apps = reader(folder, [closed], closed)()
    assert {"closed", "com.example.closed", "notes"} <= apps.others and "关闭" not in apps.others | apps.commands


@pytest.mark.parametrize("raw", BROKEN, ids=lambda raw: str(raw[:12] + raw[-20:]))
@pytest.mark.parametrize("place", ("InfoPlist.loctable", "de.lproj/InfoPlist.strings"))
def test_a_broken_file_of_names_only_leaves_out_its_names(mac, place, raw):
    folder, paths = mac
    broken = app(folder, "Broken", "com.example.broken")
    strings_of(broken)
    Path(broken, "Contents/Resources", place).write_bytes(raw)
    apps = reader(folder, [broken], broken)()
    assert "terminal" in apps.commands and {"broken", "com.example.broken", "notes"} <= apps.others


def test_a_number_too_long_to_write_does_not_stop_the_reading(tmp_path):
    path = app(tmp_path, "Term", "com.example.term")
    long = "<integer>0x" + "f" * 5000 + "</integer>"
    Path(path, "Contents/Info.plist").write_text(
        f"<plist><dict><key>CFBundleIdentifier</key>{long}<key>CFBundleDocumentTypes</key><array><dict><key>CFBundleTypeRole</key>"
        f"<string>Shell</string><key>LSItemContentTypes</key><array>{long}<string>public.unix-executable</string></array></dict></array>"
        "</dict></plist>")
    assert (bundle(path).id, bundle(path).shell, bundle(path).unread) == ("", True, False)


@pytest.mark.parametrize("types", (7, "public.unix-executable", [1, "public.unix-executable"], None))
def test_file_types_of_another_kind_do_not_stop_the_reading(tmp_path, types):
    kind = {"CFBundleTypeRole": "Shell", **({} if types is None else {"LSItemContentTypes": types})}
    path = app(tmp_path, "Term", "com.example.term", CFBundleDocumentTypes=[kind])
    assert bundle(path).shell is ("unix" in str(types))


def test_a_shell_whose_own_file_is_mislabelled_is_still_a_shell(tmp_path):
    path = app(tmp_path, "Term", "com.example.term")
    shell = ("<key>CFBundleDocumentTypes</key><array><dict><key>CFBundleTypeRole</key><string>Shell</string>"
             "<key>LSItemContentTypes</key><array><string>public.unix-executable</string></array></dict></array>")
    Path(path, "Contents/Info.plist").write_bytes(XML.format("UTF-8", shell).encode("utf-16"))
    assert bundle(path).shell and bundle(path).id == "com.example.term"


def test_the_systems_own_apps_are_known_by_their_name_in_each_language(mac):
    folder, paths = mac
    finder = app(folder, "Finder", "com.apple.finder")
    Path(finder, "Contents/Resources/InfoPlist.loctable").write_bytes(plistlib.dumps({"de": {"CFBundleName": "Dateien"}}))
    apps = reader(folder, [paths["notes"], finder], finder)()
    assert {"finder", "dateien", "shown finder", "anydesk", "emacs", "code"} <= apps.not_text
    assert {"notes", "备忘录", "shown notes", "textedit"} <= apps.editors
    assert not {"notes", "备忘录", "terminal"} & apps.not_text and not {"dateien", "terminal", "code"} & apps.editors
