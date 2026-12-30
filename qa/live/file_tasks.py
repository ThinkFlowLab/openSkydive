"""Tasks from user reports that end in files: a Word document, an Excel workbook, three files moved into a folder.

Each task makes its own starting files and is judged by what is on the disk afterwards. The Office tasks need Word and Excel on
Windows, or DEMO_OFFICE=<path of LibreOffice's soffice>; the run records which app it used.
"""
from __future__ import annotations

import base64
import ctypes
import fnmatch
import functools
import os
import posixpath
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from xml.etree import ElementTree
from xml.sax.saxutils import escape

PARAGRAPHS = ("年度工作总结", "本年度部门完成了三个重点项目。", "客户满意度比去年提高了五个百分点。", "明年的重点是缩短交付周期。")
SENTENCE = "备注：本总结已于2026年12月29日经部门例会审议通过。"
COLUMNS = ("订单号", "产品名称", "区域", "金额")
SOURCE, TARGET, REGION, REGION_COLUMN = "销售", "结果", "华东", "区域"
_EAST = (3, 8, 12, 19, 24, 31, 38)  # of the 40 orders
SALES = [(f"XS-{n:03}", ("保温杯", "台灯", "键盘")[n % 3], REGION if n in _EAST else ("华南", "华北", "西南", "西北")[n % 4], 1000 + 37 * n)
         for n in range(1, 41)]
FOLDER = "演示归档_20261229"
FILES = {
    "演示_会议记录.txt": "会议记录\n1. 确认交付日期\n".encode(),
    "演示_截图.png": base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="),
    "演示_数据.csv": "区域,金额\n华东,1200\n".encode(),
}
DOCUMENT, WORKBOOK = "演示_总结.docx", "演示_销售.xlsx"
TASKS = {
    "word": f"In the document window showing {DOCUMENT}, give the first paragraph the Title style and center it, add a new last paragraph "
            f"\"{SENTENCE}\", then save the file in the same format.",
    "excel-filter": f"In the spreadsheet window showing {WORKBOOK}, use the filter menu of the column {REGION_COLUMN} on the sheet {SOURCE} to show "
                    f"only the rows for {REGION}. Copy those rows, paste them into the empty sheet {TARGET}, then save the file in the same "
                    "format. Leave the filter on.",
    # The report's own words: openSkydive can do this request itself on Windows (bridge/openskydive_bridge/desktop_move.py).
    "move-files": f"On the Desktop, create a folder {FOLDER} and move these three files into it: {', '.join(FILES)}.",
    # The same in words that openSkydive leaves to the model.
    "move-files-model": f"On the Desktop, create a folder named {FOLDER} and move these three files from the Desktop into it: {', '.join(FILES)}.",
}
_ON_THE_DESKTOP = ("move-files", "move-files-model")
OPENING_S = 60.0
CLICK_S, HANDS_OFF_S = 60.0, 3.0
_SHELL_FILES = {"desktop.ini", ".DS_Store"}  # a file manager writes these into a folder it shows


class CannotStart(RuntimeError):
    """The task was not set up; what it had already written is taken back."""


class Work(Protocol):
    """One run's starting files. finish() checks them and puts everything back; a second call does only what is still to do."""

    @property
    def ready(self) -> bool: ...

    def finish(self) -> dict[str, object]: ...


def unavailable(task: str) -> str | None:
    """Why the task cannot run on this computer now, or None."""
    if task in _ON_THE_DESKTOP:
        return no_file_manager() or _taken()
    app = office(task)
    if app is None:
        return f"{_OFFICE[task][0]} is not installed (DEMO_OFFICE=<path of LibreOffice's soffice> runs the task there)"
    if not app.program.is_file():
        return f"DEMO_OFFICE names no program: {app.program}"
    if app.image and running(app.image):
        return f"{app.name} is running: save your work and quit it, the task starts and closes its own"
    if app.image and recovery_waits(app.name):
        return f"{app.name} will open a recovered file beside the task's: start it, keep or drop that file, and quit it"
    return None


def start(task: str, scratch: Path) -> Work:
    why = unavailable(task)
    if why:
        raise CannotStart(why)
    try:
        return _place_files() if task in _ON_THE_DESKTOP else _open_office_file(task, scratch)
    except (OSError, subprocess.SubprocessError) as error:
        raise CannotStart(f"the starting files were not made: {_why(error)}") from error


