"""Check observable goals against driver output, independently of the model's final prose.

Only handle unambiguous forms. Never use an observation to grant permission or replay input.
"""
import ast
import copy
import re
import sys
from collections import Counter
from typing import NamedTuple

from .element_labels import MAX_TEXT, result_text
from .voice_numbers import han_digits, joined_signs

_BOX = re.compile(r'\b(\d{1,8}) \[([ xX✓])\] checkbox ([^,|\n]{1,100})')
_POPUP = re.compile(r'\bpop up button ([^,|\n]{1,100}), Value: ([^,|\n]{1,100})')
_FIELD = re.compile(r'\btext field (?:\([^\n)]{1,100}\) )?([^,|\n]{1,80}), Value: ([^|\n]{0,500}?)'
                    r'(?=, (?:Selected text|Actions):|$)', re.M)
_EDIT = re.compile(r'替换|改为|改成|换成|填成|填为|修改|编辑|填写|填入|输入|写入|勾选|选中|取消选择|(?:方式|选项|下拉框)(?:切换到|设为)'
                   r'|\b(?:edit|replace|fill|type|check|uncheck)\b', re.I)
_ACTIONS = {
    "save": r'保存|另存为|存储|\bsave\b',
    "submit": r'提交|\bsubmit\b',
    "send": r'发送|\bsend\b',
    "overwrite": r'覆盖|\boverwrite\b',
}
_BUTTON = re.compile(r'(?:^|\b(\d{1,8}) )(?:button|按钮|menu item) ([^,|\n]{1,80})', re.I | re.M)
_VERB = "(?:" + "|".join(_ACTIONS.values()) + ")"
_CLICK = r'\s*(?:点击?|按下|click)?\s*[“"]?'
# A single negation can govern several actions: "不要提交或发送", "don't save or submit".
_NEGATIVE = (r"(?:不(?:要|用|能|必|需要|允许)?|别|禁止|勿|不要再|do not|don['’]t|without|never)"
             + r'(?:' + _CLICK + _VERB + r'[”"]?\s*(?:、|或者|或|以及|和|与|and|or)){0,3}' + _CLICK)
_QUOTED_TEXT = re.compile(r'[“"](?!\s*' + _VERB + r'\s*[”"])[^”"\n]*[”"]', re.I)
_NOT = re.compile(r"[不别勿没]|禁止|\b(?:not|never|no|without)\b|n['’]t\b", re.I)
_SAVE_KEY = re.compile(r'(?:cmd|command|ctrl|control)\+(?:shift\+)?s\b', re.I)
_ACTION_ONLY = re.compile(r"(?:(?:but|and|then|now|please|但|也|请|并且?|然后|现在|再)\s*)*(?:" + _NEGATIVE + "|" + _CLICK + ")" + _VERB
                          + r'[”"]?\s*(?:it|them|它|吧|了|按钮|button)?', re.I)
_ENTERED_TEXT = re.compile(r'(改成|改为|替换为|换成|填成|填为|填写为|输入|填写|填入|写入|type|fill)\s*[“"][^”"\n]*[”"]', re.I)


def _actions(label: str, saving: bool) -> set[str]:
    # macOS uses Replace on the file overwrite sheet, but editors also have a text Replace button.
    if saving and re.fullmatch(r'替换|取代|replace', label.strip(), re.I):
        return {"overwrite"}
    # A single button can both save and submit.
    parts = re.split(r'\s*(?:并且|并|和|及|&|/|\band\b)\s*', label.strip(), flags=re.I)
    return {name for name, pattern in _ACTIONS.items() if any(re.match(pattern, part, re.I) for part in parts)}
