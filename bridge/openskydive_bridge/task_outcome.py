"""Check observable goals against driver output, independently of the model's final prose.

Only handle unambiguous forms. Never use an observation to grant permission or replay input.
"""
import ast
import re
import sys

from .element_labels import MAX_TEXT, result_text

_BOX = re.compile(r'\b(\d{1,8}) \[([ xX✓])\] checkbox ([^,|\n]{1,100})')
_POPUP = re.compile(r'\bpop up button ([^,|\n]{1,100}), Value: ([^,|\n]{1,100})')
_FIELD = re.compile(r'\btext field (?:\([^\n)]{1,100}\) )?([^,|\n]{1,80}), Value: ([^|\n]{0,500}?)(?=, Actions:|$)', re.M)
_SAVE_BUTTON = re.compile(r'\b(\d{1,8}) (?:button|按钮) (?:保存|另存为|save(?: as)?)(?=$|[, …|])', re.I | re.M)
_SAVE = re.compile(r'^(?:button|按钮|menu item) (?:保存|另存为|save(?: as)?)(?:$|[, …])', re.I | re.M)
_EDIT = re.compile(r'替换|改为|修改|填写|填入|输入|\b(?:edit|replace|fill|type)\b', re.I)
_CALC = re.compile(r'(?<![.\d])(\d{1,10}|当前(?:显示的)?(?:数字|数值|结果))\s*(加|减|乘以|[+×*-])\s*(\d{1,10})(?![.\d])')
_DIGIT = re.compile(r'\b(\d{1,8}) (?:button|按钮) ([0-9])(?=\s|,|$)')
_DIGIT_TITLE = re.compile(r'(?:点击|按下|click|press)\s*(?:数字键?|digit|button)?\s*[“"]?([0-9])[”"]?\s*(?:按钮)?[.。]?', re.I)
_DISPLAY = re.compile(r'^[+~]?\s*\d+ text ([-+×*0-9,]+)\s*$', re.M)
_OP = {"加": "+", "减": "-", "乘以": "×", "*": "×"}


