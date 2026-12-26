"""The text a step types is not taken for what the step does; the same words on a button, or as a key's target, still are."""

import ast
import time

import pytest

from openskydive_bridge.gate import needs_confirmation
from openskydive_bridge.keys import KeyHold
from openskydive_bridge.plan_steps import read_plan, step_code
from openskydive_bridge.typed_text import typed_text

from .test_always_ask import authorizer_for
from .test_terminal_input_asks import WINDOWS, asked

TEXTS = ["请把文件发送给我", "明天删除旧文件", "Please send it", "付款记录", "发送", "不保存", "覆盖", "替换文件",
         "I forgot my password", "Mein Passwort", "Delete", "He said 'send'\\nand paid"]


@pytest.fixture(autouse=True)
def the_app_answers_for_the_keys(monkeypatch):
    async def at_once(self):
        pass

    monkeypatch.setattr(KeyHold, "hold", at_once)


APP = 'app = computer.app("Notepad")\n'

WAYS = {
    "in the call": 'app.type_text("{0}")',
    "by its name": 'app.element(4).type_text(text="{0}", replace=True)',
    "pasted": 'app.paste("{0}")',
    "to a named field": 'app.element("Name").type_text("{0}")',
    "a variable": 'text = "{0}"\napp.type_text(text)',
    "a variable typed twice": 'text = "{0}"\napp.element(4).type_text(text)\napp.element(5).type_text(text)',
    "put together": 'text = "a" + "{0}"\napp.type_text(text + "\\n" + "{0}")',
    "in a format": 'day = "{0}"\ncount = 3\napp.type_text(f"{{day}} {0} {{count:>4}}")',
    "joined lines": 'lines = ["a", "{0}"]\napp.type_text("\\n".join(lines))',
    "a loop": 'for line in ["a", "{0}"]:\n    app.type_text(line)',
    "a loop over a list kept": 'lines = ["a", "{0}"]\nfor line in lines:\n    app.type_text(line)',
    "stripped": 'text = " {0} ".strip()\napp.type_text(text.strip())',
    "added to": 'text = "a"\ntext += "{0}"\napp.type_text(text)',
    "set twice": 'text = "a"\napp.type_text(text)\ntext = "{0}"\napp.type_text(text)',
    "numbered": 'for i in range(3):\n    app.type_text(f"{0}{{i + 1}}")',
    "pairs": 'for number, text in [(4, "{0}"), (5, "b")]:\n    app.element(number).type_text(text)',
}
# Every other use of the text, or way to write it, counts it as before.
UNCLEAR = {
    "printed": 'text = "{0}"\napp.type_text(text)\nprint(text)',
    "two names": 'label = text = "{0}"\napp.type_text(text)',
    "a function": 'def fill(text):\n    app.type_text(text)\nfill("{0}")',
    "a table": 'fields = {{"Name": "{0}"}}\nfor field, text in fields.items():\n    app.element(field).type_text(text)',
    "chosen": 'app.type_text("{0}" if late else "b")',
    "a method of its own": 'def type_text(name):\n    app.element(name).click()\nself.type_text("{0}")',
}


@pytest.mark.parametrize("text", TEXTS)
@pytest.mark.parametrize("way", WAYS)
def test_what_is_typed_does_not_ask(way, text):
    assert not needs_confirmation("在记事本里写字", APP + WAYS[way].format(text))


@pytest.mark.parametrize("text", TEXTS)
async def test_no_question_opens_for_a_step_or_for_a_plan(text):
    text = text.replace("\\n", " ")
    authorize, _, questions = authorizer_for(confirm=True)
    plan = read_plan({"app": "Notepad", "steps": [
        {"kind": "type", "title": "写字", "element": 4, "label": "Name", "text": text, "expect": {"kind": "none"}}]}, None)
    codes = [APP + f'app.type_text("{text}")', APP + f'app.element(4).type_text("{text}")',
             *(step_code(plan.app, step) for step in plan.steps)]
    assert len(codes) == 3
    for code in codes:
        assert await authorize("写字", code) is None
    assert questions == []
    assert await authorize("点按钮", APP + 'app.element("发送").click()') is None and len(questions) == 1


@pytest.mark.parametrize("way", UNCLEAR)
def test_what_is_not_plainly_only_typed_counts(way):
    assert needs_confirmation("Go on", APP + UNCLEAR[way].format("Delete"))


@pytest.mark.parametrize("way", {**WAYS, **UNCLEAR})
@pytest.mark.parametrize("text", ["é 删除\\n", "Ada"])
def test_the_code_left_still_parses(way, text):
    code = APP + {**WAYS, **UNCLEAR}[way].format(text)
    left = typed_text(code).code
    ast.parse(left)
    assert (text in left) == (way in UNCLEAR)


SENTENCES = [text for text in TEXTS if "\\n" not in text]


