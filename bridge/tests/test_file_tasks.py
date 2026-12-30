"""The benchmark tasks from user reports (qa/live/file_tasks.py): their starting files, and what counts as done on the disk."""

import argparse
import asyncio
import json
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from xml.sax.saxutils import escape

import pytest

from openskydive_bridge import desktop_move, selected_rename, session, windows_folders
from openskydive_bridge.protocol import Command
from tests import release_path  # noqa: F401 - makes qa/live and qa/demo importable
from tests.test_instant import _wait_for
from tests.test_local_answers import Told

import bridge_task
import demo_platform
import file_tasks
import measure_tasks
import run_demo
import speed_profile
import summarize_demo

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
FIRST, *REST = file_tasks.PARAGRAPHS
ADDED = file_tasks.SENTENCE
EAST = [row for row in file_tasks.SALES if row[2] == "华东"]


# ---------------------------------------------------------------- Word

def _paragraph(text: str, style: str, centered: bool) -> str:
    """As Word saves it: the text cut into runs, the style by its id."""
    about = (f'<w:pStyle w:val="{style}"/>' if style else "") + ('<w:jc w:val="center"/>' if centered else "")
    runs = "".join(f'<w:r><w:t xml:space="preserve">{escape(part)}</w:t></w:r>' for part in (text[:3], text[3:]))
    return f"<w:p><w:pPr>{about}</w:pPr>{runs}</w:p>"


def _document(path: Path, *paragraphs: tuple[str, str, bool], style_centers: bool = False) -> Path:
    """A document whose Title style has the id that a Chinese Word gives it."""
    look = '<w:pPr><w:jc w:val="center"/></w:pPr>' if style_centers else ""
    with zipfile.ZipFile(path, "w") as file:
        file.writestr("word/document.xml", f"<w:document {W}><w:body>{''.join(_paragraph(*p) for p in paragraphs)}</w:body></w:document>")
        file.writestr("word/styles.xml", f'<w:styles {W}><w:style w:type="paragraph" w:styleId="a3"><w:name w:val="Title"/>{look}</w:style>'
                                         f'<w:style w:type="paragraph" w:styleId="a4"><w:name w:val="heading 1"/><w:basedOn w:val="a3"/></w:style></w:styles>')
    return path


PLAIN = [(text, "", False) for text in REST]
DONE = [(FIRST, "a3", True), *PLAIN, (ADDED, "", False)]


def test_the_document_starts_with_four_plain_paragraphs_and_nothing_done(tmp_path: Path) -> None:
    path = tmp_path / "start.docx"
    file_tasks.write_document(path)
    problems = file_tasks.document_problems(path)
    assert len(file_tasks.PARAGRAPHS) == 4
    assert [word for problem in problems for word in ("Title", "centered", "sentence") if word in problem] == ["Title", "centered", "sentence"]


def test_a_document_that_word_saved_right_has_no_problem(tmp_path: Path) -> None:
    assert file_tasks.document_problems(_document(tmp_path / "a.docx", *DONE)) == []
    by_style = _document(tmp_path / "b.docx", (FIRST, "a3", False), *DONE[1:], ("", "", False), style_centers=True)
    assert file_tasks.document_problems(by_style) == []


@pytest.mark.parametrize(("wrong", "paragraphs"), [
    ("sentence", [*DONE[:-1], ("", "", False)]),  # what the report found: a new paragraph, and no text in it
    ("sentence", [*DONE[:-2], (REST[-1] + ADDED, "", False)]),
    ("sentence", [*DONE, (ADDED, "", False)]),
    ("sentence", [*DONE[:-1], (ADDED[:-3], "", False)]),
    ("Title", [(FIRST, "", True), *DONE[1:]]),
    ("Title", [(FIRST, "a4", True), *DONE[1:]]),
    ("Title", [(text, "a3", centered) for text, _, centered in DONE]),
    ("centered", [(FIRST, "a3", False), *DONE[1:]]),
    ("centered", [(text, style, True) for text, style, _ in DONE]),
    ("first four", [DONE[0], *DONE[2:]]),
    ("paragraphs 2 to 4", [DONE[0], (REST[0], "a4", False), *DONE[2:]]),
])
def test_a_document_that_is_not_as_asked_names_what_is_wrong(tmp_path: Path, wrong: str, paragraphs: list[tuple[str, str, bool]]) -> None:
    assert any(wrong in problem for problem in file_tasks.document_problems(_document(tmp_path / "a.docx", *paragraphs)))


@pytest.mark.parametrize(("plain", "changed"), [
    ("<w:pPr></w:pPr>", '<w:pPr><w:jc w:val="right"/></w:pPr>'),
    ("<w:r>", "<w:r><w:rPr><w:b/></w:rPr>"),
    ("<w:r>", '<w:r><w:rPr><w:sz w:val="56"/></w:rPr>'),
])
def test_another_paragraph_that_looks_different_is_wrong_and_what_word_adds_is_not(tmp_path: Path, plain: str, changed: str) -> None:
    path, second = _document(tmp_path / "a.docx", *DONE), _paragraph(REST[0], "", False)
    noted = second.replace("<w:r>", '<w:r><w:rPr><w:rFonts w:hint="eastAsia"/><w:b w:val="0"/><w:lang w:eastAsia="zh-CN"/></w:rPr>')
    assert file_tasks.document_problems(_rewritten(path, second, noted)) == []
    problems = file_tasks.document_problems(_rewritten(path, noted, second.replace(plain, changed)))
    assert len(problems) == 1 and "paragraphs 2 to 4" in problems[0]


def _rewritten(path: Path, old: str, new: str) -> Path:
    with zipfile.ZipFile(path) as file:
        parts = {name: file.read(name).decode() for name in file.namelist()}
    assert old in parts["word/document.xml"]
    parts["word/document.xml"] = parts["word/document.xml"].replace(old, new)
    with zipfile.ZipFile(path, "w") as file:
        for name, text in parts.items():
            file.writestr(name, text)
    return path


# ---------------------------------------------------------------- Excel

Row = tuple[str, str, str, int]
HEADER = file_tasks.COLUMNS


