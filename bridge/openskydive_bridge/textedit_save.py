"""Check a single explicit macOS .txt destination against TextEdit's own AX tree.

Only use observations already shared with the agent. Never open a path from a request or a window.
"""
import ast
import json
import posixpath
import re
import sys
import unicodedata
from pathlib import PurePosixPath
from urllib.parse import unquote

from .element_labels import MAX_TEXT, result_text

_GUIDANCE = (
    "If using macOS TextEdit, use plain text (check Format first). Preserve the exact case of the requested "
    "text and check it in the editor before saving. In Save, use Cmd+Shift+G to go to the parent "
    "folder, confirm the folder and enter only the basename in Save As. After Save read the window "
    "with view='tree', full=True. Check the Document: file URL including its extension and the body. "
    "A title or a changed screen alone proves nothing. On permission denial stop and ask for a writable "
    "folder. Never retry, elevate privileges or choose a different destination on your own."
)
# From the root or the home folder. In 桌面/demo.txt the slash is inside a path that starts with a folder's name.
_PATH = re.compile(r"""(?<![a-zA-Z0-9_.:/~])(?<!桌面|文稿|文档|下载|图片)~?/(?:[^/\n"'`<>，。；！？]+/)*?[^/\n"'`<>，。；！？]+?\.txt(?![a-zA-Z0-9_/]|\.\w)""", re.I)
_WRITE = re.compile(r"新建|创建|写入|保存|存储|另存|\b(?:save|write|create)\b", re.I)
_APP = re.compile(r"""App: ["'](?:文本编辑|TextEdit)["']""")
_SHEET = re.compile(r"(?m)^[+~]?[ \t]*\d+ (?:表单|sheet) (?:保存|存储|Save)(?:,|$)")
_ALERT = re.compile(r"(?m)^[+~]?[ \t]*\d+ (?:表单|sheet) (?:\(reports focus\) )?(?:警告|Alert)(?:,|$)")
_DENIED = re.compile(r"未能将文稿.*(?:没有权限|无权)|(?:could not|couldn.t|can.t|cannot) be saved.*permission", re.I)
_DOCUMENT = re.compile(r"(?m)^[+~]?[ \t]*\d+ standard window .*?, Document: file://(/[^\n]*?)(?:, Actions:|$)")


_QUOTED = r"[“\"`「](?P<words>[^”\"`」\n]+)[”\"`」]"
_BODY = re.compile(r"(?:写入|内容为|\bwrite)\s*[：:]?\s*" + _QUOTED, re.I)
_PLAIN = re.compile(r"写入[ \t]+(?P<words>[a-zA-Z0-9]+(?: [a-zA-Z0-9]+)*)[ \t]*(?:并保存|[。！]|$)")
# Only words that go on writing: with any other word between them, the next quote may be a name or a font.
_NEXT = re.compile(r"(?:[\s,，、;；.。&+]|and|then|write|below(?: it)?|under it"
                   r"|(?:on )?(?:the |a )?(?:(?:new|next|first|second|third|last) )?line(?: \d+)?"
                   r"|和|与|以及|然后|再|接着|后|写入|在?(?:换行|另起一行|下一行|第[一二三四五六七八九十\d]+行))*" + _QUOTED, re.I)
_MARKER = r"(?:(?:[-*•]|\d{1,2}[.)、])\s*)?"
# The driver quotes a value with a comma, and writes several lines as a block under the element.
_EDITOR = re.compile(r"(?m)^[+~]?[ \t]*\d+ (?:文本输入区|text area) \([^\n)]*text-input[^\n)]*\)"
                     r"(?: Value: (\"(?:[^\"\\\n]|\\.)*\"|[^\"\n][^\n]*?(?=, [A-Z][A-Za-z ]*: |$))|[^\n]*\n[ \t]*Value:((?:\n[ \t]*\| [^\n]*)+))")


def _literal_body(text: str) -> tuple[str, ...]:
    """The literal, single-line texts to write, in order. Free-form descriptions are for the model to check."""
    match = _BODY.search(text) or _PLAIN.search(text)
    parts = []
    while match and not _PATH.search(match["words"]):
        parts.append(match["words"])
        match = _NEXT.match(text, match.end())
    return tuple(parts)


def _quoted_from_the_body(request: str) -> list[str]:
    start = _BODY.search(request)
    quoted = re.findall(_QUOTED, request[start.start():]) if start else []
    return [words for words in quoted if not _PATH.search(words)]