@pytest.mark.parametrize("text", SENTENCES)
@pytest.mark.parametrize("title", ["在记事本里写字", "把文件夹命名为“{0}”", '新建文件夹并命名为"{0}"，按回车确认', "“{0}”", "在名称框输入{0}"])
@pytest.mark.parametrize("ends", ['.type_text("{0}")\napp.press_key("Return")', '.type_text("{0}\\n")', '.type_text("{0}")'])
async def test_naming_a_folder_and_writing_a_note_ask_nothing(text, title, ends):
    if title.endswith("输入{0}") and text in ("发送", "Delete", "不保存", "覆盖", "替换文件"):
        pytest.skip("a word to act on, with no quotes: see BOTH_WAYS")
    authorize, _, questions = authorizer_for(confirm=True)
    authorize.saw(tree("4 text field Name"))
    for before in ("app", "app.element(4)", "app.element(4).click()\napp"):
        assert await authorize(title.format(text), APP + before + ends.format(text)) is None
    plan = read_plan({"app": "Notepad", "steps": [
        {"kind": "type", "title": title.format(text), "element": 4, "label": "Name", "text": text, "expect": {"kind": "none"}},
        {"kind": "key", "title": "按回车", "text": "return", "expect": {"kind": "none"}}]}, None)
    for step in plan.steps:
        assert step.risk() is None and await authorize(step.title, step_code(plan.app, step)) is None
    assert questions == []


@pytest.mark.parametrize("code", [
    'app.element(5).type_text("Ada", replace=True)\napp.element("Confirm").click()',
    'app.element(5).type_text("Ada")\napp.element("确定").click()',
    'for name in ["Ada", "Bo"]:\n    app.element(5).type_text(name)\napp.element([{"role": "button", "name": "Delete"}]).click()',
    't = "Delete"\napp.type_text(t)\nfor e in entries:\n    if t in e.read():\n        e.click()',
    't = "Delete"\napp.type_text(t)\nprint([b.click() for b in bs if b.name == t])',
])
async def test_a_button_pressed_after_typing_is_asked_about(code):
    authorize, _, questions = authorizer_for(confirm=True)
    assert await authorize("Fill in the form", APP + code) is None and len(questions) == 1


@pytest.mark.parametrize("app", ["SearchHost", "Windows Terminal"])
async def test_a_launcher_or_a_terminal_asks_by_its_program_whatever_the_text_is(app):
    for text in ("cats", "delete the old notes"):
        assert len(await asked(f'computer.app("{app}").type_text("{text}")', apps=WINDOWS)) == 1


@pytest.mark.parametrize("label", ["search field", "text field Command notes", "combo box 搜索框"])
async def test_a_field_is_no_place_that_runs_text_by_its_name(label):
    authorize, _, questions = authorizer_for(confirm=True)
    authorize.saw(tree("4 " + label))
    assert await authorize("Find the notes", APP + 'app.element(4).type_text("delete the old notes\\n")') is None and questions == []


ENTER = '\napp.press_key("Return")'
# A title, what is typed, and whether it asks. Each language has the act beside the content, and the content alone.
BOTH_WAYS = [
    ("Type delete to delete the account", "delete", 1), ("Type “delete” to delete the account", "delete", 1),
    ("Delete the note", "Delete", 1), ("Press “Send” and send", "Send", 1), ("Send “hello”", "hello", 1),
    ("Undelete the folder", "delete", 0), ("Name it Resend later", "send", 0),
    ("Name the folder “Payments to delete”", "Payments to delete", 0), ("Name the folder Payments to delete", "Payments to delete", 0),
    ("Name it 'Delete'", "Delete", 0), ("Name it Delete", "Delete", 1), ("Name it “Delete’", "Delete", 1),
    ("Name it “Delete it”", "Delete", 1), ("Type to delete to delete", "to delete", 1), ("Payments to delete", "Payments to delete", 1),
    ("输入“删除”以删除账号", "删除", 1), ("输入“删除”，删除账号", "删除", 1), ("按回车付款给张三", "款", 1), ("发送“付款记录”", "付款记录", 1),
    ("把“删除”发送给他", "删除", 1), ("把文件夹命名为发送", "发送", 1),
    ("把文件夹命名为“付款记录”", "付款记录", 0), ("把文件夹命名为付款记录", "付款记录", 0), ("把文件夹命名为“发送”", "发送", 0),
    ("把文件夹命名为「付款记录」并按回车", "付款记录", 0),
    ("Введите да, чтобы удалить файл", "да", 1), ("Введите «удалить», чтобы удалить файл", "удалить", 1),
    ("Назовите папку «удалить потом»", "удалить потом", 0), ("Назовите папку удалить потом", "удалить потом", 0),
    ("「削除」と入力してアカウントを削除", "削除", 1), ("削除と入力", "削除", 1),
    ("フォルダー名を「支払い記録」にする", "支払い記録", 0), ("フォルダー名を支払い記録にする", "支払い記録", 0)]


