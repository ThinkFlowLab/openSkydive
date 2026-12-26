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
    'name = "{0}"\napp.type_text(name)\nfor one in buttons:\n    if one.name == name:\n        one.click()',
])
@pytest.mark.parametrize("word", ["Send", "删除", "Delete", "付款", "不保存"])
def test_what_a_step_acts_on_still_asks(code, word):
    assert needs_confirmation("Go on", APP + code.format(word))


@pytest.mark.parametrize("title", ["Send the message", "发送", "删除文件", "输入密码", "Type the password"])
def test_a_title_that_says_so_still_asks(title):
    assert needs_confirmation(title, APP + 'app.type_text("hello")')


@pytest.mark.parametrize("label", ["secure text field Name", "4 edit PIN Protected: true"])
@pytest.mark.parametrize("act", ['type_text("x")', 'paste("x")', 'press_key("a")'])
def test_typing_into_a_password_field_asks_whatever_the_title_says(label, act):
    assert needs_confirmation("Fill in the form", APP + f"app.element(4).{act}", label=label)
    assert not needs_confirmation("Look", APP + "app.element(4).click()", label=label)


@pytest.mark.parametrize("title, text", [
    ("将文件夹命名为付款记录", "付款记录"), ("输入“不保存”三个字", "不保存"), ('Type "Please send it" in the note', "Please send it"),
    ("Name the folder Payments to delete", "Payments to delete"), ("写入：请把文件发送给我。", "请把文件发送给我")])
@pytest.mark.parametrize("enter", ["", '\napp.press_key("enter")'])
def test_a_title_that_repeats_what_is_typed_does_not_ask(title, text, enter):
    assert not needs_confirmation(title, APP + f'app.type_text("{text}")' + enter)


@pytest.mark.parametrize("title, text", [
    ("发送“你好”", "你好"), ("发送通知", "发送"), ("发送", "发送"), ("Send", "Send"), ("Delete the note", "Delete"),
    ("Type hello and send", "hello"), ("删除“旧文件”", "旧文件"), ("把“删除”发送给他", "删除")])
def test_the_words_of_a_title_around_the_typed_text_still_ask(title, text):
    assert needs_confirmation(title, APP + f'app.type_text("{text}")')


def test_only_the_typed_text_is_blanked_whatever_its_letters_take():
    code = 'x = "é"; app.type_text("删除\\n" "发送"); app.element("发送").click()'
    acts = without_typed_text("", code)[1]
    assert "删除" not in acts and acts.endswith('app.element("发送").click()')
    assert without_typed_text("", "app.type_text('''a\nsend\nb''')\nx = 1")[1].split("\n")[-1] == "x = 1"