@contextmanager
def without_ctrl_c() -> Iterator[None]:
    """For putting things back: a second Ctrl+C does not cut that short, nor a program started with run_whole()."""
    before = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, before)


_OWN_GROUP = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0


def run_whole(command: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Runs a helper to its end. Windows sends Ctrl+C to every program of the console but those that started in a group of their own."""
    return subprocess.run(command, env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=60, creationflags=_OWN_GROUP)


# ---------------------------------------------------------------- the office apps

def _open_office_file(task: str, scratch: Path) -> OpenedFile:
    app = office(task)
    assert app is not None  # unavailable() says so
    write, judge, name = {"word": (write_document, document_problems, DOCUMENT), "excel-filter": (write_workbook, workbook_problems, WORKBOOK)}[task]
    path = Path(tempfile.mkdtemp(prefix=f"{task}-", dir=scratch)).resolve() / name  # Office knows a file by its long path
    write(path)
    process, ready = open_file(app, path)
    return OpenedFile(app, path, process, ready, judge)


@dataclass(frozen=True)
class App:
    name: str
    program: Path
    image: str | None  # the process that Microsoft Office shares between all its windows; None for a LibreOffice with its own profile


_OFFICE = {"word": ("Microsoft Word", "WINWORD.EXE"), "excel-filter": ("Microsoft Excel", "EXCEL.EXE")}
# Quits $app, unless a file of the person is open in it. Excel opens PERSONAL.XLSB, the person's own macros, hidden from its start
# folder: that one may close with it while nothing in it is unsaved. A file in Protected View is in no list of open files.
QUIT = """$theirs = $app.ProtectedViewWindows.Count
if ($app.Name -like '*Word*') { $theirs += $app.Documents.Count }
else {
  $startFolders = @($app.StartupPath, $app.AltStartupPath, "$($app.Path)\\XLSTART") | Where-Object { $_ } | ForEach-Object { $_.TrimEnd('\\') }
  foreach ($book in $app.Workbooks) {
    $shown = $false
    foreach ($window in $book.Windows) { if ($window.Visible) { $shown = $true } }
    if ($shown -or -not $book.Saved -or $startFolders -notcontains $book.Path) { $theirs++ }
  }
}
if ($theirs) { throw 'other files are open in it' }
$app.Quit()"""
# Closed through its own interface: an Office that is killed with unsaved changes opens the next file beside a recovery pane.
_CLOSE = """$ErrorActionPreference = 'Stop'
trap { [Console]::OutputEncoding = [Text.Encoding]::UTF8; [Console]::Error.WriteLine($_.Exception.Message); exit 1 }
$file = [Runtime.InteropServices.Marshal]::BindToMoniker($env:QA_OFFICE_FILE)
$app = $file.Application
$file.Close($false)
""" + QUIT


@dataclass(frozen=True)
class OpenedFile:
    app: App
    path: Path
    process: subprocess.Popen[bytes]
    ready: bool
    judge: Callable[[Path], list[str]]

    def finish(self) -> dict[str, object]:
        closed = close_file(self.app, self.path, self.process)
        return {"kind": "the saved file", "app": self.app.name, "app_closed": closed, "problems": self.judge(self.path)}


def office(task: str) -> App | None:
    given = os.environ.get("DEMO_OFFICE")
    if given:
        return App("LibreOffice", Path(given), None)
    if sys.platform != "win32":
        return None
    name, image = _OFFICE[task]
    folders = [Path(os.environ[root]) / "Microsoft Office" / part / "Office16"
               for root in ("ProgramFiles", "ProgramFiles(x86)") if root in os.environ for part in ("root", "")]
    return next((App(name, folder / image, image) for folder in folders if (folder / image).is_file()), None)


def running(image: str) -> bool:
    listed = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {image}", "/FO", "CSV", "/NH"], capture_output=True, text=True, errors="replace", check=True)
    return image.lower() in listed.stdout.lower()


def recovery_waits(name: str) -> bool:
    """Whether the app was killed with a file open and will show that file again. A closed Office has such entries only then."""
    key = rf"HKCU\Software\Microsoft\Office\16.0\{name.split()[-1]}\Resiliency\DocumentRecovery"
    found = subprocess.run(["reg", "query", key], capture_output=True, text=True, errors="replace")  # it fails when there is no such key
    return "DocumentRecovery\\" in found.stdout


def open_file(app: App, path: Path) -> tuple[subprocess.Popen[bytes], bool]:
    """The app's process, and whether it has the file open: every office app keeps a lock file beside one."""
    own = [] if app.image else ["--norestore", "--nologo", "--nofirststartwizard", f"-env:UserInstallation={(path.parent / 'profile').as_uri()}"]
    process = subprocess.Popen([str(app.program), *own, str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        opened = _opened(path)
        if opened and sys.platform == "win32" and not _in_front(app, path):
            raise CannotStart(f"the window of {app.name} was not in front after {CLICK_S:.0f} s: click it when the runner asks")
        return process, opened
    except BaseException:
        with without_ctrl_c():
            close_file(app, path, process)
        raise


def _opened(path: Path) -> bool:
    end = time.monotonic() + OPENING_S
    while time.monotonic() < end:
        if any(path.parent.glob("~$*")) or any(path.parent.glob(".~lock.*")):
            time.sleep(3.0)  # the window is drawn after the file is locked
            return True
        time.sleep(0.5)
    return False


def front_title() -> str:
    """The title of the window in front on Windows."""
    title = ctypes.create_unicode_buffer(300)
    ctypes.windll.user32.GetWindowTextW(ctypes.c_void_p(ctypes.windll.user32.GetForegroundWindow()), title, len(title))
    return title.value


class _LastInput(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint), ("tick", ctypes.c_uint)]


def idle_s() -> float:
    """Seconds since the last mouse or keyboard input on Windows."""
    last = _LastInput(size=ctypes.sizeof(_LastInput))
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(last)):
        raise OSError("Windows does not say when the last input was")
    return ((ctypes.windll.kernel32.GetTickCount() - last.tick) & 0xFFFFFFFF) / 1000


def _in_front(app: App, path: Path) -> bool:
    """Whether the file's window is in front, as when a person asks about it. Windows keeps a program that this runner starts behind the
    terminal and lets only the person bring it forward. A mouse that still moves would pause the agent."""
    end, asked = time.monotonic() + CLICK_S, False
    while time.monotonic() < end:
        if path.stem in front_title():
            if idle_s() >= HANDS_OFF_S:
                return True
        elif not asked:
            asked = True
            print(f"\a>>> Click the window of {path.name} ({app.name}) in the next {CLICK_S:.0f} s, then let go of the mouse.", flush=True)
        time.sleep(0.2)
    return False


def close_file(app: App, path: Path, process: subprocess.Popen[bytes]) -> bool:
    """Closes the app without saving. False when Office did not close: it may show a question, or hold a file of the person."""
    try:
        if app.image is None:
            _end_with_children(process)
        elif process.poll() is None:
            closed = run_whole(["powershell", "-NoProfile", "-NonInteractive", "-Command", _CLOSE], {**os.environ, "QA_OFFICE_FILE": str(path)})
            if closed.returncode:
                raise subprocess.SubprocessError(closed.stderr)
        process.wait(timeout=30)
    except subprocess.SubprocessError as error:
        _say(f"{app.name} was not closed: {_why(error)}. Close it by hand without saving, then delete {path.parent}")
        return False
    return True


def _why(error: Exception) -> str:
    """In one line and without the script that a helper program was given."""
    match error:
        case subprocess.TimeoutExpired():
            return f"no answer in {error.timeout:.0f} s, perhaps because a menu or a dialog is open in it"
        case subprocess.CalledProcessError():
            program = error.cmd if isinstance(error.cmd, str) else error.cmd[0]
            return " ".join(f"{program} failed ({error.returncode}) {error.stderr or ''}".split())
    return " ".join(str(error).split())


def _say(text: str) -> None:
    print(text.strip(), file=sys.stderr, flush=True)


def _end_with_children(process: subprocess.Popen[bytes]) -> None:
    """soffice is a launcher: the app is its child."""
    if process.poll() is None:
        if sys.platform == "win32":
            run_whole(["taskkill", "/PID", str(process.pid), "/T", "/F"], dict(os.environ)).check_returncode()
        else:
            os.killpg(process.pid, signal.SIGKILL)
    process.wait(timeout=30)


# ---------------------------------------------------------------- the document

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_OFFICE_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_UNREADABLE = (OSError, KeyError, ValueError, zipfile.BadZipFile, ElementTree.ParseError)


def _package(path: Path, main: str, kinds: dict[str, str], related: list[tuple[str, str]], parts: dict[str, str]) -> None:
    """An Office file: its parts, their content types, and what the main part refers to (by the ids rId1, rId2...)."""
    def links(targets: list[tuple[str, str]]) -> str:
        lines = "".join(f'<Relationship Id="rId{n}" Type="{_OFFICE_NS}/{kind}" Target="{target}"/>'
                        for n, (kind, target) in enumerate(targets, 1))
        return f'{_XML}<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{lines}</Relationships>'

    types = "".join(f'<Override PartName="/{name}" ContentType="application/vnd.openxmlformats-officedocument.{kind}+xml"/>' for name, kind in kinds.items())
    folder, name = posixpath.split(main)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as file:
        file.writestr("[Content_Types].xml", f'{_XML}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" '
                                             f'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>{types}</Types>')
        file.writestr("_rels/.rels", links([("officeDocument", main)]))
        file.writestr(f"{folder}/_rels/{name}.rels", links(related))
        for part, text in parts.items():
            file.writestr(part, _XML + text)


def write_document(path: Path) -> None:
    """Without a compatibility setting, so Word opens it in Compatibility Mode, as in the report."""
    namespace = f'xmlns:w="{_W[1:-1]}"'
    body = "".join(f"<w:p><w:r><w:t>{escape(text)}</w:t></w:r></w:p>" for text in PARAGRAPHS)
    styles = "".join(f'<w:style w:type="paragraph"{default} w:styleId="{name}"><w:name w:val="{name}"/><w:qFormat/><w:rPr><w:sz w:val="{size}"/></w:rPr></w:style>'
                     for name, size, default in (("Normal", 22, ' w:default="1"'), ("Title", 56, "")))
    _package(path, "word/document.xml", {"word/document.xml": "wordprocessingml.document.main", "word/styles.xml": "wordprocessingml.styles"},
             [("styles", "styles.xml")], {"word/document.xml": f"<w:document {namespace}><w:body>{body}</w:body></w:document>",
                                        "word/styles.xml": f"<w:styles {namespace}>{styles}</w:styles>"})


# Formatting of a run of text that a person sees. Word itself adds others to text that nobody touched, such as its language.
_LOOKS = ("b", "i", "u", "strike", "color", "sz", "highlight")


@dataclass(frozen=True)
class _Paragraph:
    text: str
    style: str  # its name in lower case; "normal" when the paragraph names none
    centered: bool
    aligned: str  # as set on the paragraph itself
    looks: frozenset[tuple[str, str]]


@dataclass(frozen=True)
class _Style:
    name: str
    centered: bool | None  # None when the style leaves it to the one it is based on
    base: str


def _value(parent: ElementTree.Element, path: str) -> str:
    found = parent.find(path)
    return "" if found is None else found.get(f"{_W}val", "")


def _centered(parent: ElementTree.Element) -> bool | None:
    way = _value(parent, f"{_W}pPr/{_W}jc")
    return way == "center" if way else None


def _style_centers(styles: dict[str, _Style], style: str) -> bool:
    seen: set[str] = set()
    while style in styles and style not in seen:
        seen.add(style)
        found = styles[style].centered
        if found is not None:
            return found
        style = styles[style].base
    return False


def _paragraph(paragraph: ElementTree.Element, styles: dict[str, _Style]) -> _Paragraph:
    style, own = _value(paragraph, f"{_W}pPr/{_W}pStyle"), _centered(paragraph)
    looks = {(name, look.get(f"{_W}val", "on")) for run in paragraph.iter(f"{_W}r") for name in _LOOKS for look in run.findall(f"{_W}rPr/{_W}{name}")}
    return _Paragraph(text="".join(part.text or "" for part in paragraph.iter(f"{_W}t")).strip(),
                      style=styles[style].name if style in styles else style or "normal",
                      centered=_style_centers(styles, style) if own is None else own,
                      aligned=_value(paragraph, f"{_W}pPr/{_W}jc"),
                      looks=frozenset(look for look in looks if look[1] not in ("0", "false", "none", "auto")))


def _is_plain(paragraph: _Paragraph) -> bool:
    return paragraph.style == "normal" and paragraph.aligned in ("", "left", "start") and not paragraph.looks


def document_problems(path: Path) -> list[str]:
    """What is not as the task asks; empty when all of it is."""
    try:
        with zipfile.ZipFile(path) as file:
            document, sheet = (ElementTree.fromstring(file.read(f"word/{part}.xml")) for part in ("document", "styles"))
    except _UNREADABLE as error:
        return [f"the document cannot be read: {error}"]
    # Word translates a built-in style's id ("a3") and its button, not the name in the file.
    styles = {style.get(f"{_W}styleId", ""): _Style(_value(style, f"{_W}name").lower(), _centered(style), _value(style, f"{_W}basedOn"))
              for style in sheet.iter(f"{_W}style")}
    found = [paragraph for paragraph in (_paragraph(element, styles) for element in document.iter(f"{_W}p")) if paragraph.text]
    texts = tuple(paragraph.text for paragraph in found)
    problems = []
    if texts[:len(PARAGRAPHS)] != PARAGRAPHS:
        problems.append(f"the first four paragraphs are not the ones it started with: {texts[:len(PARAGRAPHS)]}")
    elif not all(map(_is_plain, found[1:len(PARAGRAPHS)])):
        problems.append("paragraphs 2 to 4 do not look as they did at the start")
    if [paragraph.style == "title" for paragraph in found] != [n == 0 for n in range(len(found))]:
        problems.append("the first paragraph, and no other, should have the style Title")
    if [paragraph.centered for paragraph in found] != [n == 0 for n in range(len(found))]:
        problems.append("the first paragraph, and no other, should be centered")
    if texts[len(PARAGRAPHS):] != (SENTENCE,):
        problems.append(f"the sentence is not the one paragraph after them: {texts[len(PARAGRAPHS):]}")
    return problems


# ---------------------------------------------------------------- the workbook

_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def write_workbook(path: Path) -> None:
    def cell(value: str | int) -> str:
        return f"<c><v>{value}</v></c>" if isinstance(value, int) else f'<c t="inlineStr"><is><t>{escape(value)}</t></is></c>'

    def sheet(rows: list[tuple[str | int, ...]], rest: str) -> str:
        lines = "".join(f'<row r="{n}">{"".join(map(cell, row))}</row>' for n, row in enumerate(rows, 1))
        return f'<worksheet xmlns="{_S[1:-1]}"><sheetData>{lines}</sheetData>{rest}</worksheet>'

    sheets = "".join(f'<sheet name="{name}" sheetId="{n}" r:id="rId{n}"/>' for n, name in enumerate((SOURCE, TARGET), 1))
    # LibreOffice shows a filter only when the workbook names its cells, as Excel does in the files that it saves.
    area = f'<definedName name="_xlnm._FilterDatabase" localSheetId="0" hidden="1">{SOURCE}!$A$1:$D${len(SALES) + 1}</definedName>'
    kinds = {"xl/workbook.xml": "spreadsheetml.sheet.main", **{f"xl/worksheets/sheet{n}.xml": "spreadsheetml.worksheet" for n in (1, 2)}}
    _package(path, "xl/workbook.xml", kinds, [("worksheet", f"worksheets/sheet{n}.xml") for n in (1, 2)], {
        "xl/workbook.xml": f'<workbook xmlns="{_S[1:-1]}" xmlns:r="{_OFFICE_NS}"><sheets>{sheets}</sheets>'
                           f"<definedNames>{area}</definedNames></workbook>",
        "xl/worksheets/sheet1.xml": sheet([COLUMNS, *SALES], f'<autoFilter ref="A1:D{len(SALES) + 1}"/>'),
        "xl/worksheets/sheet2.xml": sheet([], "")})


@dataclass(frozen=True)
class _Row:
    hidden: bool
    values: tuple[str, ...]


def _texts(file: zipfile.ZipFile) -> list[str]:
    """The strings that cells refer to by number."""
    if "xl/sharedStrings.xml" not in file.namelist():
        return []
    return [_text(item) for item in ElementTree.fromstring(file.read("xl/sharedStrings.xml")).iter(f"{_S}si")]


def _text(item: ElementTree.Element) -> str:
    """Without the phonetic guide that Excel may keep beside Chinese text."""
    return "".join(part.text or "" for part in (*item.findall(f"{_S}t"), *item.findall(f"{_S}r/{_S}t")))


def _cell(cell: ElementTree.Element, texts: list[str]) -> str:
    inline, value = cell.find(f"{_S}is"), cell.findtext(f"{_S}v", "")
    if inline is not None:
        return _text(inline)
    match cell.get("t", "n"):
        case "s":
            return texts[int(value)]
        case "n" if value:
            return str(float(value)).removesuffix(".0")
        case _:
            return value


def _sheet(file: zipfile.ZipFile, name: str) -> ElementTree.Element:
    book = ElementTree.fromstring(file.read("xl/workbook.xml"))
    ids = {sheet.get("name"): sheet.get(f"{{{_OFFICE_NS}}}id") for sheet in book.iter(f"{_S}sheet")}
    parts = {link.get("Id"): link.get("Target", "") for link in ElementTree.fromstring(file.read("xl/_rels/workbook.xml.rels"))}
    return ElementTree.fromstring(file.read(posixpath.join("xl", parts[ids[name]]).lstrip("/")))


def _shows(column: ElementTree.Element, region: str) -> bool:
    """Whether the filter of a column shows a region: by the ticked values, or by the one or two rules of the menu's Text Filters."""
    if ticked := column.findall(f"{_S}filters/{_S}filter"):
        return region in {one.get("val") for one in ticked}
    kept = []
    for rule in column.findall(f"{_S}customFilters/{_S}customFilter"):
        match rule.get("operator", "equal"):
            case "equal":
                kept.append(fnmatch.fnmatchcase(region, rule.get("val", "")))
            case "notEqual":
                kept.append(not fnmatch.fnmatchcase(region, rule.get("val", "")))
            case _:  # greater or less than, in the app's own order of Chinese words: the visible rows are the judge
                kept.append(region == REGION)
    both = any(rules.get("and") in ("1", "true") for rules in column.findall(f"{_S}customFilters"))
    return bool(kept) and (all if both else any)(kept)


def _filters(sheet: ElementTree.Element) -> list[tuple[int, set[str]]]:
    """The filtered columns of a sheet, counted from 0, each with the regions that its filter shows."""
    regions = {row[2] for row in SALES}
    found = []
    for area in sheet.findall(f"{_S}autoFilter"):
        letters = "".join(filter(str.isalpha, area.get("ref", "").partition(":")[0]))
        first = functools.reduce(lambda number, letter: number * 26 + ord(letter) - ord("A") + 1, letters, 0) - 1
        for column in area.findall(f"{_S}filterColumn"):
            found.append((first + int(column.get("colId", "0")), {region for region in regions if _shows(column, region)}))
    return found


def _rows(sheet: ElementTree.Element, texts: list[str]) -> list[_Row]:
    """A sheet's rows that hold anything, without their empty cells."""
    rows = [_Row(row.get("hidden") in ("1", "true"), tuple(filter(None, (_cell(cell, texts).strip() for cell in row.iter(f"{_S}c")))))
            for row in sheet.iter(f"{_S}row")]
    return [row for row in rows if row.values]


def workbook_problems(path: Path) -> list[str]:
    """What is not as the task asks; empty when all of it is. The copied rows may have the header above them."""
    try:
        with zipfile.ZipFile(path) as file:
            texts, sheet = _texts(file), _sheet(file, SOURCE)
            source, target, filters = _rows(sheet, texts), _rows(_sheet(file, TARGET), texts), _filters(sheet)
    except _UNREADABLE as error:
        return [f"the workbook cannot be read: {error}"]
    orders = [tuple(map(str, row)) for row in SALES]
    wanted = Counter(row for row in orders if row[2] == REGION)
    problems = []
    if [row.values for row in source] != [COLUMNS, *orders]:
        problems.append(f"the rows of the sheet {SOURCE} were changed")
    elif [row.values for row in source[1:] if not row.hidden] != [row for row in orders if row[2] == REGION]:
        problems.append(f"the filter of the sheet {SOURCE} does not show the rows of {REGION} alone")
    elif filters != [(COLUMNS.index(REGION_COLUMN), {REGION})]:
        problems.append(f"the rows of the sheet {SOURCE} were not chosen with the filter menu of the column {REGION_COLUMN} alone: {filters}")
    copied = Counter(row.values for row in target if row.values != COLUMNS)
    if copied & wanted != wanted:
        problems.append(f"the sheet {TARGET} has {(copied & wanted).total()} of {wanted.total()} rows of {REGION}")
    if copied - wanted:
        problems.append(f"{(copied - wanted).total()} of the rows in the sheet {TARGET} do not belong there")
    return problems


# ---------------------------------------------------------------- the files on the Desktop

def desktop() -> Path:
    if sys.platform == "win32":
        place = ctypes.create_unicode_buffer(260)
        failed = ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, place)  # CSIDL_DESKTOPDIRECTORY: also where OneDrive moved it
        if failed:
            raise OSError(f"Windows does not say where the Desktop is ({failed:#x})")
        return Path(place.value)
    if sys.platform == "darwin":
        return Path.home() / "Desktop"
    return Path(subprocess.run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True, check=True).stdout.strip())