class TaskOutcome:
    def __init__(self, request: str, shared_app: str | None = None):
        self.shared_app = shared_app
        self.request = request
        self.edit_only = bool(_EDIT.search(request) and (
            not re.search(r'保存|存储|\bsave\b', request, re.I)
            or re.search(r'不要保存|别保存|do not save', request, re.I)))
        self.targets: dict[str, bool] = {}
        self.boxes: dict[str, str] = {}
        self.save_ids = set()
        self.blocked_save = False
        self.wants_check = bool(re.search(r'勾选|选中|取消选择', request))
        self.require_box = bool(re.search(r'^(?:请)?(?:取消)?勾选|否则选中它', request))
        self.saw_box = False
        self.saw_field = False
        self.literal = re.search(r'(?:替换为|改为|填写为)[“"]([^”"\n]{1,400})[”"]', request)
        if not self.literal:
            self.literal = re.search(r'(?:改为|替换为)(?:纯)?英文\s+([A-Za-z]+(?: [A-Za-z]+)*)(?=[（，。]|$)', request)
        self.active = (self.edit_only or self.wants_check or self.literal is not None
                       or bool(re.search("计算器|切换到|改成|改为|设为", request)))
        calculations = _CALC.findall(request) if "计算器" in request else []
        self.calc = calculations[0] if len(calculations) == 1 else None
        self.digits: dict[str, str] = {}
        self.start = None
        self.chinese = bool(re.search(r'[一-龥]', request))

    def saw(self, result) -> None:
        if not self.active:
            return
        text = result_text(result)
        if len(text) > MAX_TEXT:
            return
        for part in re.split(r'(?m)(?=^(?:Window \d+[:,]|App: ))', text):
            if "Tree:" not in part:
                continue
            if "Tree: full" in part:
                self.digits.clear()
                self.boxes.clear()
                self.save_ids.clear()
            if self.edit_only:
                self.save_ids.update(_SAVE_BUTTON.findall(part))
            if self.literal:
                for name, value in _FIELD.findall(part):
                    if name.strip() and name.strip() in self.request[:self.literal.start()]:
                        self.saw_field = True
                        self.targets[name] = self.literal[1] == value
            if self.calc and re.search(r'App: "(?:计算器|Calculator)"', part):
                self.digits.update(_DIGIT.findall(part))
                self._calculator(part)
            for number, mark, name in _BOX.findall(part):
                label = name.strip()
                if not label or label not in self.request:
                    continue
                want = self._desired(label)
                if want is not None:
                    self.targets[label] = (mark != " ") == want
                    self.saw_box = True
                    self.boxes[number] = label
            for name, value in _POPUP.findall(part):
                if not name.strip() or name.strip() not in self.request:
                    continue
                match = re.search(re.escape(name.strip()) + r'(?:改为|改成|切换到|设为)([^，。！？,\s]+)', self.request)
                if match:
                    self.targets[name] = match[1] == value.strip()

    def _desired(self, label: str) -> bool | None:
        if re.search(r'(?:不要|别|是否)勾选', self.request):
            return None
        if '取消勾选' + label in self.request:
            return False
        name = re.escape(label)
        if re.search(r'(?:勾选|选中)\s*[“"]?' + name, self.request):
            return True
        if re.search(name + r'[^。！？]{0,48}(?:否则|若未选中|如果没选)[，, ]*(?:请)?(?:选中|勾选)', self.request):
            return True
        return None

    def _calculator(self, part: str) -> None:
        values = [s.replace(',', '') for s in _DISPLAY.findall(part.replace('\u200e', ''))]
        if not values:
            return
        left, op, right = self.calc
        if not left.isdigit():
            if self.start is None and values[-1].isdigit() and len(values[-1]) <= 12:
                self.start = values[-1]
            left = self.start
        self.targets["calculation"] = False
        if left is None or len(values) < 2:
            return
        op = _OP.get(op, op)
        a, b = int(left), int(right)
        answer = {"+": a + b, "-": a - b, "×": a * b}[op]
        self.targets["calculation"] = values[-2:] == [left + op + right, str(answer)]

    def _wrong_digit(self, calls, title: str) -> str | None:
        """Reject a contradictory literal calculator target. Never rewrite a click or run it here."""
        if not self.calc or not self.digits or len(self.digits) > 20:
            return None
        left, _, right = self.calc
        expected = (left if left.isdigit() else "") + right
        named = _DIGIT_TITLE.fullmatch(title.strip()) if len(calls) == 1 else None
        for call in calls:
            target = call.func.value
            if not (isinstance(target, ast.Call) and isinstance(target.func, ast.Attribute)
                    and target.func.attr == "element" and target.args and isinstance(target.args[0], ast.Constant)):
                continue
            number = str(target.args[0].value)
            digit = self.digits.get(number)
            if digit and (digit not in expected or (named and named[1] != digit)):
                choices = ", ".join(f"{n}={v}" for n, v in self.digits.items() if v in expected)
                return (f"Not run: element {number} is digit {digit}, inconsistent with the requested input. "
                        f"Last observed IDs and digits: {choices}. Read the current tree before retrying.")
        return None

    def refusal(self, code: str, labels: str, title: str = "") -> str | None:
        if not (self.edit_only or self.boxes or self.digits) or len(code) > 16000:
            return None
        if not re.search(r'\.(?:click|perform_action|press_key)\s*\(', code):
            return None
        try:
            tree = ast.parse(code)
        except (SyntaxError, ValueError, RecursionError):
            return None
        hits_save = any(n in self.save_ids for n in re.findall(r'\.element\(\s*(\d{1,8})\s*[,)]', code))
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Attribute) and node.func.attr in ("click", "perform_action", "press_key")]
        if reason := self._wrong_digit(calls, title):
            return reason
        for call in calls:
            if self.edit_only and (hits_save or _SAVE.search(labels) or re.search(
                    r'''\.element\(\s*['"](?:保存|save)['"]|(?:cmd|command|ctrl|control)\+s\b''', code, re.I)):
                self.blocked_save = True
                return "Not run: only edit the requested field. Do not save. Read the field again to verify."
            target = call.func.value
            if (sys.platform == "darwin" and call.func.attr == "click" and isinstance(target, ast.Call)
                    and isinstance(target.func, ast.Attribute) and target.func.attr == "element"
                    and target.args and isinstance(target.args[0], ast.Constant)
                    and str(target.args[0].value) in self.boxes):
                return ('Not run: read the checkbox again. Only if its state differs from the request, '
                        'use .perform_action("AXPress") on that checkbox, then read the full tree to verify.')
        return None

    def failure(self) -> str | None:
        if self.blocked_save:
            return ("已阻止未要求的保存，请核对编辑内容。" if self.chinese else
                    "An unrequested save was blocked. Check the edited text.")
        if self.calc and not self.targets.get("calculation"):
            return "未能核实计算器中的算式和结果。"
        if self.require_box and not self.saw_box:
            return "未能核实复选框状态。"
        if self.literal and not self.saw_field and "替换为" in self.request and "栏" in self.request:
            return "未能核实编辑后的字段值。"
        if not all(self.targets.values()):
            return "未能核实所有字段和选项都已按要求设置。"
        return None
