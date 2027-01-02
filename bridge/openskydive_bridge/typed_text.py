from __future__ import annotations

import ast
import json
import re
import sys
from typing import Any

UNLESS_NO_KEYS = """try:
    {typed}
except ComputerUseError as error:
    if error.effect != "none" or "current keyboard layout" not in f"{{error}}":
        raise
    {pasted}"""
TAKEN = "clipboard data transferred to the target process; read to verify its effect."
NOT_CONFIRMED = "nothing confirmed that the text went in"
UNLESS_TAKEN = """pasted = {paste}
if not pasted.detail.endswith({taken}):
    raise ComputerUseError({{"code": "execution_unknown", "effect": "possible", "target": {target}, "detail": {said}}})"""
NOT_SELECTED = "Ctrl+A did not select the text of this field, so nothing was typed"
SELECT_ALL = """chosen = {target}.press_key("ctrl+a")
if {selected} not in (chosen.observation.text if chosen.observation else ""):
    chosen = {app}.read(view="tree", window={window}, full=True, until_text={selected}, timeout_ms=1000)
    if {selected} not in chosen.text:
        raise ComputerUseError({{"code": "input_unavailable", "effect": "none", "target": "Element {element}", "detail": {said}}})
"""
LINES = re.compile(r"[\t\r\n\u2028\u2029]")
_KEYLESS = re.compile(r"[^\n -?A-~]")


def quote(text: Any) -> str:
    return json.dumps(str(text), ensure_ascii=False)


def _on_linux() -> bool:
    return sys.platform.startswith("linux")


def may_paste(text: str) -> bool:
    return LINES.search(text) is not None or _on_linux() and text != ""


def pastes_slowly(act: str) -> bool:
    return _on_linux() and ".paste(" in act and (".type_text(" not in act or _KEYLESS.search(act) is not None)


def can_paste_over(replace: bool, field: bool, empty: bool) -> bool:
    return not replace or empty or field and (_on_linux() or sys.platform == "win32")


def entering(target: str, text: str, replace: bool, element: int | None, field: bool = True, empty: bool = False,
             window: int | None = 0, begins: str | None = None) -> str:
    text = re.sub("\r\n?", "\n", text) if _on_linux() else text
    typed = f"{target}.type_text({quote(text)}{', replace=True' if replace else ''})"
    pasted = f"{target}.paste({quote(text)})"
    if _on_linux():
        pasted = UNLESS_TAKEN.format(paste=pasted, taken=quote(TAKEN), said=quote(NOT_CONFIRMED),
                                     target=quote(f"Element {element}" if element is not None else "paste"))
    if replace and not empty:
        pasted = SELECT_ALL.format(target=target, app=target.partition(".")[0], window=window, element=element, said=quote(NOT_SELECTED),
                                   selected=quote(f"Text selection [{element}] (complete" + (
                                       "): [0, " if _on_linux() else f'; 1/1 ranges): position unknown; UTF-16; not collapsed; "{begins}'))) + pasted
    if LINES.search(text):
        return pasted
    over = may_paste(text) and can_paste_over(replace, field, empty)
    return UNLESS_NO_KEYS.format(typed=typed, pasted=pasted.replace("\n", "\n    ")) if over else typed


def as_typed(code: str) -> str:
    if "type_text" not in code or "except ComputerUseError as error" not in code:
        return code
    try:
        tree = ast.parse(code)
        body = [_typed(line) or line for line in tree.body]
        return code if body == tree.body else ast.unparse(ast.Module(body, []))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return code


def _typed(line: ast.stmt) -> ast.stmt | None:
    match line:
        case ast.Try(body=[ast.Expr(value=ast.Call(func=ast.Attribute(value=target, attr="type_text"),
                                                   args=[ast.Constant(value=str(text))], keywords=more))]):
            match target:
                case ast.Name():
                    element = None
                case ast.Call(func=ast.Attribute(value=ast.Name(), attr="element"), args=[ast.Constant(value=int(element))], keywords=[]):
                    pass
                case _:
                    return None
            window = re.search(r"\bwindow=(\d+), full=True, until_text=", ast.unparse(line))
            for empty in (False, True):
                written = ast.parse(entering(ast.unparse(target), text, bool(more), element, empty=empty,
                                             window=int(window[1]) if window else None)).body
                if len(written) == 1 and ast.dump(written[0]) == ast.dump(line):
                    return line.body[0]
    return None
