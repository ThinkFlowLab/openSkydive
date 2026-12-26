"""One yes hands the mouse and keyboard over for the whole task (the user's decision, 2026-12-26), whichever apps it works
in. A pause, a stop, a new instruction and the task's end each end it, and only the takeover itself is covered."""

import pytest

from openskydive_bridge import arbiter as arbiter_module
from openskydive_bridge.confirmation import take_over_question
from openskydive_bridge.hands_off import HandsOff
from openskydive_bridge.runs_commands import Apps, names

from .test_always_ask import agreement, authorizer_for

APPS = Apps(commands=names(["Terminal"]), launchers=names(["SearchHost"]), files=names(["Explorer"]), others=names(["Notes", "Paint", "Wizard", "Explorer", "Far PC"]), front_name="Notes")
TREE = ('Window 0: "Form", App: "Notes"; window=0\nTree: full\n\t5 button Next\n\t6 button Send\n')
WHOLE = "Take over your mouse and keyboard for the rest of this task, beginning with this step: click Next?"


def at(app, x=40):
    return f'computer.click(target=computer.app("{app}").point(({x}, 30), window=0))'


class Run:
    """One task's steps through the Authorizer; the person says yes to every question."""

    def __init__(self):
        self.step, self.arbiter, self.questions = authorizer_for(confirm=True, runs_commands=lambda: APPS)

    async def asked(self, code, title="Go on", **options) -> int:
        before = len(self.questions)
        if await self.step(title, code, **options) is None:
            self.step.step_ended("tool_result", {"result": ""})
        return len(self.questions) - before


@pytest.fixture
def run():
    run = Run()
    run.step.saw(TREE)
    return run


async def test_one_yes_is_for_the_whole_task_and_says_so(run):
    assert await run.asked(at("Notes"), "Click Next") == 1 and run.questions == [WHOLE]
    for code in (at("Notes", 90), at("Paint"), at("Notes"), 'computer.scroll(0, 3, at=(5, 5))',
                 'app = computer.app("Paint")\ncomputer.drag(app.point((1, 2)), app.point((30, 40)))'):
        assert await run.asked(code) == 0, code


async def test_a_step_is_told_to_ask_or_not_as_it_will(run):
    assert await run.step.asks("Click Next", at("Notes"))
    await run.asked(at("Notes"))
    assert not await run.step.asks("Click Next", at("Notes"))
    assert await run.step.asks("Delete it", at("Notes")) and await run.step.asks("Go on", 'computer.press_key("del")')


async def test_a_no_covers_nothing(run):
    answers = iter([False, True])
    ask = run.step._ask  # noqa: SLF001

    async def answered(*args, **more):
        await ask(*args, **more)
        return next(answers)
    run.step._ask = answered  # noqa: SLF001
    assert await run.asked(at("Notes")) == 1
    assert await run.asked(at("Notes")) == 1
    assert await run.asked(at("Notes")) == 0


@pytest.mark.parametrize("ends", ["a pause", "a new instruction"])
async def test_a_pause_and_a_new_instruction_end_it(run, ends):
    assert await run.asked(at("Notes")) == 1
    if ends == "a pause":
        run.arbiter.signal(arbiter_module.pause_button("Paused."))
        run.arbiter.signal(arbiter_module.resume_button())
    else:
        run.step._confirmations.withdraw()  # noqa: SLF001
    assert await run.asked(at("Notes")) == 1


async def test_the_next_task_asks_anew():
    for _ in range(2):
        assert await Run().asked(at("Notes")) == 1


