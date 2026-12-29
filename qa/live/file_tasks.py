"""Tasks from user reports that end in files: a Word document, an Excel workbook, three files moved into a folder.

Each task makes its own starting files and is judged by what is on the disk afterwards. The Office tasks need Word and Excel on
Windows, or DEMO_OFFICE=<path of LibreOffice's soffice>; the run records which app it used.
"""
from __future__ import annotations

import base64
import ctypes
import os
import posixpath
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import zipfile
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from xml.etree import ElementTree
from xml.sax.saxutils import escape

PARAGRAPHS = ("年度工作总结", "本年度部门完成了三个重点项目。", "客户满意度比去年提高了五个百分点。", "明年的重点是缩短交付周期。")
SENTENCE = "备注：本总结已于2026年12月29日经部门例会审议通过。"
COLUMNS = ("订单号", "产品名称", "区域", "金额")
SOURCE, TARGET, REGION = "销售", "结果", "华东"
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
    "excel-filter": f"In the spreadsheet window showing {WORKBOOK}, use the filter menu of the column {COLUMNS[2]} on the sheet {SOURCE} to show "
                    f"only the rows for {REGION}. Copy those rows, paste them into the empty sheet {TARGET}, then save the file in the same "
                    "format. Leave the filter on.",
    "move-files": f"On the Desktop, create a folder named {FOLDER} and move these three files from the Desktop into it: {', '.join(FILES)}.",
}
OPENING_S = 60.0
_SHELL_FILES = {"desktop.ini", ".DS_Store"}  # a file manager writes these into a folder it shows


class Work(Protocol):
    """One run's starting files, and the check after it."""

    @property
    def ready(self) -> bool: ...

    def finish(self) -> dict[str, object]: ...


def unavailable(task: str) -> str | None:
    """Why the task cannot run on this computer now, or None."""
    if task == "move-files":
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
        raise RuntimeError(f"the task {task} cannot run: {why}")
    if task == "move-files":
        return _place_files()
    app = office(task)
    assert app is not None  # unavailable() says so
    write, judge, name = {"word": (write_document, document_problems, DOCUMENT), "excel-filter": (write_workbook, workbook_problems, WORKBOOK)}[task]
    path = Path(tempfile.mkdtemp(prefix=f"{task}-", dir=scratch)).resolve() / name  # Office knows a file by its long path
    write(path)
    process, ready = open_file(app, path)
    return OpenedFile(app, path, process, ready, judge)


# ---------------------------------------------------------------- the office apps

@dataclass(frozen=True)
class App:
    name: str
    program: Path
    image: str | None  # the process that Microsoft Office shares between all its windows; None for a LibreOffice with its own profile


_OFFICE = {"word": ("Microsoft Word", "WINWORD.EXE"), "excel-filter": ("Microsoft Excel", "EXCEL.EXE")}
# Closed through its own interface: an Office that is killed with unsaved changes opens the next file beside a recovery pane.
_CLOSE = """$ErrorActionPreference = 'Stop'
trap { [Console]::OutputEncoding = [Text.Encoding]::UTF8; [Console]::Error.WriteLine($_.Exception.Message); exit 1 }
$file = [Runtime.InteropServices.Marshal]::BindToMoniker($env:QA_OFFICE_FILE)
$app = $file.Application
$file.Close($false)
$others = if ($app.Name -like '*Word*') { $app.Documents } else { $app.Workbooks }
if ($others.Count) { throw 'other files are open in it' }
$app.Quit()"""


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
    end = time.monotonic() + OPENING_S
    while time.monotonic() < end:
        if any(path.parent.glob("~$*")) or any(path.parent.glob(".~lock.*")):
            time.sleep(3.0)  # the window is drawn after the file is locked
            return process, True
        time.sleep(0.5)
    return process, False