def _body_pattern(parts: tuple[str, ...]) -> re.Pattern[str]:
    """One text exactly as asked; several in order, with only spaces, list marks or a word like "and" between them."""
    if len(parts) < 2:
        return re.compile("".join(map(re.escape, parts)))
    gap = r"[\s,，、;；.。]*(?:(?:and|和)\s*)?" + _MARKER + r"(?:(?<![a-zA-Z0-9])|(?![a-zA-Z0-9]))"
    return re.compile(_MARKER + gap.join(map(re.escape, parts)) + r"\s*")


def _shown(value: str) -> str:
    if value.startswith('"'):
        try:
            return str(json.loads(value))
        except ValueError:
            pass  # not the driver's quoting: compared as it is written
    return value


def _editor_text(tree: str) -> str | None:
    match = _EDITOR.search(tree)
    if match is None:
        return None
    if match[2] is None:
        return _shown(match[1])
    return "\n".join(_shown(line.split("| ", 1)[1]) for line in match[2].splitlines()[1:])


def _has_in_order(text: str, parts: list[str]) -> bool:
    at = 0
    for part in parts:
        found = text.find(part, at)
        if found < 0:
            return False
        at = found + len(part)
    return True


class TextEditSave:
    guidance = _GUIDANCE

    @classmethod
    def requested(cls, mode: str, text: str):
        if sys.platform != "darwin" or mode != "act" or not _WRITE.search(text):
            return None
        paths = _PATH.findall(text)
        if len({posixpath.expanduser(path) for path in paths}) != 1:
            return None
        return cls(paths[0], bool(re.search(r"[\u4e00-\u9fff]", text)), text)

    def __init__(self, path: str, chinese: bool, request: str):
        self.path = path  # as the person wrote it
        self.target = posixpath.expanduser(path)
        self.chinese = chinese
        self.body = _literal_body(request)
        self.quoted = _quoted_from_the_body(request)
        self.pattern = _body_pattern(self.body)
        self.shown: str | None = None  # the editor's text beside the last document path
        self.sheet = False
        self.verified = False
        self.blocked = False

    def saw(self, result) -> None:
        text = result_text(result)
        if len(text) > MAX_TEXT or not _APP.search(text):
            return
        if _SHEET.search(text):
            self.sheet = True
            self.verified = False
        if _ALERT.search(text) and _DENIED.search(text) and PurePosixPath(self.path).name in text:
            self.blocked = True
        if match := _DOCUMENT.search(text):
            actual = unicodedata.normalize("NFC", unquote(match[1]))
            target = unicodedata.normalize("NFC", self.target)
            # A whole path entered as a filename becomes :Library:demo.txt[.rtf].
            # A single tool call can open and dismiss Save before the first read.
            typed = unicodedata.normalize("NFC", self.path)
            flattened = {path.replace("/", ":") + ending for path in (typed, target) for ending in ("", ".rtf")}
            if PurePosixPath(actual).name in flattened:
                self.sheet = True
            if self.sheet:
                self.verified = actual == target
                self.shown = _editor_text(text)

    def _written(self) -> bool:
        if not self.body:
            return True
        if self.shown is None:
            return False
        # A later quote can be more text, or a name such as a font: then either reading is right.
        more = len(self.quoted) > len(self.body)
        return self.pattern.fullmatch(self.shown) is not None or (more and _has_in_order(self.shown, self.quoted))

    def refusal(self, code: str) -> str | None:
        if self.blocked:
            return "Not run: TextEdit denied this save. Stop and ask the user for a writable folder."
        if self.sheet and not self.verified and len(code) <= 16_000:
            try:
                nodes = ast.walk(ast.parse(code))
            except (SyntaxError, ValueError, RecursionError):
                return None
            for node in nodes:
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr in {"type_text", "paste"} and node.args
                        and isinstance(node.args[0], ast.Constant)
                        and node.args[0].value in (self.path, self.target)):
                    return "Not run: use Cmd+Shift+G for the folder and only the filename in Save As."
        return None

    def failure(self) -> str | None:
        if self.blocked:
            return ("没有权限保存到指定位置。请提供一个可写的文件夹。" if self.chinese else
                    "TextEdit denied permission to save here. Please choose a writable folder.")
        if self.sheet and not self.verified:
            return ("无法确认文件已保存到指定位置。请检查文件夹、文件名和扩展名。" if self.chinese else
                    "Could not verify the save location. Check the folder, filename and extension.")
        if self.sheet and not self._written():
            return ("无法核实正文与要求完全一致，请检查大小写和内容。" if self.chinese else
                    "Could not verify the exact text. Check the content and capitalization.")
        return None