@pytest.mark.parametrize("code, title", [
    (at("Notes"), "Send the mail"), (at("Notes"), "删除文件"), (at("Notes"), "Pay the order"),
    (at("Notes"), "发送邮件"), (at("Notes"), "付款"), (at("Notes"), "覆盖原文件"), (at("Notes"), "不保存"),
    (at("Notes"), "Click Replace to overwrite the file"),
    ('computer.click(target=computer.app("Notes").element(6))', "Go on"),  # Send
    (at("Terminal"), "Go on"),
    ('computer.press_key("delete")', "Go on"), ('computer.press_key("shift+delete")', "Go on"),
    ('computer.press_key("ctrl+d")', "Go on"), ('computer.press_key("ctrl+enter")', "Go on"),
    ('computer.press_key("Forward_Delete")', "Go on"), ('computer.press_key("backspace")', "Go on"),
    ("computer.press_key(key)", "Go on"),
    ("computer.drag((1, 2), (30, 40))", "Go on"),  # over whatever is there: the desktop, say
    ('computer.drag(computer.app("Explorer").point((1, 2)), computer.app("Explorer").point((30, 40)))', "Go on"),
    ('computer.drag(computer.app("Notes").point((1, 2)), computer.app("Paint").point((30, 40)))', "Go on"),
    ('drag = computer.begin_drag(computer.app("Notes").point((1, 2)))\ndrag.move_to(computer.app("Paint").point((3, 4)))',
     "Go on"),
    ("""eval("computer.press_key('delete')")""", "Go on"), ('getattr(computer, "click")(target=p)', "Go on"),
    ("press(computer)", "Go on"), ("click = computer.click\nclick(target=p)", "Go on"),
])
async def test_what_has_another_reason_or_is_not_shown_is_asked_about_all_the_same(run, code, title):
    assert await run.asked(at("Notes")) == 1
    run.step._aimed = True  # noqa: SLF001 - keys through ``computer`` need a click first
    assert await run.asked(code, title) == 1
    assert "rest of this task" not in run.questions[-1]


async def test_a_yes_to_a_step_with_another_reason_is_for_that_step(run):
    assert await run.asked(at("Notes"), "Send the mail") == 1
    assert run.questions == ["Take over your mouse and keyboard to send the mail?"]
    assert await run.asked(at("Notes")) == 1


async def test_steps_marked_risky_and_repeated_clicking_ask_on_their_own(run):
    assert await run.asked(at("Notes")) == 1
    assert await run.asked(at("Notes"), risky=True) == 1
    code = 'computer.click(target=computer.app("Wizard").point((195, 214), window=0))'
    assert await run.asked(code, always_ask=True, repeat=agreement()) == 1


@pytest.mark.parametrize("held_by", ["the pause button", "the person's hands"])
async def test_a_pause_while_a_step_waits_ends_the_yes_for_that_step_too(run, held_by):
    assert await run.asked(at("Notes")) == 1
    hands_off, first = run.step._hands_off_first, [True]  # noqa: SLF001

    async def held():
        if first and first.pop():
            run.arbiter.signal(arbiter_module.pause_button("Paused.") if held_by == "the pause button"
                               else arbiter_module.user_input("You moved."))
            run.arbiter.signal(arbiter_module.resume_button())
        await hands_off()
    run.step._hands_off_first = held  # noqa: SLF001
    assert await run.asked(at("Notes", 90)) == 1 and "rest of this task" in run.questions[-1]


FIELD = 'Window 0: "Form", App: "Notes"; window=0\nTree: full\n\t9 secure text field Password, Protected: true\n\t7 row Trash\n'


@pytest.mark.parametrize("code, title", [
    ('a = computer.app("Notes")\ncomputer.drag(a.element(5), a.element(7))', "Go on"),
    ('a = computer.app("Notes")\ncomputer.drag(a.point((1, 2)), a.element(7))', "Go on"),
    ('a = computer.app("Explorer")\ncomputer.drag(a.point((1, 2)), a.point((3, 4)))', "把文件拖到回收站"),
])
async def test_a_drag_that_may_drop_something_in_the_trash_is_asked_about_after_the_yes(run, code, title):
    run.step.saw(FIELD)
    assert await run.asked(at("Notes")) == 1
    assert await run.asked(code, title) == 1


async def test_text_is_typed_after_the_yes_unless_a_password_field_was_shown(run):
    assert await run.asked(at("Notes")) == 1
    run.step._aimed = True  # noqa: SLF001 - keys through ``computer`` need a click first
    for code in ('computer.type_text("hello")', 'computer.press_key("a")', 'computer.press_key("ctrl+c")'):
        assert await run.asked(code) == 0, code
    run.step.saw(FIELD)  # where the keyboard is, is not known
    for code, asked in (('computer.type_text("hello")', 1), ('computer.press_key("a")', 1), ('computer.press_key("ctrl+v")', 1),
                        ('computer.press_key("shift+insert")', 1), ('computer.press_key("ctrl+c")', 0)):
        assert await run.asked(code) == asked, code


async def test_typing_into_a_password_field_clicked_a_step_before_is_asked_about(run):
    run.step.saw(FIELD)
    assert await run.asked(at("Notes")) == 1
    await run.asked('computer.click(target=computer.app("Notes").element(9))')
    run.step._aimed = True  # noqa: SLF001 - keys through ``computer`` need a click first
    assert await run.asked('computer.type_text("x")') == 1