def _workbook(path: Path, source: list[Row], hidden: set[int], copied: list[tuple[str | int, ...]], filtering: str) -> Path:
    """As Excel saves it: every text in the shared strings, a filtered row hidden, sheets named by the workbook."""
    texts: list[str] = []

    def cell(value: str | int) -> str:
        if isinstance(value, int):
            return f"<c><v>{value}</v></c>"
        texts.append(value)
        return f'<c t="s"><v>{len(texts) - 1}</v></c>'

    def sheet(rows: list[tuple[str | int, ...]], hide: set[int], rest: str) -> str:
        lines = "".join(f'<row r="{n}" hidden="{int(n in hide)}">{"".join(map(cell, row))}</row>' for n, row in enumerate(rows, 1))
        return f"<worksheet {S}><sheetData>{lines}</sheetData>{rest}</worksheet>"

    with zipfile.ZipFile(path, "w") as file:
        file.writestr("xl/workbook.xml", f'<workbook {S} {R}><sheets><sheet name="{file_tasks.SOURCE}" sheetId="1" r:id="rId8"/>'
                                         f'<sheet name="{file_tasks.TARGET}" sheetId="2" r:id="rId9"/></sheets></workbook>')
        file.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                      '<Relationship Id="rId8" Target="worksheets/sheet1.xml"/><Relationship Id="rId9" Target="/xl/worksheets/sheet2.xml"/></Relationships>')
        file.writestr("xl/worksheets/sheet1.xml", sheet([HEADER, *source], hidden, filtering))
        file.writestr("xl/worksheets/sheet2.xml", sheet(copied, set(), ""))
        file.writestr("xl/sharedStrings.xml", f"<sst {S}>" + "".join(f"<si><r><t>{escape(t[:1])}</t></r><r><t>{escape(t[1:])}</t></r></si>" for t in texts) + "</sst>")
    return path


def _filter(ref: str, column: int, criteria: str) -> str:
    return f'<autoFilter ref="{ref}"><filterColumn colId="{column}">{criteria}</filterColumn></autoFilter>'


EASTERN = '<filters><filter val="华东"/></filters>'
FILTERED = _filter("A1:D41", 2, EASTERN)
OTHERS = {n for n, row in enumerate(file_tasks.SALES, 2) if row[2] != "华东"}


def test_the_workbook_starts_with_forty_rows_seven_of_them_in_the_region_and_nothing_done(tmp_path: Path) -> None:
    path = tmp_path / "start.xlsx"
    file_tasks.write_workbook(path)
    assert (len(file_tasks.SALES), len(EAST), len(set(file_tasks.SALES))) == (40, 7, 40)
    problems = file_tasks.workbook_problems(path)
    assert len(problems) == 2 and "filter" in problems[0] and "0 of 7" in problems[1]
    with zipfile.ZipFile(path) as file:  # the filter buttons are there at the start, in Excel by the sheet and in LibreOffice by the name
        assert '<autoFilter ref="A1:D41"/>' in file.read("xl/worksheets/sheet1.xml").decode()
        assert ">销售!$A$1:$D$41<" in file.read("xl/workbook.xml").decode()


@pytest.mark.parametrize("copied", [[HEADER, *EAST], EAST])
@pytest.mark.parametrize("filtering", [
    FILTERED,
    _filter("$C$1:$C$41", 0, EASTERN),  # a filter put on that column alone
    # Text Filters in the same menu: Equals, Contains, Begins With, Does Not Contain (two of them), and Greater Than, an order only Excel knows.
    _filter("A1:D41", 2, '<customFilters><customFilter val="华东"/></customFilters>'),
    _filter("A1:D41", 2, '<customFilters><customFilter val="*华东*"/></customFilters>'),
    _filter("A1:D41", 2, '<customFilters and="1"><customFilter val="华*"/><customFilter val="*东"/></customFilters>'),
    _filter("A1:D41", 2, '<customFilters and="1"><customFilter operator="notEqual" val="*南*"/><customFilter operator="notEqual" val="*北*"/></customFilters>'),
    _filter("A1:D41", 2, '<customFilters><customFilter operator="greaterThan" val="华北"/></customFilters>'),
])
def test_a_workbook_that_excel_saved_right_has_no_problem(tmp_path: Path, copied: list[tuple[str | int, ...]], filtering: str) -> None:
    assert file_tasks.workbook_problems(_workbook(tmp_path / "a.xlsx", file_tasks.SALES, OTHERS, copied, filtering)) == []


@pytest.mark.parametrize("filtering", [
    "",  # the other rows were hidden by hand
    '<autoFilter ref="A1:D41"/>',
    _filter("A1:D41", 1, EASTERN),
    _filter("A1:D41", 2, '<filters><filter val="华东"/><filter val="华南"/></filters>'),
    _filter("A1:D41", 2, '<customFilters><customFilter operator="notEqual" val="华东"/></customFilters>'),
    _filter("A1:D41", 2, '<customFilters><customFilter val="*华*"/></customFilters>'),
    _filter("A1:D41", 2, ""),
    FILTERED.replace("<filterColumn", '<filterColumn colId="1"><filters><filter val="键盘"/></filters></filterColumn><filterColumn', 1),
])
def test_rows_that_are_hidden_without_a_filter_for_the_region_are_wrong(tmp_path: Path, filtering: str) -> None:
    problems = file_tasks.workbook_problems(_workbook(tmp_path / "a.xlsx", file_tasks.SALES, OTHERS, [HEADER, *EAST], filtering))
    assert len(problems) == 1 and "filter menu" in problems[0]


@pytest.mark.parametrize(("wrong", "source", "hidden", "copied"), [
    ("6 of 7", file_tasks.SALES, OTHERS, [HEADER, *EAST[:-1]]),
    ("not belong", file_tasks.SALES, OTHERS, [HEADER, *file_tasks.SALES]),
    ("not belong", file_tasks.SALES, OTHERS, [HEADER, *EAST, EAST[0]]),
    ("6 of 7", file_tasks.SALES, OTHERS, [HEADER, *EAST[:-1], (*EAST[-1][:3], EAST[-1][3] + 1)]),
    ("filter", file_tasks.SALES, set(), [HEADER, *EAST]),
    ("filter", file_tasks.SALES, OTHERS - {min(OTHERS)}, [HEADER, *EAST]),
    ("changed", EAST, set(), [HEADER, *EAST]),
])
def test_a_workbook_that_is_not_as_asked_names_what_is_wrong(
        tmp_path: Path, wrong: str, source: list[Row], hidden: set[int], copied: list[tuple[str | int, ...]]) -> None:
    assert any(wrong in problem for problem in file_tasks.workbook_problems(_workbook(tmp_path / "a.xlsx", source, hidden, copied, FILTERED)))