@pytest.mark.parametrize("title, text, asks", BOTH_WAYS)
async def test_a_title_is_read_without_the_text_only_where_it_surely_is_that_text(title, text, asks):
    plan = read_plan({"app": "Notepad", "steps": [
        {"kind": "type", "title": title, "element": 4, "label": "Name", "text": text, "expect": {"kind": "none"}}]}, None)
    codes = [APP + f'app.type_text("{text}"){ENTER}', APP + f'app.type_text("{text}\\n")',
             APP + f'text = "{text}"\napp.element(4).click()\napp.type_text(text){ENTER}', step_code(plan.app, plan.steps[0])]
    for code in codes:
        authorize, _, questions = authorizer_for(confirm=True)
        authorize.saw(tree("4 text field Name"))
        assert await authorize(title, code) is None and len(questions) == asks, code


@pytest.mark.parametrize("title", ["点击“删除”", "Click “Delete”", "输入“删除”并点击“删除”"])
@pytest.mark.parametrize("press", ['app.element(9).click()', 'app.click(at=(3, 4))', 'app.element(9).perform_action("AXPress")'])
async def test_a_button_in_quotes_is_still_in_the_title(title, press):
    word = "Delete" if "Delete" in title else "删除"
    authorize, _, questions = authorizer_for(confirm=True)
    assert await authorize(title, APP + f'app.type_text("{word}")\n{press}') is None and len(questions) == 1


@pytest.mark.parametrize("write", [
    'for i in range(3):\n    app.type_text(f"付款记录{i + 1}\\n")', 'n = 1\napp.type_text(f"付款记录{n}\\n")',
    'text = "付款记录1 ".strip()\napp.type_text(text + "\\n")', 'name = "付款记录"\napp.type_text(name + "1" + "\\n")',
    'for name in ["付款记录1", "付款记录2"]:\n    app.type_text(name + "\\n")'])
@pytest.mark.parametrize("title", ["把文件夹命名为“付款记录1”", "把文件夹命名为付款记录1"])
async def test_a_text_put_together_is_known_in_the_title(write, title):
    authorize, _, questions = authorizer_for(confirm=True)
    assert await authorize(title, APP + write) is None and questions == []


FOCUSED = 'Window 0: "Sign in", App: "Browser"; window=0\nReported AX focus in window 0 at capture: element 4.\nTree: full\n\t4 secure text field Password\n\t5 text field Name\n'


@pytest.mark.parametrize("before, code, asks", [
    ([], 'computer.app("Browser").type_text("x")', 1), ([], 'computer.app(3).type_text("x")', 1),
    ([], 'computer.app("Notepad").type_text("hello")', 0),
    ([], 'app = computer.app("Browser")\napp.press_key("tab")\napp.type_text("x")', 0),
    ([], 'app = computer.app("Browser")\napp.element(5).click()\napp.type_text("x")', 0),
    ([], 'app = computer.app("Browser")\napp.element(4).click()\napp.type_text("x")', 1),
    ([], 'computer.app("Browser").element(4).click()\ncomputer.app("Notepad").type_text("x")', 0),
    (['computer.app("Browser").press_key("tab")'], 'computer.app("Browser").type_text("x")', 0),
    (['computer.app("Browser").click(at=(3, 4))'], 'computer.app("Browser").type_text("x")', 0),
    (['computer.app("Browser").read()'], 'computer.app("Browser").type_text("x")', 1)])
async def test_the_reported_focus_ends_with_a_click_a_tab_or_another_app(before, code, asks):
    authorize, _, questions = authorizer_for(confirm=True)
    authorize.saw(FOCUSED)
    for step in before:
        assert await authorize("Go on", step) is None and questions == []
    assert await authorize("Go on", code) is None and len(questions) == asks


def test_a_long_code_is_read_quickly():
    code = APP + 'app.type_text("a")\n' * 20_000
    started = time.thread_time()
    typed_text(code)
    assert time.thread_time() - started < 2


@pytest.mark.parametrize("way", WAYS)
async def test_no_question_opens_for_any_way_to_write_it(way):
    """Also not because the typed text would name a button."""
    authorize, _, questions = authorizer_for(confirm=True)
    assert await authorize("写字", APP + WAYS[way].format("Delete")) is None and questions == []


