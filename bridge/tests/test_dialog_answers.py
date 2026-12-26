"""OK, Yes and No are judged by what their dialog says, read whole just before they are pressed."""

import asyncio
import time

import pytest

from openskydive_bridge.app_bindings import App
from openskydive_bridge.arbiter import pause_button, resume_button
from openskydive_bridge.dialogs import shown_in
from openskydive_bridge.gate import answer, risky_element
from openskydive_bridge.keys import KeyHold
from openskydive_bridge.plan_runner import Reply

from .test_harmless_asks import Run


@pytest.fixture(autouse=True)
def the_app_answers_for_the_keys(monkeypatch):
    async def at_once(self):
        pass

    monkeypatch.setattr(KeyHold, "hold", at_once)


DIALOG = 'Window 0: "{0}", App: "Notepad"; window=0\nTree: full\n\t3 text {1}\n\t5 button {2}\n\t6 button Cancel\n'
FONT = ("字体", "选择字体和大小")
DELETE = ("提示", "要永久删除这 3 个文件吗？")
BY_NUMBER = 'computer.app("Notepad").element(5).click()'


def by_name(name):
    return f'computer.app("Notepad").element("{name}").click()'


def looking(shown):
    """A run whose own looks show this: a text, or None for a read that fails."""
    run, looks = Run(), []

    async def look(code):
        looks.append(code)
        return Reply(shown is not None, shown or "no answer")
    run.step.reads_with(look, lambda number: None)
    return run, looks


@pytest.mark.parametrize("name", ["确定", "确定(O)", "确认", "OK", "Yes", "是(Y)", "はい", "Ja", "Aceptar", "Confirm"])
@pytest.mark.parametrize("numbered", [True, False], ids=["number", "name"])
async def test_every_yes_goes_by_what_its_dialog_says(name, numbered):
    for dialog, asks in ((FONT, 0), (DELETE, 1)):
        shown = DIALOG.format(*dialog, name)
        run, looks = looking(shown)
        run.step.saw(shown.replace("full", "diff"))  # the model saw a part only
        assert await run.asked(BY_NUMBER if numbered else by_name(name)) == asks
        assert len(looks) == 2 and "view=\"tree\", full=True" in looks[0] and "image" in looks[1]


@pytest.mark.parametrize("says, button", [
    ("报告.txt 已存在。\n\t4 text 要替换它吗?", "是(Y)"), ("此位置已经包含同名文件，要替换吗", "是"),
    ("a.txt already exists.\n\t4 text Do you want to replace it?", "Yes"),
    ("支付 30 元", "确定"), ("合计 ¥30", "确定"), ("Send this message?", "OK"), ("确定要发布吗", "确定"),
    ("是否将更改保存到 a.txt？", "否(N)"), ("Do you want to save changes to a.txt?", "No"),
    ("已删除的文件无法恢复，仍要删除吗", "确定"),
])
async def test_what_is_hard_to_take_back_is_asked_about(says, button):
    run, _ = looking(DIALOG.format("Notepad", says, button))
    assert await run.asked(by_name(button)) == 1


@pytest.mark.parametrize("says, button", [
    ("是否将更改保存到 a.txt？", "是(Y)"), ("要永久删除这 3 个文件吗？", "否"), ("Delete these files?", "No"),
    ("已删除 3 个文件", "确定"), ("已全部替换 3 处", "确定"), ("Page setup", "OK"),
    ("Name\n\t4 text field Name, Value: delete me", "OK"), ("Fonts\n\t4 button Delete", "OK"),
])
async def test_what_is_harmless_is_not(says, button):
    run, _ = looking(DIALOG.format("Notepad", says, button))
    assert await run.asked(by_name(button)) == 0


async def test_only_a_dialog_that_cannot_be_read_is_asked_about_unseen():
    run, looks = looking(None)
    run.step.saw(DIALOG.format(*FONT, "确定"))  # as it was: it may say something else now
    assert await run.asked(BY_NUMBER) == 1 and len(looks) == 1


async def test_a_button_whose_dialog_the_same_call_opens_is_pressed_in_the_next_call():
    run, _ = looking('Window 0: "Notes", App: "Notepad"; window=0\nTree: full\n\t2 menu item Font\n')
    note = await run.step("Set the font", 'app = computer.app("Notepad")\napp.element(2).click()\napp.element("OK").click()')
    assert "in the next call" in note and run.questions == []