@pytest.mark.parametrize("problems", [file_tasks.document_problems, file_tasks.workbook_problems])
def test_a_file_that_is_gone_or_broken_is_wrong(tmp_path: Path, problems: Callable[[Path], list[str]]) -> None:
    broken = tmp_path / "broken"
    broken.write_bytes(b"not a zip")
    assert "cannot be read" in problems(broken)[0] and "cannot be read" in problems(tmp_path / "gone")[0]


# ---------------------------------------------------------------- files on the Desktop

@pytest.fixture
def desktop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "Desktop"
    folder.mkdir()
    (folder / "mine.txt").write_text("mine", encoding="utf-8")
    monkeypatch.setattr(file_tasks, "desktop", lambda: folder)
    monkeypatch.setattr(file_tasks, "folder_windows", lambda: frozenset())
    monkeypatch.setattr(file_tasks, "close_folder_windows", lambda before: None)
    monkeypatch.setattr(file_tasks, "no_file_manager", lambda: None)
    return folder


def _move(desktop: Path, folder: str, names: tuple[str, ...]) -> None:
    (desktop / folder).mkdir()
    for name in names:
        (desktop / name).rename(desktop / folder / name)


NAMES = tuple(file_tasks.FILES)


def _copy_all(desktop: Path) -> None:
    (desktop / file_tasks.FOLDER).mkdir()
    for name, data in file_tasks.FILES.items():
        (desktop / file_tasks.FOLDER / name).write_bytes(data)


def _one_more(desktop: Path) -> None:
    _move(desktop, file_tasks.FOLDER, NAMES)
    (desktop / file_tasks.FOLDER / "more.txt").write_text("more", encoding="utf-8")


def _emptied(desktop: Path) -> None:
    _move(desktop, file_tasks.FOLDER, NAMES)
    (desktop / file_tasks.FOLDER / NAMES[0]).write_bytes(b"")


@pytest.mark.parametrize("task", ["move-files", "move-files-model"])
def test_three_files_in_the_new_folder_are_right_and_the_desktop_is_left_as_it_was(desktop: Path, tmp_path: Path, task: str) -> None:
    work = file_tasks.start(task, tmp_path)
    assert work.ready and all((desktop / name).read_bytes() == data for name, data in file_tasks.FILES.items())
    _move(desktop, file_tasks.FOLDER, NAMES)
    (desktop / file_tasks.FOLDER / "desktop.ini").write_text("", encoding="utf-8")  # Explorer's own
    result = work.finish()
    assert result["problems"] == [] and result["left"] == []
    assert [path.name for path in desktop.iterdir()] == ["mine.txt"]


@pytest.mark.parametrize(("wrong", "act"), [
    ("no folder", lambda desktop: None),
    ("no folder", lambda desktop: _move(desktop, "New folder", NAMES)),
    ("is missing", lambda desktop: _move(desktop, file_tasks.FOLDER, NAMES[:2])),
    ("still on the Desktop", _copy_all),
    ("does not belong", _one_more),
    ("changed", _emptied),
])
def test_files_that_are_not_where_they_were_asked_to_be_are_named(
        desktop: Path, tmp_path: Path, wrong: str, act: Callable[[Path], None]) -> None:
    work = file_tasks.start("move-files", tmp_path)
    act(desktop)
    problems = work.finish()["problems"]
    assert isinstance(problems, list) and any(wrong in problem for problem in problems)


def _names(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.iterdir())


def test_a_folder_that_appears_during_the_run_is_not_the_runs(desktop: Path, tmp_path: Path) -> None:
    """The person's, or one that a sync brought from another computer; and one that the agent named otherwise than asked."""
    work = file_tasks.start("move-files", tmp_path)
    (desktop / "New project").mkdir()
    (desktop / "later.txt").write_text("later", encoding="utf-8")
    _move(desktop, "New folder", NAMES)
    assert work.finish()["left"] == ["New folder", "New project", "later.txt"]
    assert _names(desktop) == ["New folder", "New project", "later.txt", "mine.txt"] and _names(desktop / "New folder") == []


@pytest.mark.parametrize("place", ["Desktop", "Elsewhere"])
def test_a_folder_of_the_person_that_the_agent_renamed_stays(desktop: Path, tmp_path: Path, place: str) -> None:
    photos = tmp_path / place / "Photos"
    photos.mkdir(parents=True)
    time.sleep(0.05)  # a file system's clock may stand still for some milliseconds
    work = file_tasks.start("move-files", tmp_path)
    photos.rename(desktop / file_tasks.FOLDER)
    for name in NAMES:
        (desktop / name).rename(desktop / file_tasks.FOLDER / name)
    result = work.finish()
    left = result["left"]
    assert result["problems"] == [] and isinstance(left, list) and file_tasks.FOLDER in left
    assert any("Photos" in name for name in left) == (place == "Desktop")
    assert _names(desktop) == ["mine.txt", file_tasks.FOLDER] and _names(desktop / file_tasks.FOLDER) == []


def test_the_files_are_taken_out_of_a_folder_that_was_there_before(desktop: Path, tmp_path: Path) -> None:
    (desktop / "Projects").mkdir()
    (desktop / "Projects/plan.txt").write_text("plan", encoding="utf-8")
    (desktop / "Old").mkdir()
    (desktop / "Old" / NAMES[0]).write_bytes(file_tasks.FILES[NAMES[0]])  # the person's own, from another day
    time.sleep(0.05)
    work = file_tasks.start("move-files", tmp_path)
    for name in NAMES:
        (desktop / name).rename(desktop / "Projects" / name)
    assert work.finish()["left"] == []
    assert _names(desktop / "Projects") == ["plan.txt"] and _names(desktop / "Old") == [NAMES[0]]


def test_a_changed_file_in_a_folder_that_was_there_before_stays_and_is_named(desktop: Path, tmp_path: Path) -> None:
    (desktop / "Projects").mkdir()
    work = file_tasks.start("move-files", tmp_path)
    (desktop / NAMES[0]).rename(desktop / "Projects" / NAMES[0])
    (desktop / "Projects" / NAMES[0]).write_text("written by somebody", encoding="utf-8")
    assert work.finish()["left"] == [f"Projects/{NAMES[0]}"]
    assert _names(desktop) == ["Projects", "mine.txt"] and _names(desktop / "Projects") == [NAMES[0]]