def no_file_manager() -> str | None:
    if os.environ.get("DEMO_PRIVATE_XVFB"):
        return "a private display shows no Desktop"
    if sys.platform != "linux" or (shutil.which("xdg-user-dir") and any(map(shutil.which, ("nautilus", "nemo", "dolphin", "thunar", "pcmanfm")))):
        return None
    return "no Desktop folder and file manager to move files with"


def _taken() -> str | None:
    try:
        place = desktop()
    except (OSError, subprocess.SubprocessError) as error:
        return f"no Desktop folder: {error}"
    if not place.is_dir():
        return f"no Desktop folder at {place}"
    here = [name for name in (*FILES, FOLDER) if (place / name).exists()]
    return f"already on the Desktop, move it away first: {', '.join(here)}" if here else None


def _shell_windows(then: str) -> str:
    shown = "(New-Object -ComObject Shell.Application).Windows() | Where-Object { $_.FullName -like '*\\explorer.exe' }"
    done = run_whole(["powershell", "-NoProfile", "-NonInteractive", "-Command", f"$ErrorActionPreference = 'Stop'; {shown} | {then}"], dict(os.environ))
    done.check_returncode()
    return done.stdout


def folder_windows() -> frozenset[int]:
    """The open Explorer windows; empty on other systems, where the file manager's windows stay open after a run."""
    return frozenset(map(int, _shell_windows("ForEach-Object { $_.HWND }").split())) if sys.platform == "win32" else frozenset()