async def test_other_buttons_are_not_read_for():
    run, looks = looking(DIALOG.format(*DELETE, "OK"))
    run.step.saw(DIALOG.format(*DELETE, "OK"))
    assert await run.asked('computer.app("Notepad").element(6).click()') == 0 and looks == []


async def test_an_app_from_an_earlier_call_is_read_too():
    run, looks = looking(DIALOG.format(*DELETE, "OK"))
    assert await run.asked('app = computer.app("Notepad")\nprint(app.read())') == 0
    assert await run.asked('app.element("OK").click()') == 1 and len(looks) == 2


async def test_an_app_that_the_step_does_not_name_is_for_the_model_to_name():
    run, looks = looking(DIALOG.format(*FONT, "OK"))
    note = await run.step("Go on", 'app.element("OK").click()', names={"app": App("Notepad")})
    assert "Write the app in this call" in note and run.questions == [] and looks == []


GROUPED = ('Window 0: "Confirm", App: "Notepad"; window=0\nTree: full\n\t2 text Delete these files?\n'
           "\tElements [button]:\n\t\t5 {}\n\t\t6 Cancel\n")


@pytest.mark.parametrize("name", ["确定", "Yes", "Confirm"])
async def test_a_button_in_a_list_of_buttons_is_one_too(name):
    for shown, asks in ((GROUPED, 1), (GROUPED.replace("Delete these files?", "Page setup"), 0)):
        run, _ = looking(shown.format(name))
        run.step.saw(shown.format(name))
        assert await run.asked(BY_NUMBER) == asks


@pytest.mark.parametrize("says", [
    "The file a.txt will be permanently deleted.", "Your message will be sent to 500 people.", "Replace a.txt?",
    "Move these files to the Recycle Bin?", "是否覆盖 a.txt？", "Continue? [Delete all data]",
    "Do you want to continue? (This will delete all files)", "Notice, value and data will be deleted",
])
async def test_what_will_be_done_is_seen_in_whatever_form_it_is_said(says):
    run, _ = looking(DIALOG.format("Notepad", says, "OK"))
    assert await run.asked(by_name("OK")) == 1


@pytest.mark.parametrize("says", [
    "The message could not be sent.", "The file has been deleted.", "Fonts\n\t4 checkbox Send usage data",
    "Mail\n\t4 tree item Trash", "Fonts\n\t4 button Bin\n\t\tHelp: Delete the selected item", "Post of the day",
])
async def test_what_was_done_or_belongs_to_something_else_asks_nothing(says):
    run, _ = looking(DIALOG.format("Notepad", says, "OK"))
    assert await run.asked(by_name("OK")) == 0


# What stands in the dialog of a 确定 or Confirm, and around it: the bridge cannot be sure that it is harmless.
NOT_KNOWN = {
    "unsaved changes": "\t3 text 未保存的更改将丢失，是否继续？",
    "unsaved, then leave": "\t3 text 有未保存的内容，确定退出？",
    "no text": "\t3 button 帮助",
    "a picture": "\t3 image warning.png",
    "a field": "\t3 text Note\n\t4 text field Warning, Value: All files will be deleted",
    "a document": "\t3 text Note\n\t4 document 将删除所有文件",
    "a list": "\t3 text Note\n\t4 list item Delete all files",
    "a row": "\t3 text Note\n\t4 row 删除所有文件",
    "a link": "\t3 text Note\n\t4 link Delete all files",
    "a checkbox": "\t3 text Note\n\t4 [x] checkbox 同时删除源文件",
    "another button": "\t3 text Note\n\t4 button 不删除",
    "far into a text": "\t3 text " + "lorem ipsum " * 400 + "delete all files",
    "around the dialog": "\t3 text 将删除所有文件\n\t4 dialog 提示\n\t\t7 text 是否继续？\n\t\t5 button {0}\n\t8 text x",
    "a text cut short": "\t3 text License\n[… 500 characters omitted …]",
    "a part of the window": "\t3 text License\nChildren 0: 12/40 partial",
}


@pytest.mark.parametrize("name", ["确定", "Confirm"])
@pytest.mark.parametrize("numbered", [True, False], ids=["number", "name"])
@pytest.mark.parametrize("what", NOT_KNOWN)
async def test_a_confirm_is_asked_about_unless_its_dialog_is_known_to_be_harmless(what, numbered, name):
    said = NOT_KNOWN[what]
    shown = 'Window 0: "x", App: "Notepad"; window=0\nTree: full\n' + (
        said.format(name) if "{0}" in said else f"{said}\n\t5 button {name}\n\t6 button Cancel") + "\n"
    run, _ = looking(shown)
    run.step.saw(shown)
    assert await run.asked(BY_NUMBER if numbered else by_name(name)) == 1