@pytest.mark.parametrize("keeps", ["press = app.press_key", "def press(key):\n    app.press_key(key)"])
async def test_a_key_sent_through_a_name_of_an_earlier_call_is_asked_about(run, keeps):
    assert await run.asked(at("Notes")) == 1
    await run.asked(f'app = computer.app("Notes")\n{keeps}')
    assert await run.asked('computer.click(target=app.element(5))\npress("ctrl+q")') == 1


async def test_an_app_kept_in_a_name_is_covered(run):
    assert await run.asked(at("Notes")) == 1
    await run.asked('app = computer.app("Notes")\nprint(app.read())')
    assert await run.asked("computer.click(target=app.point((9, 9), window=0))") == 0


async def test_a_step_whose_element_is_computed_goes_on_unless_a_button_to_ask_about_was_shown():
    code = 'a = computer.app("Notes")\nn = int(a.read().text[0])\ncomputer.click(target=a.element(n))'
    plain = Run()
    plain.step.saw(TREE.replace("Send", "Back"))
    assert [await plain.asked(code) for _ in range(3)] == [1, 0, 0]
    risky = Run()
    risky.step.saw(TREE)
    assert await risky.asked(code) == 1 and "rest of this task" not in risky.questions[0]


def test_the_question_names_the_app_in_front_for_keys():
    assert take_over_question("", "Mail", whole_task=True) == (
        "Take over your mouse and keyboard for the rest of this task? The keys go to Mail, the app in front now.")


def test_the_question_says_how_to_pause_where_moving_the_mouse_does():
    assert take_over_question("Click Next", "Mail", whole_task=True, hand_pauses=True) == (
        WHOLE + " The keys go to Mail, the app in front now. Keep moving the mouse to pause.")
    assert take_over_question("Click Next", hand_pauses=True) == "Take over your mouse and keyboard to click Next?"


@pytest.mark.parametrize("sees", [True, False])
async def test_the_question_promises_that_only_where_the_pointer_can_be_read(run, sees):
    run.step._hands_off = HandsOff(None, pointer=(lambda: (0, 0)) if sees else None)  # noqa: SLF001
    assert await run.asked(at("Notes"), "Click Next") == 1
    assert run.questions == [WHOLE + " Keep moving the mouse to pause." if sees else WHOLE]


@pytest.mark.parametrize("title", ["输入 123", "输入 123。", "输入 123！"])
def test_a_title_in_chinese_leaves_its_mark_to_the_question(title):
    assert take_over_question(title, whole_task=True).values["step"] == "输入 123"


def tree(app, *lines, kind="full"):
    return f'Window 0: "W", App: "{app}"; window=0\nTree: {kind}\n' + "".join(f"\t{line}\n" for line in lines)


# What a window has where the app draws the rest itself, as a remote desktop does.
FRAME = ("70 window Far PC", "71 pane Input Capture Window", "72 button Close")
LINES = ('computer.type_text("dir\\n")', 'computer.press_key("enter")', 'computer.press_key("ctrl+v")', 'computer.press_key("Return")')


async def after_the_yes(run, app, code):
    await run.asked(at(app))
    run.step._aimed = True  # noqa: SLF001 - keys through ``computer`` need a click first
    return await run.asked(code)


@pytest.mark.parametrize("code", LINES)
@pytest.mark.parametrize("shown", [tree("Far PC", *FRAME), None], ids=["only a frame", "no tree"])
async def test_a_line_typed_where_no_tree_shows_what_is_there_is_asked_about(run, code, shown):
    """A remote desktop: what is in it may be a command line."""
    if shown:
        run.step.saw(shown)
    assert await after_the_yes(run, "Far PC", code) == 1
    assert "rest of this task" not in run.questions[-1]
    assert await run.asked('computer.type_text("dir")') == 0  # runs nothing


@pytest.mark.parametrize("code", LINES)
async def test_a_line_typed_where_a_tree_shows_what_is_there_is_not(run, code):
    run.step.saw(tree("Notes", "80 document Text editor"))
    assert await after_the_yes(run, "Notes", code) == 0


async def test_the_last_whole_tree_of_an_app_counts(run):
    """A remote desktop's own window asks for the computer's name in a field first."""
    run.step.saw(tree("Far PC", "80 text field Computer"))
    run.step.saw(tree("Far PC", *FRAME))
    assert await after_the_yes(run, "Far PC", LINES[0]) == 1
    run.step.saw(tree("Far PC", "81 text field Name"))
    run.step.saw(tree("Far PC", "72 button Close", kind="diff"))  # the changes alone
    assert await run.asked(LINES[0]) == 0
