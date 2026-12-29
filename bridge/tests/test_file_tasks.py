"""The benchmark tasks from user reports (qa/live/file_tasks.py): their starting files, and what counts as done on the disk."""

import json
import queue
import subprocess
import sys
import time
import zipfile
from collections.abc import Callable
from pathlib import Path
from xml.sax.saxutils import escape

import pytest

from tests import release_path  # noqa: F401 - makes qa/live and qa/demo importable

import bridge_task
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
])
def test_a_document_that_is_not_as_asked_names_what_is_wrong(tmp_path: Path, wrong: str, paragraphs: list[tuple[str, str, bool]]) -> None:
    assert any(wrong in problem for problem in file_tasks.document_problems(_document(tmp_path / "a.docx", *paragraphs)))


# ---------------------------------------------------------------- Excel

Row = tuple[str, str, str, int]
HEADER = file_tasks.COLUMNS


def _workbook(path: Path, source: list[Row], hidden: set[int], copied: list[tuple[str | int, ...]]) -> Path:
    """As Excel saves it: every text in the shared strings, a filtered row hidden, sheets named by the workbook."""
    texts: list[str] = []

    def cell(value: str | int) -> str:
        if isinstance(value, int):
            return f"<c><v>{value}</v></c>"
        texts.append(value)
        return f'<c t="s"><v>{len(texts) - 1}</v></c>'

    def sheet(rows: list[tuple[str | int, ...]], hide: set[int]) -> str:
        lines = "".join(f'<row r="{n}" hidden="{int(n in hide)}">{"".join(map(cell, row))}</row>' for n, row in enumerate(rows, 1))
        return f"<worksheet {S}><sheetData>{lines}</sheetData></worksheet>"

    with zipfile.ZipFile(path, "w") as file:
        file.writestr("xl/workbook.xml", f'<workbook {S} {R}><sheets><sheet name="{file_tasks.SOURCE}" sheetId="1" r:id="rId8"/>'
                                         f'<sheet name="{file_tasks.TARGET}" sheetId="2" r:id="rId9"/></sheets></workbook>')
        file.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                      '<Relationship Id="rId8" Target="worksheets/sheet1.xml"/><Relationship Id="rId9" Target="/xl/worksheets/sheet2.xml"/></Relationships>')
        file.writestr("xl/worksheets/sheet1.xml", sheet([HEADER, *source], hidden))
        file.writestr("xl/worksheets/sheet2.xml", sheet(copied, set()))
        file.writestr("xl/sharedStrings.xml", f"<sst {S}>" + "".join(f"<si><r><t>{escape(t[:1])}</t></r><r><t>{escape(t[1:])}</t></r></si>" for t in texts) + "</sst>")
    return path


OTHERS = {n for n, row in enumerate(file_tasks.SALES, 2) if row[2] != "华东"}


def test_the_workbook_starts_with_forty_rows_seven_of_them_in_the_region_and_nothing_done(tmp_path: Path) -> None:
    path = tmp_path / "start.xlsx"
    file_tasks.write_workbook(path)
    assert (len(file_tasks.SALES), len(EAST), len(set(file_tasks.SALES))) == (40, 7, 40)
    problems = file_tasks.workbook_problems(path)
    assert len(problems) == 2 and "filter" in problems[0] and "0 of 7" in problems[1]


@pytest.mark.parametrize("copied", [[HEADER, *EAST], EAST])
def test_a_workbook_that_excel_saved_right_has_no_problem(tmp_path: Path, copied: list[tuple[str | int, ...]]) -> None:
    assert file_tasks.workbook_problems(_workbook(tmp_path / "a.xlsx", file_tasks.SALES, OTHERS, copied)) == []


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
    assert any(wrong in problem for problem in file_tasks.workbook_problems(_workbook(tmp_path / "a.xlsx", source, hidden, copied)))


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


def test_three_files_in_the_new_folder_are_right_and_the_desktop_is_left_as_it_was(desktop: Path, tmp_path: Path) -> None:
    work = file_tasks.start("move-files", tmp_path)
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


@pytest.mark.parametrize("answer", [subprocess.TimeoutExpired("powershell", 60), subprocess.CompletedProcess("powershell", 1, "", "other files are open in it")])
def test_an_office_that_does_not_close_is_left_open_and_said_so(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], answer: Exception | subprocess.CompletedProcess[str]) -> None:
    def run(*_: object, **__: object) -> subprocess.CompletedProcess[str]:
        if isinstance(answer, Exception):
            raise answer
        return answer

    with subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE) as office_process:
        monkeypatch.setattr(file_tasks.subprocess, "run", run)
        assert not file_tasks.close_file(file_tasks.App("Microsoft Word", Path("WINWORD.EXE"), "WINWORD.EXE"), tmp_path / "a.docx", office_process)
        assert office_process.poll() is None and "close it by hand" in capsys.readouterr().err


# ---------------------------------------------------------------- a whole run, with a scripted agent and app

class _Agent:
    """Stands where the bridge does: does its work on the disk when the task starts, then says that it is done."""

    def __init__(self, logs: Path, act: Callable[[], object]) -> None:
        self.q: queue.Queue[tuple[float, str]] = queue.Queue()
        self.logs, self.act = logs, act
        self.asked: list[str] = []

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
    assert "### move-files" in report and "跳过：no Word" in report


@pytest.mark.parametrize(("item", "good"), [("word", lambda path: _document(path, *DONE)),
                                             ("excel-filter", lambda path: _workbook(path, file_tasks.SALES, OTHERS, EAST))])
def test_an_office_run_opens_a_fresh_file_closes_the_app_and_then_reads_the_file(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, item: str, good: Callable[[Path], Path]) -> None:
    did: list[tuple[str, Path]] = []

    def opened(app: file_tasks.App, path: Path) -> tuple[subprocess.Popen[bytes], bool]:
        did.append(("open", path))
        return subprocess.Popen([sys.executable, "-c", ""]), True

    monkeypatch.setattr(file_tasks, "office", lambda task: file_tasks.App("Test Office", Path(sys.executable), None))
    monkeypatch.setattr(file_tasks, "open_file", opened)
    monkeypatch.setattr(file_tasks, "close_file", lambda app, path, process: did.append(("close", path)) or True)
    right, agent = _once(tmp_path, monkeypatch, item, 1, lambda: good(did[-1][1]))
    wrong, _ = _once(tmp_path, monkeypatch, item, 2, lambda: None)
    assert [name for name, _ in did] == ["open", "close"] * 2 and len({path for _, path in did}) == 2
    assert did[0][1].name in agent.asked[0]
    assert right["ok"] and right["oracle"]["app"] == "Test Office" and not wrong["ok"]