@pytest.mark.parametrize("says", ["选择字体和大小", "Fonts\n\t4 list\n\t\t7 list item Arial\n\t8 image preview", "Zoom\n\t4 slider 50"])
@pytest.mark.parametrize("name", ["确定", "Confirm"])
async def test_a_confirm_of_a_dialog_that_says_something_harmless_is_not(says, name):
    run, _ = looking(DIALOG.format("Notepad", says, name))
    assert await run.asked(BY_NUMBER) == 0


SAVE = ('Window 0: "记事本", App: "Notepad"; window=0\nTree: full\n\t3 text 是否将更改保存到 a.txt？\n\t5 button 是\n\t6 button 否'
        "\n\t7 button 不保存\n\t8 button 取消\n")
DELETES = DIALOG.format(*DELETE, "确定")


@pytest.mark.parametrize("key", ['press_key("Return")', 'press_key("space")', 'press_key(" ")'])
@pytest.mark.parametrize("shown, focus, asks", [
    (SAVE, 5, 0), (SAVE, 6, 1), (SAVE, 7, 1), (SAVE, 8, 0), (DELETES, 5, 1), (DELETES, 6, 0),
    (DIALOG.format(*FONT, "确定"), 5, 0)])
async def test_enter_and_space_on_a_button_ask_like_a_click_on_it(shown, focus, asks, key):
    run, _ = looking(shown)
    run.step.saw(shown + f"Reported AX focus in window 0 at capture: element {focus}.\n")
    assert run.step._keyboard.refs == {str(focus)}  # noqa: SLF001
    assert await run.asked(f'computer.app("Notepad").{key}') == asks
    assert await run.asked(f'computer.app("Notepad").element({focus}).click()') == asks


@pytest.mark.parametrize("shown", [
    'Window 0: "便签", App: "Notepad"; window=0\nTree: full\n\t3 text 交房租 ¥3000\n\t5 button OK\n',
    'Window 0: "Shop", App: "Notepad"; window=0\nTree: full\n\t3 text ¥30\n\t4 button Buy now ¥30\n\t7 group Cookies\n'
    "\t\t8 text We use cookies\n\t\t9 group\n\t\t\t5 button OK\n",
    'Window 0: "Shop", App: "Notepad"; window=0\nTree: full\n' + "\t3 text Buy it for ¥30\n" * 80 + "\t5 button OK\n"])
async def test_an_ok_is_not_asked_about_for_what_the_rest_of_the_page_says(shown):
    run, _ = looking(shown)
    assert await run.asked(BY_NUMBER) == 0 and await run.asked(by_name("OK")) == 0


@pytest.mark.parametrize("field", ['element(2)', 'element("Name")'])
@pytest.mark.parametrize("types", ['app.type_text("a")', 'app.{0}.type_text("a")', 'app.press_key("ctrl+a")\napp.type_text("a")'])
@pytest.mark.parametrize("name", ["OK", "确定"])
async def test_a_field_filled_and_then_ok_in_one_call_runs(field, types, name):
    run, _ = looking(DIALOG.format(*FONT, name))
    code = f'app = computer.app("Notepad")\napp.{field}.click()\n{types.format(field)}\napp.element("{name}").click()'
    assert await run.step("Go on", code) is None and run.questions == []


async def test_a_key_that_is_none_does_not_break_the_check():
    run, _ = looking(DELETES)
    run.step.saw(DELETES)
    assert await run.step("Go on", 'computer.app("Notepad").press_key("ctrl+")') is None


async def test_a_long_window_does_not_hold_up_the_event_loop():
    shown = DIALOG.format("Page", "\n".join(["x", *(f"\t{n} text line {n} of it" for n in range(100, 20_000))]), "确定")
    run, _ = looking(shown)
    longest, last, done = 0.0, time.perf_counter(), False

    async def beat():
        nonlocal longest, last
        while not done:
            await asyncio.sleep(0.01)
            longest, last = max(longest, time.perf_counter() - last), time.perf_counter()
    beating = asyncio.create_task(beat())
    assert await run.asked(BY_NUMBER) == 0
    done = True
    await beating
    assert longest < 0.4


@pytest.mark.parametrize("says", ['Save file "new 1"?', "是否保存文件 new 1？", "Save your work before closing?"])
async def test_a_no_to_any_question_about_saving_is_asked_about(says):
    run, _ = looking(DIALOG.format("Notepad", says, "No"))
    run.step.saw(DIALOG.format("Notepad", says, "No"))
    assert await run.asked(BY_NUMBER) == 1