_CALC = re.compile(r'(?<![.\d-])(\d{1,10}|当前(?:显示的)?(?:数字|数值|结果))\s*(加|减|乘以?|[+×*-])\s*(\d{1,10})(?![.\d])')
_DIGIT = re.compile(r'\b(\d{1,8}) (?:button|按钮) ([0-9])(?=\s|,|$)')
_OPERATOR = re.compile(r'\b(\d{1,8}) (?:button|按钮) (?:加|减|乘|[+×−-])(?=\s|,|$)')
_EQUALS = re.compile(r'\b(\d{1,8}) (?:button|按钮) (?:等于|=|Equals)(?=\s|,|$)')
_DIGIT_TITLE = re.compile(r'(?:点击|按下|click|press)\s*(?:数字键?|digit|button)?\s*[“"]?([0-9])[”"]?\s*(?:按钮)?[.。]?', re.I)
_DISPLAY = re.compile(r'^[+~]?[ \t]*\d+ text ([-+×*0-9,.\u00a0\u202f]+)[ \t]*$', re.M)
# Only remove separators from complete thousands groups. A comma can be a decimal mark.
_GROUP = re.compile(r'(?<![\d.,\u00a0\u202f])\d{1,3}([,\u00a0\u202f])\d{3}(?:\1\d{3})*(?![\d.,\u00a0\u202f])')
_CALC_TEXT = re.compile(r'^[+~]?[ \t]*\d+ text ([^\n]*\d[^\n]*?)[ \t]*$', re.M)
_HAN = "[零〇一二两三四五六七八九十百千万]+"
_THEN = r"(?:(?:再|然后|接着)\s*)*"
_SIGN = r"(?:[-+−×*xX÷/]|[加减][上去掉]?|[乘除]以?)[\s(（]*[-−负]?"
# Digits, or a Chinese numeral that is a number by itself: not the 一 in 一共 or 加一行.
_FIGURE = (r"(?:\d+(?:[.,]\d+)*|当前(?:显示的)?(?:数字|数值|结果)"
           rf"|{_HAN}(?:点{_HAN})?(?=$|[^一-龥]|[加减乘除再的是得吧吗呢]|然后|接着|等于))")
_LONGER = re.compile(rf"{_FIGURE}[\s)）]*{_SIGN}{_FIGURE}(?:[\s)）]*(?:[,，]\s*)?{_THEN}{_SIGN}{_FIGURE})+")
_OP = {"加": "+", "减": "-", "乘以": "×", "乘": "×", "*": "×"}


# Don't split quoted text (which can itself look like an instruction) or a number like 1,000.
_BOUNDARY = re.compile(r'[“"][^”"\n]*[”"]|[。；;！？!?\n]|(?<!\d)[,，]|[,，](?!\d)'
                       r'|(?:并且?|然后|后再?|再)(?=把|将|取消|勾选|选中|点击|保存|提交|发送)')
_SET = re.compile(r'(?:把|将)?\s*([“"][^”"\n]{1,100}[”"](?:栏|字段|输入框)?|[^“”"\n]{1,100}?)'
                  r'(?:里?的(?:原有?|旧)?(?:内容|值|文字))?(?:全部)?\s*'
                  r'(替换为|改为|改成|换成|填写为|填成|填为|填入|切换到|设为)\s*'
                  r'(?:[“"]([^”"\n]{1,400})[”"]|(?:纯)?英文\s+([A-Za-z ]+)(?:（[^）]*）)?|([^“”"\n]{1,400}))')
_CHECK = re.compile(r'(取消\s*)?(勾选|选中|选择)\s*(.{1,400}?)(?:复选框)?')
_IF_UNCHECKED = re.compile(r'(?:如果|若)?(.{1,100}?)(?:已选中|已勾选|若未选中|如果没选)')


class _Longer(NamedTuple):
    """A calculation that goes on beside the one sum the check can read, as in 1+2+3 or 3+(37+48)."""
    digits: str
    others: frozenset[str]  # its numbers besides the two of the sum
    in_one: bool  # written as one expression, so that another part of it can come first


def _arithmetic(words: str) -> str:
    # Keep decimals and signed operands out of the unsigned key hint. 点一下 means click.
    expression = han_digits(words.replace("点一下", "点击"))
    return joined_signs(re.sub(r"(?<=\d)点(?=\d)", ".", expression))


def _ungrouped(text: str) -> str:
    return _GROUP.sub(lambda m: m[0].replace(m[1], ""), text)


def _longer(request: str, calc: tuple[str, str, str] | None) -> _Longer | None:
    for match in _LONGER.finditer(request):
        expression = _arithmetic(match[0])
        if calc in _CALC.findall(expression):
            others = Counter(re.findall(r"\d+(?:\.\d+)?", _ungrouped(expression))) - Counter(calc)
            in_one = re.search(r"[,，](?!\d)|再|然后|接着", expression) is None
            return _Longer(expression, frozenset(others), in_one)
    return None


