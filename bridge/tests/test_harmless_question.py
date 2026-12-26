"""``grave: false`` on a question: only one that nothing says is about paying, sending, deleting or running a command."""

import pytest

from openskydive_bridge.arbiter import Arbiter
from openskydive_bridge.authorizer import Authorizer
from openskydive_bridge.confirmation import Confirmations
from openskydive_bridge.gate import Gate
from openskydive_bridge.run import Run
from openskydive_bridge.runs_commands import Apps, names
from openskydive_bridge.scope import EveryApp

from .test_always_ask import agreement

TREE = ('Window 0: "Form", App: "Notes"; window=0\nTree: full\n\t0 standard window Form\n\t4 text field Name\n'
        "\t5 button Next\n\t6 button Send\n\t7 button Buy +¥30\n")
APPS = Apps(commands=names(["Terminal"]), launchers=names(["SearchHost"]), others=names(["Notes", "Wizard"]), front_name="Notes")
POINT = 'computer.click(target=computer.app("Notes").point((40, 30), window=0))'


async def asked(code, title="Go on", *, confirm_all=False, kept=(), **options) -> list[dict]:
    """The fields of the questions this one step opens."""
    confirmations, questions = Confirmations(), []

    def emit(event):
        if event.type == "confirm":
            questions.append(event.fields)
            confirmations.answer(event.fields["id"], True)

    run = Run("t1", emit)
    arbiter = Arbiter(lambda: confirmations.waiting)
    arbiter.begin(run.say)
    step = Authorizer(run, Gate("act", EveryApp(), confirm=True, confirm_all=confirm_all), confirmations, arbiter,
                      on_refused=lambda title, code: None, runs_commands=lambda: APPS)
    step.saw(TREE)
    for before in kept:
        await step("Go on", before)
        questions.clear()
    await step(title, code, **options)
    return questions


async def test_taking_over_the_mouse_alone_is_harmless():
    assert [q.get("grave") for q in await asked(POINT)] == [False]


@pytest.mark.parametrize("code", ['computer.app("Notes").element(5).click()',
                                  'app = computer.app("Notes")\nprint(app.element(4).type_text("Ada").status)',
                                  'computer.app("Notes").press_key("ctrl+a")',
                                  'computer.app("Notes").press_key("escape")'])
async def test_a_plain_step_asked_about_only_because_every_step_is_is_harmless(code):
    assert [q.get("grave") for q in await asked(code, confirm_all=True)] == [False]


def app(rest):
    return f'computer.app("Notes").{rest}'


@pytest.mark.parametrize("code, title, options", [
    (POINT, "Pay the order", {}),
    (POINT, "Send the mail", {}),
    (POINT, "删除文件", {}),
    (POINT, "Go on", {"risky": True}),
    (POINT, "Go on", {"always_ask": True}),
    (app("element(6).click()"), "Go on", {}),  # Send
    (app("element(7).click()"), "Go on", {}),  # a price
    (app("element(9).click()"), "Go on", {}),  # never seen
    (app('element("Buy").click()'), "Go on", {}),
    (app('press_key("enter")'), "Go on", {}),
    (app('press_key("Space")'), "Go on", {}),
    (app('press_key("del")'), "Go on", {}),
    (app('press_key("ctrl+enter")'), "Go on", {}),
    (app('press_key("ctrl+d")'), "Go on", {}),
    (app('press_key("ctrl+f")'), "Go on", {}),
    (app('press_key("ctrl+s")'), "Go on", {}),
    (app('press_key("ctrl+w")'), "Go on", {}),
    (app('press_key("alt+f4")'), "Go on", {}),
    (app('type_text("hello\\n")'), "Go on", {}),
    (app("type_text(words)"), "Go on", {}),
    ('app = computer.app("Notes")\napp.drag(app.point((1, 2)), app.point((3, 4)))', "Go on", {}),
    (app("close_window(0)"), "Go on", {}),
    ("press(computer)", "Go on", {}),
    ('press = computer.click\npress(target=computer.app("Notes").point((1, 2)))', "Go on", {}),
    ("for n in (5, 6):\n    " + app("element(n).click()"), "Go on", {}),
    ('computer.app("Terminal").type_text("ls")', "Go on", {}),
    ('computer.app("SearchHost").type_text("notes")', "Go on", {}),
])
async def test_any_other_question_does_not_say_so(code, title, options):
    questions = await asked(code, title, confirm_all=True, **options)
    assert len(questions) == 1 and "grave" not in questions[0]


async def test_the_question_to_a_method_an_earlier_step_kept_does_not_say_so():
    questions = await asked('send("Ada")', confirm_all=True, kept=['send = computer.app("Notes").type_text'])
    assert questions and all("grave" not in q for q in questions)


async def test_repeated_clicking_does_not_say_so():
    code = 'computer.click(target=computer.app("Wizard").point((195, 214), window=0))'
    questions = await asked(code, always_ask=True, repeat=agreement())
    assert len(questions) == 1 and "grave" not in questions[0]
