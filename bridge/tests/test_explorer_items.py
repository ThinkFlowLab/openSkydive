"""What finds and deletes an item on disk (explorer_items.py). The Windows part runs on real files in a folder of the test's own."""

import asyncio
import json
import ntpath
import os
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from openskydive_bridge import explorer_items as disk
from openskydive_bridge.delete_worker import DeleteWorker, Lost, carried_out, each_deleted

windows = pytest.mark.skipif(sys.platform != "win32", reason="Deletes with Windows' own calls")


def item(name, folder=False):
    return {"name": name, "path": "C:\\Docs\\" + name, "dir": folder}


def found(wanted, *items):
    return [each["name"] for each in disk.called(items, wanted)]


def test_an_item_is_found_by_its_name_with_or_without_its_ending():
    items = item("Report.docx"), item("notes.txt"), item("my.folder", folder=True)
    assert found("report", *items) == found("REPORT.DOCX", *items) == ["Report.docx"]
    assert found("my", *items) == []  # a folder has no ending
    assert found("rep", *items) == found("", *items) == found("...", *items) == []


def test_all_items_that_a_name_fits_are_found():
    assert found("report", item("report.docx"), item("report.pdf"), item("report", folder=True)) == ["report.docx", "report.pdf", "report"]


def test_capitals_spaces_and_quotation_marks_do_not_count_and_nothing_else():
    items = item("Report 1.txt"), item("report1.txt"), item("report-1.txt")
    assert found("“report 1”", *items) == found("REPORT1.TXT", *items) == ["Report 1.txt", "report1.txt"]  # two: the user is asked
    assert found("report 1", items[2]) == []


def test_names_close_to_one_that_fits_none_are_told():
    items = [item(name) for name in ("report-1.txt", "report-2.txt", "notes.txt", "Reports", "a.txt")]
    assert set(disk.close_to(items, ["report 1"])) == {"report-1.txt", "report-2.txt", "Reports"}
    assert disk.close_to([item("季度报告终稿.docx"), item("合同.pdf")], ["季度报告"]) == ["季度报告终稿.docx"]


def named(words, *names):
    return {ntpath.basename(path) for path in disk.said_names([item(name) for name in names], words)}


def test_a_name_counts_only_as_a_whole():
    for name, said in (("a.txt", "Delete A.TXT."), ("报告.docx", "把报告永久删掉"), ("a.txt", "删除a.txt吧"), ("Old files", "trash the “old  files” folder"),
                       ("report1.txt", "Delete report 1")):
        assert named(said, name) == {name}
    for name, said in (("port.txt", "Delete report.txt"), ("a.txt", "Delete a.txt.bak"), ("report.pdf", "Delete report.txt"),
                       ("Old files", "Delete Old"), ("Old files", "Open old\nfiles"), ("a.txt", "Delete it")):
        assert named(said, name) == set()


def test_a_name_inside_a_longer_one_is_not_said():
    assert named("delete old a.txt", "a.txt", "old a.txt") == {"old a.txt"}
    assert named("delete a.txt and old a.txt", "a.txt", "old a.txt") == {"a.txt", "old a.txt"}
    for missed in ("年度报告", "年度报告.docx"):
        assert not disk.said_names([item("报告.docx")], "永久删除年度报告", [missed])
    assert not disk.said_names([item("report.txt")], "delete old report.txt", ["old report"])
    assert disk.said_names([item("report.txt")], "delete old report.txt. No, report.txt", ["old report.txt"])
    assert named("delete a.txt", "a.txt", "a.pdf") == {"a.txt"} and named("delete a", "a.txt", "a.pdf") == {"a.txt", "a.pdf"}


# ---- on real files -----------------------------------------------------------------------------------------------

def go():
    pass