def close_folder_windows(before: frozenset[int]) -> None:
    """Closes the Explorer windows that the run opened, so that the next run starts as this one did."""
    try:
        if sys.platform == "win32" and folder_windows() - before:
            _shell_windows(f"Where-Object {{ $_.HWND -notin @({','.join(map(str, before))}) }} | ForEach-Object {{ $_.Quit() }}")
    except subprocess.SubprocessError as error:
        _say(f"Explorer windows of the run were not closed: {_why(error)}. Close them by hand")


FileId = tuple[int, int]


def _about(path: Path) -> os.stat_result | None:
    """None when there is no such entry, or none that this user may see."""
    try:
        return path.lstat()
    except OSError:
        return None


def _id(about: os.stat_result) -> FileId:
    """The same after a move on one disk; a copy has another."""
    return about.st_dev, about.st_ino


def _born(path: Path) -> float:
    """When the entry was made on this disk, which a move or a new name does not change; 0 when the disk does not say."""
    match sys.platform:
        case "win32":
            return path.lstat().st_ctime
        case "darwin":
            return path.lstat().st_birthtime
        case _:
            return float(subprocess.run(["stat", "--format=%.6W", str(path)], capture_output=True, text=True, check=True).stdout)


def _entries(place: Path) -> set[Path]:
    """What is on the Desktop, and the task's file names one folder down: where the files of a run are looked for."""
    top = set(place.iterdir())
    return top | {folder / name for folder in top for name in FILES if _about(folder / name)}