async def test_text_far_down_a_long_window_counts():
    lines = "\n\t1 text ".join(["lorem ipsum dolor"] * 1500)
    run, _ = looking(DIALOG.format("Page", f"{lines}\n\t4 text Delete this repository?", "Confirm"))
    assert await run.asked(by_name("Confirm")) == 1


def test_a_window_only_listed_does_not_give_its_title():
    head = 'Window 0: "Font", App: "Notepad"; window=0\nWindow 3: "Delete files" (outside read scope); window=3\n'
    assert not shown_in(head + "Tree: full\n\t5 button OK\n")[5].risky


async def test_a_button_named_after_a_click_of_the_same_call_waits_for_the_next_call():
    run, looks = looking(DIALOG.format(*FONT, "OK"))
    click = 'app = computer.app("Notepad")\napp.element(2).click()\napp.element("OK").click()'
    assert "in the next call" in await run.step("Go on", click) and looks == []
    typed = click.replace('app.element(2).click()', 'app.element(2).type_text("a", window=0)')
    assert await run.asked(typed) == 0 and len(looks) == 2


async def test_two_apps_are_told_apart():
    delete, font = DIALOG.format(*DELETE, "OK"), DIALOG.format(*FONT, "OK").replace("Notepad", "Calculator")
    run = Run()

    async def look(code):
        return Reply(True, font if "Calculator" in code else delete)
    run.step.reads_with(look, lambda number: None)
    run.step.saw(delete)
    run.step.saw(font)
    assert await run.asked(BY_NUMBER) == 1
    assert await run.asked(BY_NUMBER.replace("Notepad", "Calculator")) == 0


@pytest.mark.parametrize("code", [
    'app = computer.app("Notepad")\nfor n in (3, 6):\n    app.element(n).click()\nprint("ok")',
    'app = computer.app("Notepad")\nn = int(app.read().text[0])\napp.element(n).click()',
])
async def test_an_ok_elsewhere_in_a_harmless_window_stops_nothing(code):
    run, _ = looking(DIALOG.format(*FONT, "OK"))
    run.step.saw(DIALOG.format(*FONT, "OK"))
    assert await run.step("Go on", code) is None and run.questions == []


async def test_an_element_worked_out_in_a_window_that_deletes_is_for_the_model_to_write():
    run, _ = looking(DIALOG.format(*DELETE, "OK"))
    run.step.saw(DIALOG.format(*DELETE, "OK"))
    note = await run.step("Go on", 'app = computer.app("Notepad")\nn = int(app.read().text[0])\napp.element(n).click()')
    assert "Write each element's number" in note and run.questions == []


@pytest.mark.parametrize("change, note", [("a pause", "interrupted"), ("a new instruction", "new instruction")])
async def test_a_pause_or_a_new_instruction_during_the_read_stops_the_step(change, note):
    run = Run()

    async def look(code):
        if change == "a pause":
            run.arbiter.signal(pause_button("Paused."))
            run.arbiter.signal(resume_button())
        else:
            run.step._confirmations.withdraw()  # noqa: SLF001
        return Reply(True, DIALOG.format(*FONT, "OK"))
    run.step.reads_with(look, lambda number: None)
    assert note in await run.step("Go on", by_name("OK")) and run.questions == []


TYPE_DELETE = ('Window 0: "Repo", App: "Notepad"; window=0\nTree: full\n\t1 dialog Confirm\n\t\t2 text Type DELETE to delete it'
               "\n\t\t3 text field Name\n\t\t5 button {0}\n\t7 text field Note\n")


@pytest.mark.parametrize("button", ["Confirm", "Delete repository"])
async def test_enter_in_a_dialog_that_deletes_is_asked_about_like_its_button(button):
    app = 'app = computer.app("Notepad")\n'
    for typed, enters in ((app + 'app.element({0}).type_text("DELETE", window=0)', 'computer.app("Notepad").press_key("Return")'),
                          (app + 'app.element({0}).type_text("DELETE", window=0)\napp.press_key("enter")', None)):
        run, _ = looking(TYPE_DELETE.format(button))
        run.step.saw(TYPE_DELETE.format(button))
        assert await run.asked(typed.format(3)) + (await run.asked(enters) if enters else 0) == 1
        run, _ = looking(TYPE_DELETE.format(button))
        run.step.saw(TYPE_DELETE.format(button))
        assert await run.asked(typed.format(7)) + (await run.asked(enters) if enters else 0) == 0