def _clauses(request: str):
    start = 0
    for match in _BOUNDARY.finditer(request):
        if match[0][0] not in '“"':
            yield request[start:match.start()].strip()
            start = match.end()
    yield request[start:].strip()


def _form_goals(request: str) -> tuple[dict[str, str], dict[str, bool], set[str]]:
    """Collect named edits before looking at the screen, including controls that may be missing."""
    edits, checks, required = {}, {}, set()
    for clause in _clauses(request):
        clause = re.sub(r'^(?:并且?|然后|再|先|接着)?(?:请)?(?:帮我)?(?:在表单[里中])?\s*', '', clause)
        if clause.startswith(('不要', '别', '勿', '禁止', '是否', '只读', '查看', '检查')):
            continue
        if box := _CHECK.fullmatch(clause):
            for item in re.split(r'(?<=[”"])\s*(?:和|以及|与|、)\s*(?=[“"])', box[3]):
                name = item.strip(' “”"')
                checks[name] = not box[1]
                # Selecting files or text isn't necessarily a checkbox operation.
                if box[2] == '勾选':
                    required.add('box:' + name)
        elif edit := _SET.fullmatch(clause):
            name = re.sub(r'[“”"]', '', edit[1].strip())
            value = edit[3] or (edit[4] or edit[5]).strip()
            edits[name] = value
            if (name.endswith(('栏', '字段', '输入框', '备注', '方式', '选项', '下拉框'))
                    or edit[2].startswith('填') or edit[1].startswith(('“', '"'))):
                required.add('edit:' + name)
        elif (condition := _IF_UNCHECKED.match(clause)) and re.search(
                r'(?:否则|若未选中|如果没选)[，, ]*(?:请)?(?:选中|勾选)', request):
            name = condition[1].strip(' “”"')
            checks[name] = True
            required.add('box:' + name)
    if required:
        required.update('edit:' + name for name in edits)
    return edits, checks, required


def _label(name: str) -> str:
    return re.sub(r'(?:栏|字段|输入框)$', '', name)


def actions_in(words: str) -> tuple[set[str], set[str]]:
    """The actions these words forbid, and those they name without forbidding them."""
    # Text being entered (for example “保存”) is not an instruction to press a button.
    instruction = _ENTERED_TEXT.sub(r'\1', words)
    denied = {name for name, pattern in _ACTIONS.items()
              if re.search(_NEGATIVE + f"(?:{pattern})", instruction, re.I)}
    return denied, {name for name, pattern in _ACTIONS.items() if re.search(pattern, instruction, re.I)} - denied


def commands_in(change: str) -> str:
    """The words of a change without its quoted texts, unless the quote is just the name of an action."""
    return _QUOTED_TEXT.sub('""', change)


def _allowed_by(words: str) -> set[str]:
    """The actions named with no negation beside them: "I told you not to send it" allows nothing."""
    return {name for clause in _clauses(words) if not _NOT.search(clause) for name in actions_in(clause)[1]}


def only_actions(words: str) -> bool:
    """Whether the words do no more than allow or forbid actions, so that every value asked for before still counts."""
    return all(not clause or _ACTION_ONLY.fullmatch(clause) for clause in _clauses(words))