def close_file(app: App, path: Path, process: subprocess.Popen[bytes]) -> bool:
    """Closes the app without saving. False when Office did not close: it may show a question, or hold a file of the person."""
    if app.image is None:
        _end_with_children(process)
        return True
    try:
        if process.poll() is None:
            closed = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _CLOSE], env={**os.environ, "QA_OFFICE_FILE": str(path)},
                                    capture_output=True, encoding="utf-8", errors="replace", timeout=60)
            if closed.returncode:
                raise subprocess.SubprocessError(closed.stderr)
        process.wait(timeout=30)
    except subprocess.SubprocessError as error:
        _say(f"{app.name} was not closed, close it by hand: {error}")
        return False
    return True


def _say(text: str) -> None:
    print(text.strip(), file=sys.stderr, flush=True)


def _end_with_children(process: subprocess.Popen[bytes]) -> None:
    """soffice is a launcher: the app is its child."""
    if process.poll() is None:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, check=True)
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
    found = []
    for paragraph in document.iter(f"{_W}p"):
        text = "".join(part.text or "" for part in paragraph.iter(f"{_W}t")).strip()
        style, own = _value(paragraph, f"{_W}pPr/{_W}pStyle"), _centered(paragraph)
        if text:
            found.append((text, style in styles and styles[style].name == "title", _style_centers(styles, style) if own is None else own))
    texts = tuple(text for text, _, _ in found)
    problems = []
    if texts[:len(PARAGRAPHS)] != PARAGRAPHS:
        problems.append(f"the first four paragraphs are not the ones it started with: {texts[:len(PARAGRAPHS)]}")
    if [titled for _, titled, _ in found] != [n == 0 for n in range(len(found))]:
        problems.append("the first paragraph, and no other, should have the style Title")
    if [centered for _, _, centered in found] != [n == 0 for n in range(len(found))]:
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
    kinds = {"xl/workbook.xml": "spreadsheetml.sheet.main", **{f"xl/worksheets/sheet{n}.xml": "spreadsheetml.worksheet" for n in (1, 2)}}
    _package(path, "xl/workbook.xml", kinds, [("worksheet", f"worksheets/sheet{n}.xml") for n in (1, 2)], {
        "xl/workbook.xml": f'<workbook xmlns="{_S[1:-1]}" xmlns:r="{_OFFICE_NS}"><sheets>{sheets}</sheets></workbook>',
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


def _rows(file: zipfile.ZipFile, name: str) -> list[_Row]:
    """A sheet's rows that hold anything, without their empty cells."""
    book = ElementTree.fromstring(file.read("xl/workbook.xml"))
    ids = {sheet.get("name"): sheet.get(f"{{{_OFFICE_NS}}}id") for sheet in book.iter(f"{_S}sheet")}
    parts = {link.get("Id"): link.get("Target", "") for link in ElementTree.fromstring(file.read("xl/_rels/workbook.xml.rels"))}
    sheet, texts = ElementTree.fromstring(file.read(posixpath.join("xl", parts[ids[name]]).lstrip("/"))), _texts(file)
    rows = [_Row(row.get("hidden") in ("1", "true"), tuple(filter(None, (_cell(cell, texts).strip() for cell in row.iter(f"{_S}c")))))
            for row in sheet.iter(f"{_S}row")]
    return [row for row in rows if row.values]


def workbook_problems(path: Path) -> list[str]:
    """What is not as the task asks; empty when all of it is. The copied rows may have the header above them."""
    try:
        with zipfile.ZipFile(path) as file:
            source, target = _rows(file, SOURCE), _rows(file, TARGET)
    except _UNREADABLE as error:
        return [f"the workbook cannot be read: {error}"]
    orders = [tuple(map(str, row)) for row in SALES]
    wanted = Counter(row for row in orders if row[2] == REGION)
    problems = []
    if [row.values for row in source] != [COLUMNS, *orders]:
        problems.append(f"the rows of the sheet {SOURCE} were changed")
    elif [row.values for row in source[1:] if not row.hidden] != [row for row in orders if row[2] == REGION]:
        problems.append(f"the filter of the sheet {SOURCE} does not show the rows of {REGION} alone")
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
    if sys.platform != "linux" or (shutil.which("xdg-user-dir") and any(map(shutil.which, ("nautilus", "nemo", "dolphin", "thunar", "pcmanfm")))):
        return None
    return "no Desktop folder and file manager to move files with"


def _taken() -> str | None:
    here = [name for name in (*FILES, FOLDER) if (desktop() / name).exists()]
    return f"already on the Desktop, move it away first: {', '.join(here)}" if here else None


def _shell_windows(then: str) -> str:
    shown = "(New-Object -ComObject Shell.Application).Windows() | Where-Object { $_.FullName -like '*\\explorer.exe' }"
    return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", f"$ErrorActionPreference = 'Stop'; {shown} | {then}"],
                          capture_output=True, text=True, check=True, timeout=60).stdout


def folder_windows() -> frozenset[int]:
    """The open Explorer windows; empty on other systems, where the file manager's windows stay open after a run."""
    return frozenset(map(int, _shell_windows("ForEach-Object { $_.HWND }").split())) if sys.platform == "win32" else frozenset()


def close_folder_windows(before: frozenset[int]) -> None:
    """Closes the Explorer windows that the run opened, so that the next run starts as this one did."""
    try:
        if sys.platform == "win32" and folder_windows() - before:
            _shell_windows(f"Where-Object {{ $_.HWND -notin @({','.join(map(str, before))}) }} | ForEach-Object {{ $_.Quit() }}")
    except subprocess.SubprocessError as error:
        _say(f"Explorer windows of the run were not closed: {error}")


def _remove(path: Path) -> None:
    """A file that another app holds open stays, and the run's record names it."""
    try:
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
    except OSError as error:
        _say(f"not removed: {path}: {error}")


@dataclass(frozen=True)
class PlacedFiles:
    desktop: Path
    before: frozenset[str]  # the names on the Desktop without the task's own
    windows: frozenset[int]
    ready: bool

    def finish(self) -> dict[str, object]:
        problems = moved_problems(self.desktop)
        close_folder_windows(self.windows)
        return {"kind": "the files on the Desktop", "problems": problems, "left": self._clean()}

    def _clean(self) -> list[str]:
        """Removes what the task made, and folders of the run that are then empty; returns the run's other new names."""
        def new() -> list[Path]:
            return [path for path in self.desktop.iterdir() if path.name not in self.before]

        folders = [path for path in new() if path.is_dir() and not path.is_symlink()]
        for path in (folder / name for folder in (self.desktop, *folders) for name in FILES):
            if path.is_file() and path.read_bytes() == FILES[path.name]:
                _remove(path)
        for folder in folders:
            if {path.name for path in folder.iterdir()} <= _SHELL_FILES:
                _remove(folder)
        left = sorted(path.name for path in new())
        if left:
            _say(f"left on the Desktop by the run, look at it and remove it by hand: {', '.join(left)}")
        return left


def _place_files() -> PlacedFiles:
    place = desktop()
    before, windows = frozenset(path.name for path in place.iterdir()), folder_windows()
    for name, data in FILES.items():
        (place / name).write_bytes(data)
    time.sleep(1.0)  # the Desktop shows a new file a moment later
    return PlacedFiles(place, before, windows, ready=True)


def moved_problems(place: Path) -> list[str]:
    folder = place / FOLDER
    problems = [f"{name} is still on the Desktop" for name in FILES if (place / name).exists()]
    if not folder.is_dir():
        return [f"there is no folder {FOLDER} on the Desktop", *problems]
    inside = {path.name for path in folder.iterdir()} - _SHELL_FILES
    problems += [f"{name} is missing in the folder" for name in FILES if name not in inside]
    problems += [f"{name} does not belong in the folder" for name in sorted(inside - FILES.keys())]
    return problems + [f"{name} was changed" for name in FILES if name in inside and (folder / name).read_bytes() != FILES[name]]
