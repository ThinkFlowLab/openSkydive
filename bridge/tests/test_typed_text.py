"""The text a step types is not taken for what the step does; the same words on a button, or as a key's target, still are."""

import pytest

from openskydive_bridge.gate import needs_confirmation
from openskydive_bridge.plan_steps import read_plan, step_code
from openskydive_bridge.typed_text import without_typed_text

from .test_always_ask import authorizer_for

TEXTS = ["请把文件发送给我", "明天删除旧文件", "Please send it", "付款记录", "发送", "不保存", "覆盖", "替换文件",
         "I forgot my password", "Mein Passwort", "Delete", "He said 'send'\\nand paid"]
APP = 'app = computer.app("Notepad")\n'

WAYS = {
    "in the call": 'app.type_text("{0}")',
    "by its name": 'app.element(4).type_text(text="{0}", replace=True)',
    "pasted": 'app.paste("{0}")',
    "to a named field": 'app.element("Name").type_text("{0}")',
    "a variable": 'text = "{0}"\napp.type_text(text)',
    "a variable that is printed and compared": 'text = "{0}"\napp.type_text(text)\nprint(text, f"{{text}}", text in app.read())',
    "put together": 'text = "a" + "{0}"\ntext += "{0}"\ntext = text + "{0}"\napp.type_text(f"{{text}} {0}" + "\\n")',
    "joined lines": 'lines = ["a", "{0}"]\napp.type_text("\\n".join(lines))',
    "a loop": 'for line in ["a", "{0}"]:\n    app.type_text(line)',
    "a loop over a list kept": 'lines = ["a", "{0}"]\nfor line in lines:\n    app.type_text(line)',
    "a form": 'fields = {{"Name": "{0}"}}\nfor field, text in fields.items():\n    app.element(field).type_text(text)',
    "pairs": 'for number, text in [(4, "{0}"), (5, "b")]:\n    app.element(number).type_text(text)',
    "a function": 'def fill(number, text):\n    app.element(number).type_text(text)\nfill(4, "{0}")\nfill(5, text="{0}")',
    "a list added to": 'lines = []\nlines.append("{0}")\napp.type_text("\\n".join(lines))',
    "lines that are not empty": 'for line in ["a", "{0}"]:\n    if line:\n        app.type_text(line)',
    "rows by a key": 'for f in [{{"id": 4, "text": "{0}"}}]:\n    app.element(f["id"]).type_text(f["text"])',
    "rows by a place": 'rows = [(4, "{0}")]\nfor row in rows:\n    app.element(row[0]).type_text(row[1])',
    "numbered rows": 'for i, (n, t) in enumerate([(4, "{0}")]):\n    app.element(n).type_text(t)',
    "a tidied text": 'import textwrap\ntext = textwrap.dedent("""\n  {0}\n""")\napp.type_text(text)',
    "a default": 'def write(text="{0}"):\n    app.type_text(text)\nwrite()',
    "looked for afterwards": 'text = "{0}"\napp.type_text(text)\nif text not in app.read().text:\n    print("missing")',
    "asserted": 'app.type_text("{0}")\nassert "{0}" in app.read().text\nprint("{0}")',
    "either": 'late = True\napp.type_text("{0}" if late else "b")',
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
    ("Name the folder Payments to delete", "Payments to delete"), ("写入：请把文件发送给我。", "请把文件发送给我"), ("Type Please send it into the note", "Please send it"),
    ("在标题中输入付款记录四个字", "付款记录"), ("Type the heading “Payments to delete” and text", "Payments to delete\\nMay")])
def test_a_title_that_repeats_what_is_typed_does_not_ask(title, text):
    assert not needs_confirmation(title, APP + f'app.type_text("{text}")')


@pytest.mark.parametrize("title, text", [
    ('Type "DELETE" to confirm', "DELETE"), ("确认框里输入“删除”", "删除"), ("Confirm in the dialog", "permanently delete"),
    ("Click the confirmation button", "delete my account")])
@pytest.mark.parametrize("after", ["", '\napp.press_key("enter")', "\napp.click(at=(400, 300))"])
def test_a_word_that_is_typed_to_confirm_something_asks(title, text, after):
    assert needs_confirmation(title, APP + f'app.element(4).type_text("{text}")' + after)


@pytest.mark.parametrize("title, text, after", [
    ("Run the command Delete File", "Delete File", 'press_key("enter")'), ("Search for Empty Trash", "Empty Trash", 'press_key("enter")'),
    ("Find and Delete", "Delete", "click(at=(3, 4))"), ("用新版本替换文件", "文件", "click(at=(3, 4))"),
    ("Run Delete File", "Delete File\\n", "read()")])
def test_the_title_is_read_whole_where_the_step_may_run_what_it_typed(title, text, after):
    assert needs_confirmation(title, APP + f'app.type_text("{text}")\napp.{after}')


@pytest.mark.parametrize("title, text", [
    ("发送“你好”", "你好"), ("发送通知", "发送"), ("发送", "发送"), ("Send", "Send"), ("Delete the note", "Delete"),
    ("Type hello and send", "hello"), ("删除“旧文件”", "旧文件"), ("把“删除”发送给他", "删除")])
def test_the_words_of_a_title_around_the_typed_text_still_ask(title, text):
    assert needs_confirmation(title, APP + f'app.type_text("{text}")')


def test_only_the_typed_text_is_blanked_whatever_its_letters_take():
    code = 'x = "é"; app.type_text("删除\\n" "发送"); app.element("发送").click()'
    acts = without_typed_text("", code, frozenset())[1]
    assert "删除" not in acts and acts.endswith('app.element("发送").click()')
    assert without_typed_text("", "app.type_text('''a\nsend\nb''')\nx = 1", frozenset())[1].split("\n")[-1] == "x = 1"