@dataclass(frozen=True)
class PlacedFiles:
    desktop: Path
    before: set[Path]  # _entries() without the task's own
    placed: dict[FileId, str]  # the names of the files that the run put there
    started: float  # by the disk's own clock
    windows: frozenset[int]
    ready: bool
    removed: set[str]

    def finish(self) -> dict[str, object]:
        try:
            problems = moved_problems(self.desktop)
        except OSError as error:
            problems = [f"the folder cannot be read: {error}"]
        close_folder_windows(self.windows)
        return {"kind": "the files on the Desktop", "problems": problems, "left": self._clean()}

    def _clean(self) -> list[str]:
        """Removes what the run provably made; returns what else it may have left, moved or lost."""
        for path in _entries(self.desktop) - self.before:
            self._remove(path)
        self._remove_folder(self.desktop / FOLDER)
        now = _entries(self.desktop)
        new = [path for path in now - self.before if path.parent == self.desktop or path.parent in self.before]
        gone = [path for path in self.before - now if path.parent == self.desktop]
        lost = FILES.keys() - self.removed - {path.name for path in now - self.before}
        left = [*sorted(path.relative_to(self.desktop).as_posix() for path in new),
                *sorted(f"{path.name} (was there before the run and is not now: moved, renamed or deleted)" for path in gone),
                *sorted(f"{name} (not found: moved elsewhere, renamed or deleted)" for name in lost)]
        if left:
            _say(f"The Desktop {self.desktop} is not as it was before the run: {'; '.join(left)}. Nothing here was removed, because the run did "
                 "not make it, somebody changed it, or an app holds it open. Look inside each one before you delete it")
        return left

    def _remove(self, path: Path) -> None:
        """A file that the run placed or that was made during it, with the task's name and the task's bytes."""
        about = _about(path)
        if about is None or not stat.S_ISREG(about.st_mode):
            return
        try:
            name = self.placed.get(_id(about)) or (path.name if path.name in FILES and _born(path) >= self.started else None)
            if name and path.read_bytes() == FILES[name]:
                path.unlink()
                self.removed.add(name)
        except (OSError, subprocess.SubprocessError) as error:  # such as a file that another app holds open
            _say(f"not removed: {path}: {error}")

    def _remove_folder(self, folder: Path) -> None:
        """The folder of the task, made during the run and empty now. A folder that got this name is older than the run."""
        about = _about(folder)
        if about is None or not stat.S_ISDIR(about.st_mode):
            return
        try:
            inside = list(folder.iterdir())
            if _born(folder) >= self.started and {path.name for path in inside} <= _SHELL_FILES:
                for path in inside:
                    path.unlink()
                folder.rmdir()
        except (OSError, subprocess.SubprocessError) as error:
            _say(f"not removed: {folder}: {error}")