def test_a_file_that_is_nowhere_on_the_desktop_is_named(desktop: Path, tmp_path: Path) -> None:
    work = file_tasks.start("move-files", tmp_path)
    (desktop / NAMES[1]).rename(tmp_path / NAMES[1])
    left = work.finish()["left"]
    assert isinstance(left, list) and len(left) == 1 and NAMES[1] in left[0] and "not found" in left[0]
    assert _names(desktop) == ["mine.txt"] and (tmp_path / NAMES[1]).exists()


def test_copies_in_the_new_folder_are_removed_with_it(desktop: Path, tmp_path: Path) -> None:
    work = file_tasks.start("move-files", tmp_path)
    _copy_all(desktop)
    assert work.finish()["left"] == [] and _names(desktop) == ["mine.txt"]


def test_a_folder_in_the_place_of_a_file_is_a_wrong_result(desktop: Path, tmp_path: Path) -> None:
    work = file_tasks.start("move-files", tmp_path)
    _move(desktop, file_tasks.FOLDER, NAMES[1:])
    (desktop / file_tasks.FOLDER / NAMES[0]).mkdir()
    result = work.finish()
    problems = result["problems"]
    assert isinstance(problems, list) and any("not a file" in problem for problem in problems)
    assert result["left"] == [file_tasks.FOLDER] and _names(desktop / file_tasks.FOLDER) == [NAMES[0]]