@pytest.mark.parametrize("types", [
    'app.type_text("DELETE")\napp.press_key("Return")', 'app.type_text("DELETE\\n")', 'app.element("Name").type_text("DELETE\\n")',
    'app.element(3).click()\napp.type_text("DELETE")\napp.press_key("tab")\napp.press_key("Return")',
    'app.press_key("ctrl+a")\napp.type_text("DELETE")\napp.press_key("Return")'])
@pytest.mark.parametrize("calls", [1, 2])
@pytest.mark.parametrize("seen", [True, False])
async def test_delete_typed_to_confirm_is_judged_by_the_dialog_wherever_the_keyboard_was_said_to_be(types, calls, seen):
    for shown, asks in ((TYPE_DELETE, 1), (TYPE_DELETE.replace("Type DELETE to delete it", "Name of the style"), 0)):
        shown = shown.format("Confirm")
        run, _ = looking(shown)
        if seen:
            run.step.saw(shown)
        elif "element" in types:
            continue
        lines, app = types.split("\n"), 'app = computer.app("Notepad")\n'
        steps = [types] if calls == 1 or len(lines) == 1 else ["\n".join(lines[:-1]), lines[-1]]
        assert sum([await run.asked(app + step) for step in steps]) == asks


async def test_enter_after_a_click_elsewhere_is_not_the_dialogs():
    run, _ = looking(TYPE_DELETE.format("Confirm"))
    run.step.saw(TYPE_DELETE.format("Confirm"))
    app = 'app = computer.app("Notepad")\n'
    assert await run.asked(app + 'app.element(3).type_text("DELETE")\napp.element(7).click()\napp.type_text("a\\n")') == 0


@pytest.mark.parametrize("moves", ['app.element(5).focus()', 'app.element(9).close()'])
@pytest.mark.parametrize("calls", [1, 2])
async def test_enter_after_the_code_moved_the_keyboard_is_judged_by_the_dialog(moves, calls):
    for shown, asks in ((TYPE_DELETE, 1), (TYPE_DELETE.replace("Type DELETE to delete it", "Name of the style"), 0)):
        run, _ = looking(shown.format("Confirm"))
        run.step.saw(shown.format("Confirm"))
        app = 'app = computer.app("Notepad")\n'
        steps = [f'{moves}\napp.press_key("Return")'] if calls == 1 else [moves, 'app.press_key("Return")']
        assert sum([await run.asked(app + step) for step in steps]) == asks


async def test_enter_where_nothing_was_seen_to_ask_about_is_not_read_for():
    run, looks = looking(DIALOG.format(*FONT, "Apply"))
    run.step.saw(DIALOG.format(*FONT, "Apply"))
    assert await run.asked('app = computer.app("Notepad")\napp.element(3).type_text("a", window=0)\napp.press_key("Return")') == 0
    assert looks == []


def test_a_link_that_answers_is_one_too():
    assert answer("link 确定") == "confirm" and answer("link Yes") == "yes"
    assert shown_in(DIALOG.format(*DELETE, "x").replace("button x", "link 确定"))[5].risky


def test_a_dialog_inside_a_page_is_judged_apart_from_the_page():
    page = ('Window 0: "Shop", App: "Browser"; window=0\nTree: full\n\t1 text Pay in 3 parts\n\t2 dialog Cookies\n'
            "\t\t3 text We use cookies\n\t\t4 button OK\n\t7 text Total\n\t8 button OK\n")
    shown = shown_in(page)
    assert not shown[4].risky and shown[8].risky


def test_each_window_is_judged_by_its_own_words():
    shown = shown_in('App: "Files".\nTree: full\nWindow 0: "Delete Folder" (current); window=0\n\t2 button Yes\n'
                       'Window 1: "Properties"; window=1\n\t4 button OK\n')
    assert shown[2].risky and not shown[4].risky


def test_a_part_or_one_element_tells_nothing():
    assert shown_in("Element 5:\nTree: full\n5 button OK\n") == {}
    assert shown_in(DIALOG.format(*FONT, "OK").replace("full", "diff")) == {}


def test_a_button_that_says_more_is_judged_by_its_own_words():
    for name in ("确认收货", "Confirm order", "确定并付款", "Yes, delete"):
        assert answer(f"button {name}") is None and risky_element(f"button {name}")
    assert answer("text OK") is None and answer("row OK") is None