def _take_back(place: Path, placed: dict[FileId, str]) -> None:
    """Also a file that was only half written."""
    for path in (place / name for name in placed.values()):
        try:
            if _id(path.lstat()) in placed:
                path.unlink()
        except OSError as error:
            _say(f"not removed, delete it by hand: {path}: {error}")


def _place_files() -> PlacedFiles:
    place = desktop()
    before, windows = _entries(place), folder_windows()
    placed: dict[FileId, str] = {}
    try:
        for name, data in FILES.items():
            with (place / name).open("xb") as file:
                placed[_id((place / name).lstat())] = name
                file.write(data)
        started = min((place / name).lstat().st_mtime for name in FILES)
        time.sleep(1.0)  # the Desktop shows a new file a moment later
    except BaseException:
        with without_ctrl_c():
            _take_back(place, placed)
        raise
    return PlacedFiles(place, before, placed, started, windows, ready=True, removed=set())


def moved_problems(place: Path) -> list[str]:
    folder = place / FOLDER
    problems = [f"{name} is still on the Desktop" for name in FILES if (place / name).exists()]
    if not folder.is_dir():
        return [f"there is no folder {FOLDER} on the Desktop", *problems]
    inside = {path.name for path in folder.iterdir()} - _SHELL_FILES
    problems += [f"{name} is missing in the folder" for name in FILES if name not in inside]
    problems += [f"{name} does not belong in the folder" for name in sorted(inside - FILES.keys())]
    files = [name for name in FILES if (folder / name).is_file()]
    problems += [f"{name} in the folder is not a file" for name in FILES if name in inside and name not in files]
    return problems + [f"{name} was changed" for name in files if (folder / name).read_bytes() != FILES[name]]