class TaskOutcome:
    def __init__(self, request: str, shared_app: str | None = None):
        self.shared_app = shared_app
        self.request = ""
        self.forbidden: set[str] = set()
        self.named: set[str] = set()
        self.editing = False
        self.actions: dict[str, set[str]] = {}
        self.blocked_action = ""
        self.overwrite = False
        self._drop_values()
        self._take_actions(request, request)
        self._take_values(request)

    def _drop_values(self) -> None:
        self.edits: dict[str, str] = {}
        self.checks: dict[str, bool] = {}
        self.targets: dict[str, bool] = {}
        self._owners: dict[str, str] = {}
        self.boxes: dict[str, str] = {}
        self._take_sum("")

    def _take_sum(self, words: str) -> None:
        calculations = _CALC.findall(_arithmetic(words)) if "计算器" in words else []
        self.calc = calculations[0] if len(calculations) == 1 else None
        self.longer = _longer(words, self.calc)
        self.targets.pop("calculation", None)
        self.digits: dict[str, str] = {}
        self.equals: set[str] = set()
        self.operators: set[str] = set()
        self.pending = ""
        self.expression = ""
        self.start = None

    def _take_actions(self, words: str, commands: str) -> None:
        """Add the request, or a change to it: the newest words about an action count."""
        denied, named = actions_in(commands)
        self.forbidden = self.forbidden - _allowed_by(commands) | denied
        self.named = (self.named | named) - self.forbidden
        self.editing = self.editing or _EDIT.search(_ENTERED_TEXT.sub(r'\1', words)) is not None
        self.restricted = self.forbidden | (_ACTIONS.keys() - self.named if self.editing else set())
        self.save_requested = bool(self.named & {"save", "overwrite"})
        if self.save_requested and "overwrite" not in self.forbidden:
            self.restricted.discard("overwrite")
        if self.blocked_action not in self.restricted:
            self.blocked_action = ""

    def _take_values(self, words: str) -> None:
        """Add the request, or a change to it: the newest words about a field, a box or a sum count."""
        edits, checks, required = _form_goals(words)
        labels = set(map(_label, edits))
        for name in [name for name in self.edits if _label(name) in labels]:
            del self.edits[name]
            self.targets.pop("edit:" + name, None)
        self.edits.update(edits)
        self.checks.update(checks)
        self.targets.update(dict.fromkeys(required, False))
        if "计算器" in words:
            self._take_sum(words)
        self.request = f"{self.request}\n{words}".strip()
        self.active = any((self.restricted, self.save_requested, self.edits, self.checks, "计算器" in self.request))
        self.chinese = bool(re.search(r'[一-龥]', self.request))

    def after(self, change: str) -> "TaskOutcome":
        """The check of the same task once the person has changed it. Other words can revise any value asked for before."""
        changed = copy.deepcopy(self)
        if not self._keeps_values(change):
            changed._drop_values()
        changed._take_actions(change, commands_in(change))
        changed._take_values(change)
        return changed

    @staticmethod
    def _keeps_values(change: str) -> bool:
        """Whether every clause names an action or a control, so that none can revise another value."""
        for clause in filter(None, _clauses(change)):
            if not _ACTION_ONLY.fullmatch(clause) and not _form_goals(clause)[2]:
                return False
        return True

    def needs_readback(self) -> bool:
        return bool(self.targets or self.edits)

    def saw(self, result, *, final: bool = False) -> None:
        if not self.active:
            return
        text = result_text(result)
        # A full window replaces old observations. Deltas only update the controls they include.
        # An empty final read must not certify a state seen before the last action.
        if final:
            self.targets = dict.fromkeys(self.targets, False)
        if len(text) > MAX_TEXT:
            return
        # Keep the first member window with its tree. Later windows still start separate parts.
        text = re.sub(r'(?m)^(Tree: (?:full|diff)\n)Window \d+:.*; window=\d+\n', r'\1', text)
        refreshed = set()
        for part in re.split(r'(?m)(?=^(?:Window \d+[:,]|App: ))', text):
            if "Tree:" not in part:
                continue
            header = re.search(r'App: "([^"\n]+)"', part.split("Tree:", 1)[0])
            app = header[1] if header else self.shared_app or ""
            if "Tree: full" in part:
                if app not in refreshed:
                    refreshed.add(app)
                    for target, owner in self._owners.items():
                        if owner == app:
                            self.targets[target] = False
                self.digits.clear()
                self.equals.clear()
                self.operators.clear()
                self.boxes.clear()
                self.actions.clear()
            if self.restricted or self.save_requested:
                for number, name in _BUTTON.findall(part):
                    if number and (effects := _actions(name, self.save_requested)):
                        self.actions[number] = effects
            if self.edits:
                values = {name.strip(): value for name, value in _FIELD.findall(part)}
                values.update((name.strip(), value.strip()) for name, value in _POPUP.findall(part))
                # Generic changes (e.g. volume or font size) alone don't establish a form.
                if self.edits.keys() & values.keys():
                    for name in self.edits:
                        self.targets.setdefault("edit:" + name, False)
                for name, expected in self.edits.items():
                    # "城市栏" can refer to "城市", but prefer an exact control named "城市栏".
                    label = name if name in values else _label(name)
                    if label in values:
                        self._owners["edit:" + name] = app
                        self.targets["edit:" + name] = values[label] == expected
            if self.calc and re.search(r'App: "(?:计算器|Calculator)"', part):
                self.digits.update(_DIGIT.findall(part))
                self.equals.update(_EQUALS.findall(part))
                self.operators.update(_OPERATOR.findall(part))
                self._owners["calculation"] = app
                self._calculator(part)
            for number, mark, name in _BOX.findall(part):
                label = name.strip()
                want = self.checks.get(label)
                if want is not None:
                    self._owners["box:" + label] = app
                    self.targets["box:" + label] = (mark != " ") == want
                    self.boxes[number] = label

    def _calculator(self, part: str) -> None:
        part = part.replace("\u200e", "")
        values = [_ungrouped(value) for value in _DISPLAY.findall(part)]
        self.pending = values[0] if len(values) == 1 else ""
        if not values:
            if "Tree: full" in part:
                self.targets["calculation"] = False
            return
        left, op, right = self.calc
        if not left.isdigit():
            if self.start is None and values[-1].isdigit() and len(values[-1]) <= 12:
                self.start = values[-1]
            left = self.start
        self.targets["calculation"] = False
        if left is None:
            return
        op = _OP.get(op, op)
        self.expression = left + op + right
        a, b = int(left), int(right)
        answer = {"+": a + b, "-": a - b, "×": a * b}[op]
        self.targets["calculation"] = any((values[-2:] == [self.expression, str(answer)], self._went_on(part, str(answer))))

    def _went_on(self, part: str, answer: str) -> bool:
        """Whether Calculator shows another finished calculation that can be the longer one."""
        if self.longer is None:
            return False
        shown = [_ungrouped(line).replace("−", "-") for line in _CALC_TEXT.findall(part)][:-1]
        return self.expression not in shown and any(
            self._continues(line, answer) for line in shown if not re.fullmatch(r"-?[\d.,]+", line))

    def _continues(self, line: str, answer: str) -> bool:
        for known in (self.expression, answer):
            rest, found = re.subn(rf"(?<![\d.]){re.escape(known)}(?![\d.])", " ", line, count=1)
            if found:
                return not self.longer.others.isdisjoint(re.findall(r"\d+(?:\.\d+)?", rest))
        return self.longer.in_one

    def calculation_hint(self) -> str:
        if (not self.calc or self.longer or not re.search(r"计算(?!器)|按等号|按下等号", self.request)
                or re.search(r"只读|只看|仅查看|不要点击|不操作|不执行|不要操作|勿点击", self.request)):
            return ""
        left, op, right = self.calc
        sequence = [*left] if left.isdigit() else ["current display"]
        sequence.extend([_OP.get(op, op), *right, "="])
        return ("Only if the user requested calculation input, the key order is " + " → ".join(sequence)
                + ". Match button labels to IDs in the latest tree. Check each operand before advancing. "
                "After a partial input, read the display and continue at the next missing key. "
                "Do not repeat equals.\n")

    def _expected_digits(self) -> str:
        if self.longer:
            return self.longer.digits
        left, _, right = self.calc
        return (left if left.isdigit() else "") + right

    def _wrong_digit(self, calls, title: str) -> str | None:
        """Reject a contradictory literal calculator target. Never rewrite a click or run it here."""
        if not self.calc or len(self.digits) > 20:
            return None
        left = self.calc[0]
        expected = self._expected_digits()
        named = _DIGIT_TITLE.fullmatch(title.strip()) if len(calls) == 1 else None
        in_turn = len(calls) == 1 and not self.longer  # what the next key of a longer calculation is, is not known
        for call in calls:
            target = call.func.value
            if not (isinstance(target, ast.Call) and isinstance(target.func, ast.Attribute)
                    and target.func.attr == "element" and target.args and isinstance(target.args[0], ast.Constant)):
                continue
            number = str(target.args[0].value)
            if in_turn and number in self.equals and self.targets.get("calculation"):
                return ("Not run: the requested expression and result are already displayed. "
                        "Read the result and finish. Pressing equals again repeats the operation.")
            if in_turn and self.pending and self.expression.startswith(self.pending):
                short_left = left.isdigit() and self.pending != left and left.startswith(self.pending)
                short_expression = self.pending != self.expression and not self.pending.isdigit()
                if (number in self.operators and short_left) or (number in self.equals and short_expression):
                    return (f"Not run: the requested expression {self.expression} is incomplete. "
                            "Read the display, then enter the missing digits before advancing.")
            digit = self.digits.get(number)
            if (in_turn and digit and self.pending.endswith(digit)
                    and self.expression.startswith(self.pending)
                    and not self.expression.startswith(self.pending + digit)):
                return ("Not run: that digit is already present. Re-read the display and continue "
                        "from the next requested input without repeating the last digit.")
            if digit and (digit not in expected or (named and named[1] != digit)):
                choices = ", ".join(f"{n}={v}" for n, v in self.digits.items() if v in expected)
                return (f"Not run: element {number} is digit {digit}, inconsistent with the requested input. "
                        f"Last observed IDs and digits: {choices}. Read the current tree before retrying.")
        return None

    def refusal(self, code: str, labels: str, title: str = "") -> str | None:
        self.overwrite = False
        if len(code) > 16000 or not (self.restricted or self.save_requested or self.boxes
                                     or self.digits or self.equals or self.operators):
            return None
        if not re.search(r'\.(?:click|perform_action|press_key)\s*\(', code):
            return None
        try:
            tree = ast.parse(code)
        except (SyntaxError, ValueError, RecursionError):
            return None
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Attribute) and node.func.attr in ("click", "perform_action", "press_key")]
        if reason := self._wrong_digit(calls, title):
            return reason
        if calls and (self.restricted or self.save_requested):
            actions = {action for _, name in _BUTTON.findall(labels) for action in _actions(name, self.save_requested)}
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                    continue
                if node.func.attr == "element" and node.args and isinstance(node.args[0], ast.Constant):
                    arg = str(node.args[0].value)
                    actions.update(self.actions.get(arg) or _actions(arg, self.save_requested))
                elif node.func.attr == "press_key":
                    key = node.args[0] if node.args else next((kw.value for kw in node.keywords if kw.arg == "key"), None)
                    if isinstance(key, ast.Constant) and _SAVE_KEY.fullmatch(str(key.value)):
                        actions.add("save")
            for action in ("save", "submit", "send", "overwrite"):
                if action not in actions:
                    continue
                if action in self.restricted:
                    self.blocked_action = action
                    return f"Not run: the user did not request {action}. Only edit the requested fields."
                if action == "overwrite" and self.save_requested:
                    self.overwrite = True
        for call in calls:
            target = call.func.value
            if not (sys.platform == "darwin" and self.boxes and isinstance(target, ast.Call)
                    and isinstance(target.func, ast.Attribute) and target.func.attr == "element"
                    and target.args and isinstance(target.args[0], ast.Constant)):
                continue
            selector = target.args[0].value
            label = self.boxes.get(str(selector)) if isinstance(selector, int) else selector
            if label not in self.boxes.values():
                continue
            press = (call.func.attr == "perform_action" and call.args
                     and isinstance(call.args[0], ast.Constant) and call.args[0].value == "AXPress")
            if (press or call.func.attr == "click") and self.targets.get("box:" + label):
                return "Not run: the checkbox already has the requested state. Do not toggle it again."
            if call.func.attr == "click":
                return ('Not run: read the checkbox again. Only if its state differs from the request, '
                        'use .perform_action("AXPress") on that checkbox, then read the full tree to verify.')
        return None

    def failure(self) -> str | None:
        if self.blocked_action:
            action = {"save": "保存", "submit": "提交", "send": "发送", "overwrite": "覆盖"}[self.blocked_action]
            return (f"已阻止未要求的{action}，请核对编辑内容。" if self.chinese else
                    f"An unrequested {self.blocked_action} was blocked. Check the edited text.")
        if self.calc and not self.targets.get("calculation"):
            return "未能核实计算器中的算式和结果。"
        if not all(self.targets.values()):
            return "未能核实所有字段和选项都已按要求设置。"
        return None