def make(path: Path, text="x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def number(path) -> list[int]:
    with disk._opened(str(path), disk._READ_ATTRIBUTES, disk._SHARE_ALL) as handle:
        return disk._identity(handle)


def about(path) -> dict:
    return {"path": str(path), "id": number(path)}


def for_good(path, ready=go, identity=None):
    return disk._for_good(str(path), identity or number(path), ready)


@contextmanager
def in_use(path):
    import win32file
    handle = win32file.CreateFile(str(path), 0x80000000, 1, None, 3, 0, None)
    try:
        yield
    finally:
        handle.Close()


def junction(link: Path, target: Path) -> Path:
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    return link


@pytest.fixture
def folder(tmp_path):
    return Path(os.path.realpath(tmp_path))


@windows
def test_a_file_and_a_folder_are_deleted_for_good(folder):
    one, many = make(folder / "a.txt"), make(folder / "b" / "c" / "d.txt").parents[1]
    assert for_good(one) == for_good(many) == {"done": disk.FOR_GOOD}
    assert not list(folder.iterdir())


@windows
def test_an_item_goes_to_the_recycle_bin_and_is_the_same_one_there(folder, monkeypatch):
    path, sinks, recycle = make(folder / "a.txt", "mine"), [], disk._recycle
    monkeypatch.setattr(disk, "_recycle", lambda *args, **options: sinks.append(recycle(*args, **options)) or sinks[-1])
    identity = number(path)
    assert disk.has_bin(str(path), identity) is True and path.exists()  # asking leaves it where it is
    assert disk._to_bin(str(path), identity, go) == {"done": disk.BIN}
    kept = Path(sinks[-1].now_at)
    assert not path.exists() and kept.read_text(encoding="utf-8") == "mine"
    kept.unlink()  # the test leaves nothing in the user's Recycle Bin
    kept.with_name("$I" + kept.name[2:]).unlink()


@windows
@pytest.mark.parametrize("settings", [{"NukeOnDelete": 1, "MaxCapacity": 100}, {"NukeOnDelete": 0, "MaxCapacity": 0}])
def test_a_bin_that_is_off_or_too_small_is_no_bin(folder, monkeypatch, settings):
    path = make(folder / "a.txt")

    @contextmanager
    def key(*_):
        yield None
    monkeypatch.setattr(disk, "winreg", SimpleNamespace(HKEY_CURRENT_USER=0, OpenKey=key, QueryValueEx=lambda _, name: (settings[name], 4)))
    assert disk.has_bin(str(path), number(path)) is False
    assert disk._to_bin(str(path), number(path), go)["why"] == disk.NO_BIN and path.exists()


@windows
def test_a_bin_whose_settings_cannot_be_read_is_not_relied_on(folder, monkeypatch):
    path = make(folder / "a.txt")
    monkeypatch.setattr(disk, "_BIN_SETTINGS", "Software\\openSkydive-none\\")
    assert disk.has_bin(str(path), number(path)) is False
    assert disk._to_bin(str(path), number(path), go)["why"] == disk.NO_BIN and path.exists()


@windows
def test_what_windows_would_not_put_in_the_bin_stays(folder, monkeypatch):
    path, sink = make(folder / "a.txt"), disk._Sink(go, probe=False)
    from win32com.server.exception import COMException
    with pytest.raises(COMException):
        sink.PreDeleteItem(0, None)
    assert sink.why == disk.NO_BIN and path.exists()


@windows
@pytest.mark.parametrize("way", [disk._to_bin, disk._for_good])
def test_another_file_under_the_same_name_is_left(folder, way):
    path = make(folder / "a.txt")
    identity = number(path)
    make(folder / "new.txt", "another").replace(path)
    assert way(str(path), identity, go)["why"] == disk.CHANGED and path.read_text(encoding="utf-8") == "another"


@windows
@pytest.mark.parametrize("way", [disk._to_bin, disk._for_good])
def test_a_file_that_was_written_to_or_is_gone_is_not_deleted(folder, way):
    path = make(folder / "a.txt")
    identity = number(path)
    make(path, "longer than before")
    assert way(str(path), identity, go)["why"] == disk.CHANGED and path.exists()
    path.unlink()
    assert way(str(path), identity, go)["why"] == disk.CHANGED


@windows
@pytest.mark.parametrize("way", [disk._to_bin, disk._for_good])
def test_a_folder_with_a_file_in_use_is_left_whole(folder, way):
    many = make(folder / "b" / "open.txt").parent
    make(many / "a.txt")
    with in_use(many / "open.txt"):
        result = way(str(many), number(many), go)
    assert (result["done"], result["why"]) == (disk.NOT_DONE, disk.IN_USE)
    assert sorted(path.name for path in many.iterdir()) == ["a.txt", "open.txt"]


@windows
def test_what_is_read_only_is_not_deleted_for_good(folder):
    many = make(folder / "b" / "a.txt").parent
    make(many / "z.txt").chmod(0o444)
    assert for_good(many) == {"done": disk.NOT_DONE, "why": disk.READ_ONLY, "at": "z.txt", "part": 0}
    assert len(list(many.iterdir())) == 2
    (many / "z.txt").chmod(0o666)


@windows
def test_a_link_is_deleted_and_not_what_it_points_to(folder):
    target = make(folder / "target" / "keep.txt").parent
    link, holds = junction(folder / "link", target), folder / "holds"
    holds.mkdir()
    junction(holds / "inner", target)
    assert disk._is_link(str(link)) and not disk._is_link(str(target))
    assert for_good(link) == for_good(holds) == {"done": disk.FOR_GOOD}
    assert [path.name for path in folder.iterdir()] == ["target"] and (target / "keep.txt").exists()


@windows
def test_a_stop_leaves_the_rest_and_says_how_much_is_gone(folder):
    many = folder / "many"
    for n in range(6):
        make(many / str(n))
    left = iter(range(10))

    def ready():
        if next(left, None) is None:
            raise disk.Blocked(disk.STOPPED)
    result = for_good(many, ready)
    assert result["why"] == disk.STOPPED and 0 < result["part"] == 6 - len(list(many.iterdir())) < 6


@pytest.fixture
def binned(monkeypatch):
    """Where the Recycle Bin has what a test put there. It is taken out again at the end: nothing stays in the user's own."""
    sinks, recycle = [], disk._recycle
    monkeypatch.setattr(disk, "_recycle", lambda *args, **options: sinks.append(recycle(*args, **options)) or sinks[-1])
    yield lambda: [Path(sink.now_at) for sink in sinks if sink.now_at]
    for kept in (Path(sink.now_at) for sink in sinks if sink.now_at):
        kept.unlink()
        kept.with_name("$I" + kept.name[2:]).unlink()


def deleted(items, for_good, ready=go):
    """What the bridge has the process do with these items, with the real requests."""
    async def may_begin():
        return True
    worker = SimpleNamespace(ask=lambda request, limit: disk.answer(None, request, ready), tell=lambda line: None)
    return asyncio.run(each_deleted(worker, items, for_good, lambda: "go", may_begin))


DONE, LEFT = [{"done": disk.BIN}, {"done": disk.FOR_GOOD}], {"done": disk.NOT_DONE, "why": disk.LEFT, "at": ""}


@windows
@pytest.mark.parametrize("for_good", [False, True])
def test_several_items_are_deleted_and_no_other(folder, binned, for_good):
    paths = [make(folder / name, name) for name in ("a.txt", "b.txt", "c.txt", "a2.txt")]
    assert disk.all_have_bin([about(path) for path in paths[:3]]) is True and len(list(folder.iterdir())) == 4
    assert deleted([about(path) for path in paths[:3]], for_good) == [DONE[for_good]] * 3
    assert list(folder.iterdir()) == [folder / "a2.txt"]
    assert [path.read_text(encoding="utf-8") for path in binned()] == ([] if for_good else ["a.txt", "b.txt", "c.txt"])


@windows
@pytest.mark.parametrize("for_good", [False, True])
@pytest.mark.parametrize("change", ["written", "replaced", "renamed", "gone"])
def test_one_item_that_changed_keeps_all_of_them(folder, change, for_good):
    a, b, c = (make(folder / f"{name}.txt", name) for name in "abc")
    items = [about(path) for path in (a, b, c)]
    match change:
        case "written":
            make(c, "longer than before")
        case "replaced":
            make(folder / "new.txt", "another").replace(c)
        case "renamed":
            c.rename(folder / "d.txt")
        case "gone":
            c.unlink()
    there = sorted(folder.iterdir())
    missing = "" if c.exists() else "c.txt"
    assert deleted(items, for_good) == [LEFT, LEFT, {"done": disk.NOT_DONE, "why": disk.CHANGED, "at": missing}]
    assert sorted(folder.iterdir()) == there


@windows
@pytest.mark.parametrize("for_good", [False, True])
def test_an_item_in_use_stays_and_the_others_go(folder, binned, for_good):
    paths = [make(folder / f"{name}.txt") for name in "abc"]
    with in_use(paths[1]):
        first, second, third = deleted([about(path) for path in paths], for_good)
    assert first == third == DONE[for_good] and (second["done"], second["why"]) == (disk.NOT_DONE, disk.IN_USE)
    assert list(folder.iterdir()) == [paths[1]]


@windows
@pytest.mark.parametrize("for_good", [False, True])
def test_a_stop_between_two_items_leaves_the_rest(folder, binned, for_good):
    paths = [make(folder / f"{name}.txt") for name in "abcd"]

    def ready():
        if not paths[1].exists():
            raise disk.Blocked(disk.STOPPED)
    result = deleted([about(path) for path in paths], for_good, ready)
    assert result[:2] == [DONE[for_good]] * 2 and result[2]["why"] == disk.STOPPED and result[3] == LEFT
    assert sorted(folder.iterdir()) == paths[2:]


@windows
def test_items_that_the_bin_has_room_for_only_one_by_one_stay(folder, monkeypatch):
    items = [about(make(folder / f"{name}.txt", "x" * 60)) for name in "ab"]
    monkeypatch.setattr(disk, "_room", lambda path: 100)
    assert disk.all_have_bin(items[:1]) is True and disk.all_have_bin(items) is False
    assert deleted(items, False) == [LEFT, {"done": disk.NOT_DONE, "why": disk.NO_BIN, "at": ""}]
    assert len(list(folder.iterdir())) == 2


class Views:
    """Shell.Application with a File Explorer window for each folder."""

    def __init__(self, *shown):
        self._shown = shown

    def Windows(self):  # noqa: N802
        return [SimpleNamespace(FullName=program, Document=SimpleNamespace(
            Folder=SimpleNamespace(Self=SimpleNamespace(Path=str(path))),
            SelectedItems=lambda chosen=chosen: SimpleNamespace(Count=len(chosen), Item=lambda n: SimpleNamespace(Path=str(chosen[n])))))
            for program, path, *chosen in self._shown]


EXPLORER = "C:\\Windows\\explorer.exe"


@windows
def test_only_what_is_in_a_folder_open_in_file_explorer_is_found(folder):
    make(folder / "open" / "a.txt")
    make(folder / "open" / "inside" / "b.txt")
    make(folder / "shut" / "c.txt")
    make(folder / "browser" / "d.txt")
    app = Views((EXPLORER, folder / "open", folder / "open" / "a.txt"), (EXPLORER, "::{20D04FE0-3AEA-1069-A2D8-08002B30309D}"),
                ("C:\\x\\iexplore.exe", folder / "browser"))
    one = disk.find(app, "a", "delete a.txt")
    assert [(each["name"], each["selected"], each["id"]) for each in one["items"]] == [("a.txt", True, number(folder / "open" / "a.txt"))]
    assert one["folders"] == 1 and one["named"] and one["rivals"] == one["others"] == []
    for wanted in ("b.txt", "c.txt", "d.txt", str(folder / "shut" / "c.txt"), str(folder / "open" / ".." / "shut" / "c.txt")):
        assert disk.find(app, wanted, "")["fit"] == []
    for wanted in ("open\\a.txt", "OPEN/a", str(Path(folder.name) / "open" / "a.txt")):  # it may come with its folder
        assert disk.find(app, wanted, "delete a.txt")["fit"] == [str(folder / "open" / "a.txt")]
    for wanted in ("shut\\a.txt", f"{folder.name}\\a.txt", "inside\\a.txt"):
        assert disk.find(app, wanted, "delete a.txt")["fit"] == []


class Shown(Views):
    """File Explorer's windows, and the desktop with what is selected on it; None: it cannot be read."""

    def __init__(self, *shown, desktop=()):
        super().__init__(*shown)
        self.desktop = desktop

    def Windows(self):  # noqa: N802
        every = super().Windows()

        class Every(list):
            def FindWindowSW(_, *_args):  # noqa: N802, N805
                if self.desktop is None:
                    raise AttributeError
                return Views((EXPLORER, Path.home(), *self.desktop)).Windows()[0]
        return Every(every)


@pytest.fixture
def no_bin_on(monkeypatch):
    """Folders of this name are on a drive without a Recycle Bin."""
    room = disk._room
    monkeypatch.setattr(disk, "_room", lambda path: None if "stick" in Path(path).parts else room(path))


@windows
def test_whether_the_bin_takes_what_a_delete_key_deletes(folder, no_bin_on):
    a, b, c = (make(folder / "here" / f"{name}.txt") for name in "abc")
    s = make(folder / "stick" / "s.txt")
    here, stick = (EXPLORER, folder / "here"), (EXPLORER, folder / "stick")
    for shown, desktop, alone, moves in (
            ([(*here, a, b, c)], (), True, True),
            ([(*stick, s)], (), False, False),
            ([(*here, a, b), (*stick, s)], (), False, False),  # which of the two gets the key is not known
            ([(*here, a, b), stick], (), False, False),  # nothing is selected there: the key may delete a folder of the tree
            ([stick], (), False, False),
            ([here], (), True, True),
            ([(EXPLORER, "::{20D04FE0}")], (), None, None),
            ([here], (s,), False, False),
            ([(EXPLORER, "::{search}", a, b)], (), True, None),  # what a search found has its own folder
            ([(EXPLORER, "::{search}", a, s)], (), False, False),
            ([(EXPLORER, folder / "x.zip", folder / "x.zip" / "in.txt")], (), None, None),
            ([(*here, a, b)], ("::{645FF040-5081-101B-9F08-00AA002F954E}",), True, True),  # only its icon
            ([(*here, a)], ("::{20D04FE0}\\phone\\a.jpg",), None, None),
            ([(EXPLORER, "::{645FF040}", "C:\\$Recycle.Bin\\S-1\\$R1.txt")], (), False, False),
            ([(*here, a)], None, None, None)):
        app = Shown(*shown, desktop=desktop)
        assert disk.answer(app, {"do": "keys_bin", "moves": False}, None) == {"bin": alone}
        assert disk.answer(app, {"do": "keys_bin", "moves": True}, None) == {"bin": moves}
    assert all(path.exists() for path in (a, b, c, s))


@windows
def test_the_desktop_of_windows_itself_can_be_read():
    worker = DeleteWorker()
    try:
        assert set(worker.ask({"do": "keys_bin", "moves": False})) == {"bin"}
    finally:
        worker.close()


@windows
def test_a_name_in_two_open_folders_and_a_longer_name_that_was_said_are_told(folder):
    for name in ("x/a.txt", "y/a.txt", "x/old a.txt"):
        make(folder / name)
    app = Views((EXPLORER, folder / "x"), (EXPLORER, folder / "y"), (EXPLORER, folder / "x"))
    assert len(disk.find(app, "a.txt", "")["fit"]) == 2
    one = str(folder / "x" / "a.txt")
    assert disk.find(app, one, "delete a.txt")["rivals"] == [str(folder / "y" / "a.txt")]
    for wanted in ("a.txt", one):
        each = disk.find(app, wanted, "delete a.txt")["each"]
        assert sorted(path for path, *_ in each) == [one, str(folder / "y" / "a.txt")]
        assert all(is_dir is False and within[0][-1] == Path(path).parent.name for path, is_dir, within in each)
    assert disk.find(app, "old a.txt", "delete old a.txt")["each"] == []
    longer = disk.find(app, one, "delete old a.txt")
    assert not longer["named"] and longer["others"] == ["old a.txt"]


@windows
def test_the_other_names_of_the_folders_that_an_item_is_in_are_told(folder, monkeypatch):
    make(folder / "Mine" / "x" / "a.txt")
    paths = {disk.shell.FOLDERID_Downloads: str(folder / "Mine")}  # moved there by the user
    monkeypatch.setattr(disk, "shell", SimpleNamespace(
        FOLDERID_Downloads=disk.shell.FOLDERID_Downloads, SHGetKnownFolderPath=paths.__getitem__,
        SHGetFileInfo=lambda path, *_: (1, (0, 0, 0, "Data (D:)" if len(path) == 3 else f"shown {Path(path).name}", ""))))
    within = disk.find(Views((EXPLORER, folder / "Mine" / "x")), "a.txt", "")["within"]
    assert within[:2] == [["shown x"], ["Downloads", "shown Mine"]] and within[-1] == ["Data"]
    assert disk.find(Views((EXPLORER, folder / "Mine" / "x")), "b.txt", "")["within"] == []


@windows
def test_only_the_one_folder_is_looked_into_for_an_item_of_the_name(folder, monkeypatch):
    path = make(folder / "in" / "a.txt")
    make(folder / "below" / "a.txt")
    look = {"do": "above", "folder": str(folder), "path": str(path), "words": "delete a", "missed": []}
    assert disk.answer(None, look, None) == {"rivals": []}
    make(folder / "a.pdf")
    assert disk.answer(None, look, None) == {"rivals": [str(folder / "a.pdf")]}
    assert disk.answer(None, {**look, "words": "delete a.txt"}, None) == {"rivals": []}
    assert disk.answer(None, {**look, "folder": str(folder / "gone")}, None) == {"rivals": None}
    monkeypatch.setattr(disk, "ABOVE_S", 0.05)
    monkeypatch.setattr(disk, "_listed", lambda _: time.sleep(0.5))
    assert disk.answer(None, look, None) == {"rivals": None}


@windows
def test_windows_tells_the_names_of_the_users_own_folders():
    path = disk.shell.SHGetKnownFolderPath(disk.shell.FOLDERID_Desktop)
    assert "Desktop" in disk._within(path)[0]


@windows
def test_an_item_that_cannot_be_looked_at_still_counts_as_one_of_the_name(folder, monkeypatch):
    make(folder / "x" / "a.txt")
    make(folder / "y" / "a.txt")
    told = disk._told
    monkeypatch.setattr(disk, "_told", lambda each, selected: None if each["folder"].endswith("x") else told(each, selected))
    result = disk.find(Views((EXPLORER, folder / "x"), (EXPLORER, folder / "y")), "a.txt", "")
    assert len(result["items"]) == 1 and len(result["fit"]) == 2


# ---- the process -------------------------------------------------------------------------------------------------

@windows
def test_the_process_deletes_and_ends_when_it_is_closed(folder):
    path = make(folder / "a.txt")
    worker = DeleteWorker()
    try:
        assert worker.ask({"do": "delete", "item": about(path), "for_good": True}) == {"done": disk.FOR_GOOD}
    finally:
        worker.close()
    assert worker._process.returncode == 0 and not path.exists()
    with pytest.raises(Lost):
        worker.ask({"do": "selected"})


@windows
def test_nothing_is_deleted_after_a_stop(folder):
    path = make(folder / "a.txt")
    worker = DeleteWorker()
    try:
        worker.tell("stop")
        result = worker.ask({"do": "delete", "item": about(path), "for_good": True})
    finally:
        worker.close()
    assert result["why"] == disk.STOPPED and path.exists()


async def test_a_pause_and_a_stop_reach_the_process_while_it_deletes():
    said, ended = [], threading.Event()

    def tell(line):
        said.append(line)
        if line == "stop":
            ended.set()
    worker = SimpleNamespace(ask=lambda request, limit: ended.wait(5) and {"done": "none"}, tell=tell)
    words = iter(["go", "hold", "hold", "go", "stop"])
    assert await carried_out(worker, {}, lambda: next(words, "stop")) == {"done": "none"}
    assert said == ["go", "hold", "go", "stop"]  # the first ends a hold of the request before


def test_a_pause_holds_and_a_stop_ends_it():
    word, went = disk.Word(), []
    word.said("hold")
    waiting = threading.Thread(target=lambda: (word.ready(), went.append(1)))
    waiting.start()
    waiting.join(0.05)
    assert waiting.is_alive() and not went
    word.said("go")
    waiting.join(5)
    assert went == [1]
    word.said("stop")
    word.said("go")
    with pytest.raises(disk.Blocked, match=disk.STOPPED):
        word.ready()


def test_a_request_is_one_line_whatever_a_name_holds():
    assert "\n" not in json.dumps({"name": "a\nb"})
