"""Check a single explicit macOS .txt destination against TextEdit's own AX tree.

Only use observations already shared with the agent. Never open a path from a request or a window.
"""
import ast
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
_PATH = re.compile(r"""(?<![a-zA-Z0-9_.:/])/(?:[^/\n"'`<>，。；！？]+/)*?[^/\n"'`<>，。；！？]+?\.txt(?![a-zA-Z0-9_/]|\.\w)""", re.I)
_WRITE = re.compile(r"新建|创建|写入|保存|存储|另存|\b(?:save|write|create)\b", re.I)
_APP = re.compile(r"""App: ["'](?:文本编辑|TextEdit)["']""")
_SHEET = re.compile(r"(?m)^[+~]?[ \t]*\d+ (?:表单|sheet) (?:保存|存储|Save)(?:,|$)")
_ALERT = re.compile(r"(?m)^[+~]?[ \t]*\d+ (?:表单|sheet) (?:\(reports focus\) )?(?:警告|Alert)(?:,|$)")
_DENIED = re.compile(r"未能将文稿.*(?:没有权限|无权)|(?:could not|couldn.t|can.t|cannot) be saved.*permission", re.I)
_DOCUMENT = re.compile(r"(?m)^[+~]?[ \t]*\d+ standard window .*?, Document: file://(/[^\n]*?)(?:, Actions:|$)")


_BODY = re.compile(r"(?:写入|内容为|\bwrite)\s*[：:]?\s*[“\"`「]([^”\"`」\n]+)[”\"`」]", re.I)
_PLAIN = re.compile(r"写入[ \t]+([a-zA-Z0-9]+(?: [a-zA-Z0-9]+)*)[ \t]*(?:并保存|[。！]|$)")
_EDITOR = re.compile(r"(?m)^[+~]?[ \t]*\d+ (?:文本输入区|text area) \([^\n)]*text-input[^\n)]*\) Value: (.*?), Actions:")


def _literal_body(text: str) -> str | None:
    # Only literal, single-line input. Free-form descriptions are for the model to check.
    match = _BODY.search(text) or _PLAIN.search(text)
    return match[1] if match else None


class TextEditSave:
    guidance = _GUIDANCE

    @classmethod
    def requested(cls, mode: str, text: str):
        if sys.platform != "darwin" or mode != "act" or not _WRITE.search(text):
            return None
        paths = set(_PATH.findall(text))
        if len(paths) != 1:
            return None
        return cls(paths.pop(), bool(re.search(r"[\u4e00-\u9fff]", text)), _literal_body(text))

    def __init__(self, path: str, chinese: bool, body: str | None):
        self.path = path
        self.chinese = chinese
        self.body = body
        self.body_matches = body is None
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
            target = unicodedata.normalize("NFC", self.path)
            # A whole path entered as a filename becomes :Library:demo.txt[.rtf].
            # A single tool call can open and dismiss Save before the first read.
            flattened = target.replace("/", ":")
            if PurePosixPath(actual).name in (flattened, flattened + ".rtf"):
                self.sheet = True
            if self.sheet:
                self.verified = actual == target
                editor = _EDITOR.search(text)
                self.body_matches = self.body is None or bool(editor and editor[1] == self.body)

    def refusal(self, code: str) -> str | None:
        if self.blocked:
            return "Not run: TextEdit denied this save. Stop and ask the user for a writable folder."
        if self.sheet and not self.verified and len(code) <= 16_000 and self.path in code:
            try:
                nodes = ast.walk(ast.parse(code))
            except (SyntaxError, ValueError, RecursionError):
                return None
            for node in nodes:
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr in {"type_text", "paste"} and node.args
                        and isinstance(node.args[0], ast.Constant) and node.args[0].value == self.path):
                    return "Not run: use Cmd+Shift+G for the folder and only the filename in Save As."
        return None

    def failure(self) -> str | None:
        if self.blocked:
            return ("没有权限保存到指定位置。请提供一个可写的文件夹。" if self.chinese else
                    "TextEdit denied permission to save here. Please choose a writable folder.")
        if self.sheet and not self.verified:
            return ("无法确认文件已保存到指定位置。请检查文件夹、文件名和扩展名。" if self.chinese else
                    "Could not verify the save location. Check the folder, filename and extension.")
        if self.sheet and not self.body_matches:
            return ("无法核实正文与要求完全一致，请检查大小写和内容。" if self.chinese else
                    "Could not verify the exact text. Check the content and capitalization.")
        return None