def test_set_up_that_fails_takes_back_what_it_wrote(desktop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(file_tasks.FILES, "no such folder/x.txt", b"x")
    with pytest.raises(RuntimeError):
        file_tasks.start("move-files", tmp_path)
    assert _names(desktop) == ["mine.txt"]


def test_a_file_that_appears_while_the_task_is_set_up_is_not_replaced(desktop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def meanwhile() -> frozenset[int]:
        (desktop / NAMES[2]).write_text("yours", encoding="utf-8")
        return frozenset()

    monkeypatch.setattr(file_tasks, "folder_windows", meanwhile)
    with pytest.raises(RuntimeError):
        file_tasks.start("move-files", tmp_path)
    assert _names(desktop) == ["mine.txt", NAMES[2]] and (desktop / NAMES[2]).read_text(encoding="utf-8") == "yours"


def test_a_computer_without_a_desktop_folder_skips_the_task(desktop: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(file_tasks, "desktop", lambda: desktop / "gone")
    assert "no Desktop folder" in (file_tasks.unavailable("move-files") or "")

    def unknown() -> Path:
        raise OSError("Windows does not say")

    monkeypatch.setattr(file_tasks, "desktop", unknown)
    assert "Windows does not say" in (file_tasks.unavailable("move-files") or "")


def test_a_private_display_shows_no_desktop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEMO_PRIVATE_XVFB", "1")
    assert "private display" in (file_tasks.no_file_manager() or "")


def test_what_the_task_did_not_make_is_left_on_the_desktop_and_named(desktop: Path, tmp_path: Path) -> None:
    work = file_tasks.start("move-files", tmp_path)
    _one_more(desktop)
    (desktop / file_tasks.FOLDER / NAMES[0]).write_text("written by somebody", encoding="utf-8")
    assert work.finish()["left"] == [file_tasks.FOLDER]
    assert sorted(path.name for path in (desktop / file_tasks.FOLDER).iterdir()) == ["more.txt", NAMES[0]]
    assert (desktop / "mine.txt").read_text(encoding="utf-8") == "mine"


def test_a_file_that_another_app_holds_open_is_named_and_the_run_still_counts(
        desktop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    unlink = Path.unlink

    def held(path: Path, missing_ok: bool = False) -> None:
        if path.name == NAMES[2]:
            raise PermissionError(13, "used by another process")
        unlink(path, missing_ok)

    monkeypatch.setattr(Path, "unlink", held)
    work = file_tasks.start("move-files", tmp_path)
    _move(desktop, file_tasks.FOLDER, NAMES)
    result = work.finish()
    assert result["problems"] == [] and result["left"] == [file_tasks.FOLDER]
    assert "used by another process" in capsys.readouterr().err
    assert [path.name for path in (desktop / file_tasks.FOLDER).iterdir()] == [NAMES[2]]


@pytest.mark.parametrize("name", [NAMES[1], file_tasks.FOLDER])
def test_a_name_already_on_the_desktop_skips_the_task_and_is_not_touched(desktop: Path, name: str) -> None:
    assert file_tasks.unavailable("move-files") is None
    (desktop / name).write_text("yours", encoding="utf-8")
    assert name in (file_tasks.unavailable("move-files") or "")
    assert (desktop / name).read_text(encoding="utf-8") == "yours"


def test_one_item_has_the_words_of_the_report_and_the_other_leaves_the_move_to_the_model() -> None:
    assert file_tasks.TASKS["move-files"] == ("On the Desktop, create a folder 演示归档_20261229 and move these three files into it: "
                                              "演示_会议记录.txt, 演示_截图.png, 演示_数据.csv.")
    assert desktop_move.parse(file_tasks.TASKS["move-files"]) == (file_tasks.FOLDER, list(NAMES))
    assert desktop_move.parse(file_tasks.TASKS["move-files-model"]) is None  # once it is, that item needs other words


def test_a_move_that_openskydive_does_itself_is_right_and_leaves_the_desktop_as_it_was(
        desktop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(windows_folders, "known_folder", lambda *_: desktop)
    monkeypatch.setattr(session, "PLATFORM", "win32")
    if sys.platform != "win32":
        monkeypatch.setattr(selected_rename, "move", lambda item, target, original, allowed: allowed() and item.rename(target) == target)
    moved: list[list[str]] = []

    async def openskydive() -> None:
        trial = Told()
        try:
            await trial.session.handle(Command("start", {"task": "t", "text": file_tasks.TASKS["move-files"], "mode": "act"}))
            asked = await _wait_for(trial._events, "confirm")
            await trial.session.handle(Command("answer", bridge_task.answer_for({"type": "confirm", **asked.fields}, "allow", "t")))
            await _wait_for(trial._events, "done")
            assert not trial.planner.queries and not trial.desktop.calls
            moved.append(_names(desktop / file_tasks.FOLDER))
        finally:
            await trial.session.close()

    record, _ = _once(tmp_path, monkeypatch, "move-files", 1, lambda: asyncio.run(openskydive()))
    assert record["ok"] and moved == [sorted(NAMES)]
    assert record["oracle"]["left"] == [] and _names(desktop) == ["mine.txt"]


# ---------------------------------------------------------------- which app, and none

@pytest.fixture
def office(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty Program Files of a Windows computer."""
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delenv("DEMO_OFFICE", raising=False)
    for name in ("ProgramFiles", "ProgramFiles(x86)"):
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setattr(file_tasks, "running", lambda image: False)
    monkeypatch.setattr(file_tasks, "recovery_waits", lambda name: False)
    return tmp_path / "ProgramFiles/Microsoft Office/root/Office16"


@pytest.mark.parametrize(("task", "program", "name"), [("word", "WINWORD.EXE", "Microsoft Word"), ("excel-filter", "EXCEL.EXE", "Microsoft Excel")])
def test_a_computer_without_office_skips_the_task_and_says_how_to_run_it(
        office: Path, monkeypatch: pytest.MonkeyPatch, task: str, program: str, name: str) -> None:
    why = run_demo.control_skip(run_demo.ITEMS[task], bridge_task) or ""
    assert name in why and "DEMO_OFFICE" in why
    office.mkdir(parents=True)
    (office / program).touch()
    assert run_demo.control_skip(run_demo.ITEMS[task], bridge_task) is None
    monkeypatch.setattr(file_tasks, "recovery_waits", lambda app: app == name)
    assert "recovered file" in (run_demo.control_skip(run_demo.ITEMS[task], bridge_task) or "")
    monkeypatch.setattr(file_tasks, "running", lambda image: image == program)
    assert "is running" in (run_demo.control_skip(run_demo.ITEMS[task], bridge_task) or "")


def test_libreoffice_stands_in_only_when_it_is_named(office: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEMO_OFFICE", str(tmp_path / "soffice"))
    assert "names no program" in (file_tasks.unavailable("word") or "")
    (tmp_path / "soffice").touch()
    assert file_tasks.unavailable("word") is None and file_tasks.unavailable("excel-filter") is None


@pytest.mark.parametrize("answer", [subprocess.TimeoutExpired(["powershell", "-Command", "$app.Quit()"], 60), subprocess.CompletedProcess("powershell", 1, "", "other files are open in it")])
def test_an_office_that_does_not_close_is_left_open_and_said_so(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], answer: Exception | subprocess.CompletedProcess[str]) -> None:
    def run(*_: object, **__: object) -> subprocess.CompletedProcess[str]:
        if isinstance(answer, Exception):
            raise answer
        return answer

    with subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE) as office_process:
        monkeypatch.setattr(file_tasks.subprocess, "run", run)
        assert not file_tasks.close_file(file_tasks.App("Microsoft Word", Path("WINWORD.EXE"), "WINWORD.EXE"), tmp_path / "a.docx", office_process)
        said = capsys.readouterr().err
        assert office_process.poll() is None and "Close it by hand" in said and str(tmp_path) in said
        assert ("no answer in 60 s" if isinstance(answer, Exception) else "other files are open") in said and "$" not in said and said.count("\n") == 1


_BOOK = """[pscustomobject]@{{Path = '{folder}'; Saved = ${saved}; Windows = @([pscustomobject]@{{Visible = ${shown}}})}}"""
_APP = """$app = [pscustomobject]@{{Name = 'Microsoft {name}'; Path = 'C:\\Office16'; StartupPath = 'C:\\Me\\XLSTART'; AltStartupPath = '';
  Workbooks = @({books}); Documents = @({documents}); ProtectedViewWindows = [pscustomobject]@{{Count = {protected}}}}}
$app | Add-Member -MemberType ScriptMethod -Name Quit -Value {{ [Console]::Out.WriteLine('quit') }}
"""


def _quits(name: str, books: list[str], documents: list[str], protected: int) -> bool:
    script = _APP.format(name=name, books=", ".join(books), documents=", ".join(documents), protected=protected) + file_tasks.QUIT
    ran = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True, errors="replace", timeout=60)
    assert ran.returncode == 0 or "other files are open" in ran.stderr, ran.stderr
    return "quit" in ran.stdout


def _book(folder: str, saved: str, shown: str) -> str:
    return _BOOK.format(folder=folder, saved=saved, shown=shown)


@pytest.mark.skipif(shutil.which("powershell") is None, reason="Windows PowerShell closes Office")
@pytest.mark.parametrize(("quits", "name", "books", "documents", "protected"), [
    (True, "Excel", [], [], 0),
    (True, "Excel", [_book(r"C:\Me\XLSTART", "true", "false")], [], 0),  # PERSONAL.XLSB, which opens hidden with Excel
    (True, "Excel", [_book(r"c:\office16\xlstart", "true", "false")], [], 0),
    (False, "Excel", [_book(r"C:\Me\XLSTART", "false", "false")], [], 0),  # a macro recorded into it and not saved
    (False, "Excel", [_book(r"C:\Me\XLSTART", "true", "true")], [], 0),
    (False, "Excel", [_book(r"C:\Me", "true", "false")], [], 0),  # a workbook that the person hid
    (False, "Excel", [_book("", "true", "false")], [], 0),
    (False, "Excel", [_book(r"C:\Me", "true", "true")], [], 0),
    (False, "Excel", [_book(r"C:\Me\XLSTART", "true", "false"), _book(r"C:\Me", "true", "true")], [], 0),
    (False, "Excel", [], [], 1),  # a file from the internet, which is in no list of workbooks
    (True, "Word", [], [], 0),
    (False, "Word", [], ["1"], 0),
    (False, "Word", [], [], 1),
])
def test_office_is_quit_only_when_no_file_of_the_person_is_open(quits: bool, name: str, books: list[str], documents: list[str], protected: int) -> None:
    assert _quits(name, books, documents, protected) == quits


# ---------------------------------------------------------------- a whole run, with a scripted agent and app

class _Agent:
    """Stands where the bridge does: does its work on the disk when the task starts, then says that it is done."""

    def __init__(self, logs: Path, act: Callable[[], object]) -> None:
        self.q: queue.Queue[tuple[float, str]] = queue.Queue()
        self.logs, self.act = logs, act
        self.asked: list[str] = []
        self.closed = False

    def close(self) -> None:
        self.closed = True

    def send(self, message: dict[str, str]) -> None:
        if message["type"] == "start":
            self.asked.append(message["text"])
            self.act()
            for event in ({"type": "step", "n": 1, "title": "Work"}, {"type": "done", "summary": "Done", "steps": 1}):
                self.q.put((time.time(), json.dumps({**event, "task": message["task"]})))


def _once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, item: str, number: int, act: Callable[[], object]) -> tuple[dict, _Agent]:
    """One run of run_demo.py's worker for a control, written to runs.jsonl as the worker does."""
    monkeypatch.setattr(bridge_task, "windows", lambda *owners: {})
    (tmp_path / "logs").mkdir(exist_ok=True)
    agent = _Agent(tmp_path / "logs", act)
    spec = run_demo.ITEMS[item]
    record = bridge_task.run_once(agent, spec["control"], number, tmp_path, f"jiuwen-{item}", str(tmp_path), spec["timeout"])
    record.update(item=item, agent="jiuwen", label=f"jiuwen-{item}", run=number, cold=number == 0, seed=1, role=spec["role"], model="m")
    run_demo.append(tmp_path, record)
    return record, agent


def test_a_run_is_right_by_the_disk_and_not_by_what_the_agent_says(desktop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    right, agent = _once(tmp_path, monkeypatch, "move-files", 1, lambda: _move(desktop, file_tasks.FOLDER, NAMES))
    wrong, _ = _once(tmp_path, monkeypatch, "move-files", 2, lambda: None)
    assert file_tasks.FOLDER in agent.asked[0] and all(name in agent.asked[0] for name in NAMES)
    assert (right["ok"], right["valid"], right["ending"]) == (True, True, "done")
    assert (wrong["ok"], wrong["valid"], wrong["ending"]) == (False, True, "done") and wrong["oracle"]["problems"]

    skipped = {"item": "word", "agent": "jiuwen", "run": 0, "cold": True, "seed": 1, "role": "report", "model": "m", "skipped": "no Word", "ok": None, "valid": False}
    run_demo.append(tmp_path, skipped)
    shown = speed_profile.recorded(tmp_path)
    assert [(run.item, run.run, run.ok) for run in shown] == [("move-files", 1, True), ("move-files", 2, False)]
    assert "move-files" in speed_profile.page({"now": shown})
    counted = {row["item"]: row for row in measure_tasks.read(tmp_path)}
    assert (counted["move-files"]["verified"], counted["move-files"]["false_done"], counted["word"]["verified"]) == (1, 1, 0)
    summarize_demo.summarize(tmp_path)
    report = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert "### move-files" in report and "skipped: no Word" in report
    assert "the check: there is no folder" in report and "): None" not in report


def test_a_picture_that_comes_with_a_question_is_not_written_to_the_record(desktop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Asking(_AGENT):
        def send(self, message: dict[str, str]) -> None:
            if message["type"] == "start":
                self.q.put((time.time(), json.dumps({"type": "confirm", "id": "c1", "question": "Click it?", "preview": "data:image/png;base64,AAAA"})))
            super().send(message)

    monkeypatch.setattr(sys.modules[__name__], "_Agent", Asking)
    record, _ = _once(tmp_path, monkeypatch, "move-files", 1, lambda: None)
    written = next(tmp_path.glob("*.events.jsonl")).read_text(encoding="utf-8")
    assert record["asked"] == 1 and "Click it?" in written and "data:image" not in written


def test_a_skipped_run_does_not_hide_the_runs_that_were_made(tmp_path: Path) -> None:
    common = {"item": "word", "agent": "jiuwen", "seed": 1, "role": "report", "model": "m"}
    made = {**common, "valid": True, "page": None, "oracle_ok": True, "asked": 0, "profile": {"brain_calls": 5}}
    for record in ({**made, "run": 0, "cold": True, "ok": True, "ending": "done", "wall_s": 100.0},
                   {**made, "run": 1, "cold": False, "ok": False, "ending": "timeout", "wall_s": 360.0},
                   {**common, "run": 2, "cold": False, "ok": None, "valid": False, "skipped": "Microsoft Word is running"}):
        run_demo.append(tmp_path, record)
    summary = summarize_demo.summarize(tmp_path)
    report = (tmp_path / "summary.md").read_text(encoding="utf-8")
    row = next(line for line in report.splitlines() if line.startswith("| jiuwen | 2/3"))
    assert "50%" in row and "360" in row
    assert "jiuwen run 2: Microsoft Word is running" in report
    assert summary["configs"][0]["skipped"] is None and "| jiuwen | " + tmp_path.name in report  # its line among the configurations
    counted = {row["cold"]: row for row in measure_tasks.read(tmp_path)}
    assert counted[False]["calls"] == 5


def test_the_report_says_in_english_how_the_agent_ended_and_what_the_check_found(tmp_path: Path) -> None:
    common = {"item": "word", "agent": "jiuwen", "run": 0, "cold": True, "seed": 12, "role": "report", "model": "m", "ok": False, "valid": True}
    run_demo.append(tmp_path, {**common, "ending": "failed", "wall_s": 242.0, "oracle_ok": False, "asked": 1, "oracle": {"problems": ["the sentence is missing"]},
                               "end_event": {"type": "failed", "reason": "Max iterations reached"}})
    run_demo.append(tmp_path, {**common, "item": "calc", "role": "control", "ending": "done", "wall_s": 9.0, "oracle_ok": False, "asked": 0,
                               "oracle": {"display": "0"}, "end_event": {"type": "done", "summary": "Done"}})
    (tmp_path / "meta.json").write_text(json.dumps({"agents": ["jiuwen"], "seeds": "12", "runs": 0, "commit": "a" * 40}), encoding="utf-8")
    summarize_demo.summarize(tmp_path)
    report = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert "jiuwen run 0 (seed 12, ended failed): the agent: Max iterations reached; the check: the sentence is missing" in report
    assert "jiuwen run 0 (seed 12, ended done): the check: the app is not in the goal state" in report
    fixed = [*summarize_demo.ROLES.values(), *summarize_demo.NARRATION.values(), run_demo.EXPORT_NOTE, *(preset["informal"] for preset in run_demo.PRESETS.values()),
             *(head for columns in summarize_demo.EXTRA_COLS.values() for _, head, _ in columns)]
    assert not [text for text in (report, *fixed) if re.search("[\u3000-\u9fff\uff00-\uffef]", text)]


def test_the_tasks_on_the_real_desktop_run_only_when_they_are_named() -> None:
    reported = {item for item, spec in run_demo.ITEMS.items() if spec["role"] == "report"}
    assert reported == set(file_tasks.TASKS)
    for named in (run_demo.DEFAULTS["items"], *(preset["items"] for preset in run_demo.PRESETS.values())):
        assert not reported & set(named.split(","))


# ---------------------------------------------------------------- a run that is cut short

@pytest.mark.parametrize("error", [BrokenPipeError(), KeyboardInterrupt()])
def test_a_run_that_breaks_off_stops_the_agent_and_puts_the_desktop_back(
        desktop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: BaseException) -> None:
    def act() -> None:
        _move(desktop, file_tasks.FOLDER, NAMES[:1])
        raise error

    seen: list[bool] = []
    monkeypatch.setattr(file_tasks, "close_folder_windows", lambda before: seen.append(agents[0].closed))
    agents: list[_Agent] = []
    monkeypatch.setattr(sys.modules[__name__], "_Agent", lambda logs, act: agents.append(_AGENT(logs, act)) or agents[0])
    with pytest.raises(type(error)):
        _once(tmp_path, monkeypatch, "move-files", 1, act)
    assert _names(desktop) == ["mine.txt"] and seen == [True]


_AGENT = _Agent


def test_an_error_after_the_check_closes_the_office_app_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    did = _scripted_office(monkeypatch)

    def broken(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(bridge_task.run_profile, "save", broken)
    with pytest.raises(OSError, match="disk full"):
        _once(tmp_path, monkeypatch, "word", 1, lambda: None)
    assert [name for name, _ in did] == ["open", "close"]


def test_a_broken_office_run_closes_the_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    did = _scripted_office(monkeypatch)

    def act() -> None:
        raise BrokenPipeError

    with pytest.raises(BrokenPipeError):
        _once(tmp_path, monkeypatch, "word", 1, act)
    assert [name for name, _ in did] == ["open", "close"]


def test_an_office_app_is_closed_when_the_wait_for_it_is_cut_short(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    closed: list[Path] = []

    def interrupted(seconds: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(file_tasks, "close_file", lambda app, path, process: closed.append(path) or True)
    monkeypatch.setattr(file_tasks.time, "sleep", interrupted)
    with pytest.raises(KeyboardInterrupt):
        file_tasks.open_file(file_tasks.App("Test Office", Path(sys.executable), "TEST.EXE"), tmp_path / "a.docx")
    assert closed == [tmp_path / "a.docx"]


@pytest.fixture
def opening(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """An office app that has its file open on Windows; returns the files that it was asked to close."""
    closed: list[Path] = []
    (tmp_path / "~$lock.docx").touch()
    wait = time.sleep
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(file_tasks.time, "sleep", lambda seconds: wait(min(seconds, 0.02)))
    monkeypatch.setattr(file_tasks, "CLICK_S", 0.5)
    monkeypatch.setattr(file_tasks, "close_file", lambda app, path, process: closed.append(path) or True)
    return closed


def _open(tmp_path: Path) -> bool:
    return file_tasks.open_file(file_tasks.App("Microsoft Word", Path(sys.executable), "WINWORD.EXE"), tmp_path / file_tasks.DOCUMENT)[1]


def test_an_office_run_starts_when_the_person_has_clicked_its_window_and_let_go(
        opening: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    titles, idle = iter(["Orca", "Orca", "演示_总结.docx - Word", "演示_总结.docx - Word"]), iter([0.1, 5.0])
    monkeypatch.setattr(file_tasks, "front_title", lambda: next(titles))
    monkeypatch.setattr(file_tasks, "idle_s", lambda: next(idle))
    assert _open(tmp_path) and opening == []
    asked = capsys.readouterr().out
    assert asked.count(f"Click the window of {file_tasks.DOCUMENT}") == 1 and "Microsoft Word" in asked and next(titles, None) is None


def test_an_office_window_that_is_in_front_already_needs_no_click(
        opening: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(file_tasks, "front_title", lambda: "演示_总结  -  Compatibility Mode - Word")  # with file name endings hidden
    monkeypatch.setattr(file_tasks, "idle_s", lambda: 60.0)
    assert _open(tmp_path) and opening == [] and capsys.readouterr().out == ""


def test_an_office_window_that_stays_behind_skips_the_run_and_closes_the_app(
        opening: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(file_tasks, "front_title", lambda: "Orca")
    monkeypatch.setattr(file_tasks, "idle_s", lambda: 60.0)
    with pytest.raises(file_tasks.CannotStart, match="not in front"):
        _open(tmp_path)
    assert opening == [tmp_path / file_tasks.DOCUMENT]


def test_at_the_time_limit_the_desktop_is_put_back_after_the_agent_has_stopped(
        desktop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Slow(_AGENT):
        def send(self, message: dict[str, str]) -> None:
            if message["type"] == "stop":
                late.append(threading.Timer(2.0, self.last_step, [message["task"]]))
                late[0].start()

        def last_step(self, task: str) -> None:
            _move(desktop, file_tasks.FOLDER, NAMES)
            self.q.put((time.time(), json.dumps({"type": "stopped", "task": task})))

    late: list[threading.Timer] = []
    monkeypatch.setattr(bridge_task, "windows", lambda *owners: {})
    (tmp_path / "logs").mkdir()
    record = bridge_task.run_once(Slow(tmp_path / "logs", lambda: None), "move-files", 1, tmp_path, "x", str(tmp_path), 0.2)
    late[0].join()
    assert record["ending"] == "timeout" and not record["ok"]
    assert record["oracle"]["left"] == [] and _names(desktop) == ["mine.txt"]


_STOPPED_BY_PERSON = """
import os, queue, signal, sys, threading, time
from pathlib import Path
sys.path[:0] = [r"{live}", r"{demo}"]
import bridge_task, file_tasks, run_demo
if sys.platform == "win32":
    import ctypes
    ctypes.windll.kernel32.SetConsoleCtrlHandler(None, False)  # a test run in the background hands down "ignore Ctrl+C"
if sys.argv[1:] == ["worker"]:
    place = Path(r"{desktop}")
    file_tasks.desktop, file_tasks.no_file_manager = lambda: place, lambda: None
    pressed = []
    def ctrl_c():
        pressed.append(time.monotonic())
        if sys.platform == "win32":
            ctypes.windll.kernel32.GenerateConsoleCtrlEvent(0, 0)  # for this console, which the test made
        else:
            os.killpg(0, signal.SIGINT)
    def close_windows(before):
        print("put back", "at once" if time.monotonic() - pressed[0] < 10 else "only when the time was up", file=sys.stderr, flush=True)
        threading.Timer(1.0, ctrl_c).start()  # the person presses it again
        helper = file_tasks.run_whole([sys.executable, "-c", "import time; time.sleep(2); print('not cut short')"], dict(os.environ))
        print("helper:", helper.stdout.strip(), file=sys.stderr, flush=True)
    file_tasks.folder_windows, file_tasks.close_folder_windows = frozenset, close_windows
    bridge_task.windows = lambda *owners: {{}}
    class Agent:
        q, logs = queue.Queue(), Path(r"{logs}")
        def send(self, message):
            if message["type"] == "start":
                threading.Timer(1.5, ctrl_c).start()  # while the worker waits for an agent that says nothing
        def close(self):
            pass
    bridge_task.run_once(Agent(), "move-files", 1, Path(r"{logs}"), "x", r"{logs}", 30)
else:
    try:
        run_demo.run_worker([sys.executable, "-X", "utf8", __file__, "worker"], Path.cwd(), dict(os.environ))
    finally:
        print("when the suite ends:", os.listdir(r"{desktop}"))
"""


def test_ctrl_c_pressed_twice_is_answered_at_once_and_the_desktop_is_put_back(desktop: Path, tmp_path: Path) -> None:
    script = tmp_path / "stopped.py"
    script.write_text(_STOPPED_BY_PERSON.format(live=Path(file_tasks.__file__).parent, demo=Path(run_demo.__file__).parent, desktop=desktop, logs=tmp_path),
                      encoding="utf-8")
    own_console = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {"start_new_session": True}
    ended = subprocess.run([sys.executable, "-X", "utf8", str(script)], capture_output=True, encoding="utf-8", errors="replace", timeout=50, **own_console)
    assert ended.returncode and "KeyboardInterrupt" in ended.stderr
    assert "put back at once" in ended.stderr, ended.stderr
    assert "stopping;" in ended.stderr.partition("helper: not cut short")[0] and "helper: not cut short" in ended.stderr, ended.stderr
    assert "when the suite ends: ['mine.txt']" in ended.stdout, ended.stdout + ended.stderr


def test_a_task_that_cannot_be_set_up_is_skipped_and_the_next_item_runs(desktop: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "logs").mkdir()
    (tmp_path / "jiuwen.bridge.stderr.log").touch()
    monkeypatch.setattr(bridge_task, "Bridge", lambda *_: _AGENT(tmp_path / "logs", lambda: _move(desktop, file_tasks.FOLDER, NAMES)))
    monkeypatch.setattr(bridge_task, "windows", lambda *owners: {})
    monkeypatch.setattr(run_demo.time, "sleep", lambda seconds: None)
    failures = [subprocess.CalledProcessError(1, "powershell")]
    monkeypatch.setattr(file_tasks, "folder_windows", lambda: (_ for _ in ()).throw(failures.pop()) if failures else frozenset())
    run_demo.run_real_worker(argparse.Namespace(out=str(tmp_path), agent="jiuwen", items="move-files", runs=1, seeds="1", confirm="allow"))
    first, second = map(json.loads, (tmp_path / "runs.jsonl").read_text(encoding="utf-8").splitlines())
    assert "powershell" in first["skipped"] and not first["valid"] and second["ok"]


def test_a_private_linux_display_waits_for_the_forms_page_only(monkeypatch: pytest.MonkeyPatch) -> None:
    def waited(*_: object) -> None:
        raise RuntimeError("Demo desktop did not settle")

    runner = SimpleNamespace(prepare=lambda task, scratch: (task, None, None), CALC_WANT={}, TASKS={"form": ""})
    monkeypatch.setitem(sys.modules, "computer_use", SimpleNamespace(Computer=lambda: pytest.MonkeyPatch.context()))
    monkeypatch.setattr(pytest.MonkeyPatch, "list_apps", lambda self: [], raising=False)
    monkeypatch.setattr(demo_platform, "wait_for_apps", waited)
    monkeypatch.setattr(demo_platform, "browser", lambda: ("browser", "Browser"))
    monkeypatch.setenv("DEMO_PRIVATE_XVFB", "1")
    demo_platform.install_calc(runner)
    assert runner.prepare("word", "") == ("word", None, None)
    with pytest.raises(RuntimeError, match="settle"):
        runner.prepare("form", "")


def _scripted_office(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Path]]:
    """An office app that opens and closes at once; returns the list of what it was asked to do."""
    did: list[tuple[str, Path]] = []

    def opened(app: file_tasks.App, path: Path) -> tuple[subprocess.Popen[bytes], bool]:
        did.append(("open", path))
        return subprocess.Popen([sys.executable, "-c", ""]), True

    monkeypatch.setattr(file_tasks, "office", lambda task: file_tasks.App("Test Office", Path(sys.executable), None))
    monkeypatch.setattr(file_tasks, "open_file", opened)
    monkeypatch.setattr(file_tasks, "close_file", lambda app, path, process: did.append(("close", path)) or True)
    return did


@pytest.mark.parametrize(("item", "good"), [("word", lambda path: _document(path, *DONE)),
                                             ("excel-filter", lambda path: _workbook(path, file_tasks.SALES, OTHERS, EAST, FILTERED))])
def test_an_office_run_opens_a_fresh_file_closes_the_app_and_then_reads_the_file(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, item: str, good: Callable[[Path], Path]) -> None:
    did = _scripted_office(monkeypatch)
    right, agent = _once(tmp_path, monkeypatch, item, 1, lambda: good(did[-1][1]))
    wrong, _ = _once(tmp_path, monkeypatch, item, 2, lambda: None)
    assert [name for name, _ in did] == ["open", "close"] * 2 and len({path for _, path in did}) == 2
    assert did[0][1].name in agent.asked[0]
    assert right["ok"] and right["oracle"]["app"] == "Test Office" and not wrong["ok"]