@pytest.mark.parametrize("code", [
    'app.element("{0}").click()',
    'app.element(role="button", name="{0}").click()',
    'app.type_text("a")\napp.element("{0}").click()',
    'name = "{0}"\napp.type_text(name)\napp.element(name).click()',
    'names = ["a", "{0}"]\napp.type_text(names[0])\napp.element(names[1]).click()',
    'for name, text in {{"{0}": "a"}}.items():\n    app.element(name).type_text(text)',
    'for name, text in [("{0}", "a")]:\n    app.element(name).type_text(text)',
    'def go(name, text):\n    app.element(name).type_text(text)\ngo("{0}", "a")',
    'app.type_text(app.element("{0}").text)',
    'app.type_text(f"{{app.element(\'{0}\').click()}}")',
    'app.type_text("a", then=app.element("{0}"))',
    'app.type_text("a")  # then {0}\napp.element(9).click()',
    'app.type_text("a"\napp.element("{0}").click()',  # does not parse
    'label = query = "{0}"\napp.type_text(query)\napp.element(5).perform_action(label)',
    'app.element(5).perform_action(t := "{0}")\napp.type_text(t)',
    'for text, label in zip(*[["hi"], ["{0}"]]):\n    app.type_text(text)\n    app.open_menu(label)',
    'for f in [{{"b": "{0}", "t": "a"}}]:\n    app.element(f["b"]).click()\n    app.type_text(f["t"])',
    'rows = [("{0}", "a")]\nfor row in rows:\n    app.type_text(row[1])\n    app.element(row[0]).click()',
    'f = {{"t": "{0}"}}\napp.type_text(f["t"])\napp.element(f["t"]).click()',
    'app.type_text("a")\nif "{0}" in one.name:\n    one.click()',
    'name = "{0}"\napp.type_text(name)\nfor one in buttons:\n    if one.name == name:\n        one.click()',
])
@pytest.mark.parametrize("word", ["Send", "删除", "Delete", "付款", "不保存"])
def test_what_a_step_acts_on_still_asks(code, word):
    assert needs_confirmation("Go on", APP + code.format(word))


@pytest.mark.parametrize("title", ["Send the message", "发送", "删除文件", "输入密码", "Type the password"])
def test_a_title_that_says_so_still_asks(title):
    assert needs_confirmation(title, APP + 'app.type_text("hello")')


def tree(line):
    return f'Window 0: "Page", App: "Browser"; window=0\nTree: full\n\t{line}\n\t5 text field Name\n'


@pytest.mark.parametrize("label", ["4 secure text field Name", "4 edit PIN, Protected: true"])
@pytest.mark.parametrize("act", ['app.element(4).type_text("x")', 'app.element(4).paste("x")',
                                 'app.element(4).press_key("a")', 'field = app.element(4)\nfield.type_text("x")',
                                 'number = 4\napp.element(number).type_text("x")'])
async def test_typing_into_a_password_field_asks_whatever_the_title_says(label, act):
    authorize, _, questions = authorizer_for(confirm=True)
    authorize.saw(tree(label))
    assert await authorize("Fill in the form", APP + act) is None and len(questions) == 1


async def test_only_the_field_typed_into_and_what_it_is_now_count():
    authorize, _, questions = authorizer_for(confirm=True)
    authorize.saw(tree("4 secure text field Password"))
    await authorize("Fill in the name", APP + 'app.element(5).type_text("Ada")\napp.element(4).click()')
    authorize.saw(tree("4 text field Search"))
    await authorize("Fill in the form", APP + 'app.element(4).type_text("cats")')
    assert questions == []


@pytest.mark.parametrize("title, text", [
    ("将文件夹命名为付款记录", "付款记录"), ("输入“不保存”三个字", "不保存"), ('Type "Please send it" in the note', "Please send it"),
    ("写入：请把文件发送给我。", "请把文件发送给我"), ("Type Please send it into the note", "Please send it"),
    ("在标题中输入付款记录四个字", "付款记录")])
def test_a_title_that_repeats_what_is_typed_does_not_ask(title, text):
    assert not needs_confirmation(title, APP + f'app.type_text("{text}")')


def test_a_title_that_clicks_after_typing_is_read_whole():
    assert needs_confirmation("Find and Delete", APP + 'app.type_text("Delete")\napp.click(at=(3, 4))')


@pytest.mark.parametrize("title, text", [
    ("发送“你好”", "你好"), ("发送通知", "发送"), ("发送", "发送"), ("Send", "Send"), ("Delete the note", "Delete"),
    ("Type hello and send", "hello"), ("删除“旧文件”", "旧文件"), ("把“删除”发送给他", "删除")])
def test_the_words_of_a_title_around_the_typed_text_still_ask(title, text):
    assert needs_confirmation(title, APP + f'app.type_text("{text}")')


def test_only_the_typed_text_is_left_out_whatever_its_letters_take():
    code = 'x = "é"; app.type_text("删除\\n" "发送"); app.element("发送").click()'
    assert typed_text(code).code == 'x = "é"; app.type_text(""); app.element("发送").click()'
    assert typed_text("app.type_text('''a\r\nsend\nb''')\r\nx = 1").code == 'app.type_text("")\r\nx = 1'
