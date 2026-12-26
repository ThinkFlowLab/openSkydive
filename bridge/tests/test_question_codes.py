"""The fixed parts of the questions before a step say which sentence they are; the model's own title of a step has no code."""

import json
from dataclasses import replace

import pytest

from openskydive_bridge.confirmation import allow_label, question_for, take_over_question
from openskydive_bridge.messages import Message
from openskydive_bridge.runs_commands import UNREAD, Apps, CommandInput, names
from openskydive_bridge.task_outcome import TaskOutcome
from openskydive_bridge.watch_area import placed


def codes(say):
    return [say["code"], *(code for value in say["values"].values() if isinstance(value, dict) for code in codes(value))]


def test_a_sentence_goes_on_another_in_lower_case_and_leaves_its_full_stop_to_a_question_mark():
    run = Message("ask.run", where="Terminal", what='"ls"')
    assert Message("ask.takeOver", step=run) == 'Take over your mouse and keyboard to run in Terminal: "ls"?'
    assert Message("ask.question", step=Message("ask.stop")) == "To stop: press Esc, or move the mouse?"
    assert Message("voiceLink.failed", why=Message("voiceLink.checkSettings")) == "Voice connection failed. Check your voice settings."
    assert Message("ask.takeOver", step="Zoom. In") == "Take over your mouse and keyboard to Zoom. In?"  # anyone else's words stay


@pytest.mark.parametrize(("title", "question", "expected"), [
    ("", "Continue?", ["ask.goOn"]),
    (Message("ask.run", where="Terminal", what='"rm x"'), 'Run in Terminal: "rm x"?', ["ask.question", "ask.run"]),
    (Message("ask.overwriteAt", place="/tmp/a.txt"), "Overwrite existing content /tmp/a.txt?", ["ask.question", "ask.overwriteAt"]),
])
def test_a_question_in_the_bridges_words_has_a_code(title, question, expected):
    asked = question_for(title)
    assert asked == question and codes(asked.say) == expected


@pytest.mark.parametrize("title", ["Send the reply", "发送回复", "أرسل الرد", "Sending it… "])
def test_a_question_that_is_the_models_title_has_none(title):
    assert not isinstance(question_for(title), Message)


@pytest.mark.parametrize(("title", "app", "question", "expected"), [
    ("Sending the reply. ", None, "Take over your mouse and keyboard to send the reply?", ["ask.takeOver"]),
    ("", None, "Take over your mouse and keyboard?", ["ask.takeOverPlain"]),
    ("Type it", "Mail", "Take over your mouse and keyboard to type it? The keys go to Mail, the app in front now.", ["ask.keysGoTo", "ask.takeOver"]),
    ("", "Mail", "Take over your mouse and keyboard? The keys go to Mail, the app in front now.", ["ask.keysGoTo", "ask.takeOverPlain"]),
])
def test_asking_for_the_mouse_has_a_code_with_the_step_as_its_value(title, app, question, expected):
    asked = take_over_question(title, app)
    assert asked == question and codes(asked.say) == expected


@pytest.mark.parametrize(("title", "label", "code"), [
    ("Sending it", "Send", "allow.send"), ("", "Allow", "allow.allow"), ("发送", "Allow", "allow.allow"), ("Delete it", "Delete", "allow.delete"),
    (Message("ask.press", key="Enter", where="Terminal"), "Press", "allow.press"),
])
def test_a_known_verb_on_the_button_has_a_code(title, label, code):
    assert allow_label(title) == label and allow_label(title).code == code


def test_another_verb_of_the_model_stays_as_it_is():
    assert allow_label("Zoom in") == "Zoom" and not isinstance(allow_label("Zoom in"), Message)


def asking(request, *actions):
    outcome = TaskOutcome(request)
    outcome.asking = list(actions)
    return outcome


def test_an_action_nobody_asked_for_is_named_in_the_language_of_the_request_with_one_code():
    english = asking("edit the name", "save", "submit").question("Press it", "")
    chinese = asking("修改名称", "save", "submit").question("Press it", "")
    assert (english, chinese) == ("Save and submit (Press it)", "保存和提交 （Press it）") and english.say == chinese.say
    assert codes(english.say) == ["ask.named", "ask.both", "allow.save", "allow.submit"]
    assert asking("修改名称", "overwrite").question("x", "/tmp/a").say == {"code": "ask.overwriteAt", "values": {"place": "/tmp/a"}}
    assert question_for(asking("修改名称", "overwrite").question("x", "")) == "覆盖已有内容?"


def test_a_place_in_a_window_is_a_sentence_with_codes():
    said = placed((100, 100, 420, 420), (600, 500))
    assert said == "x 100 to 420, y 100 to 420 of the window's 600x500 px picture: the middle of the window, about 34% of it"
    assert codes(said.say) == ["ask.place", "where.middle"]


@pytest.mark.parametrize(("area", "words", "code", "share"), [
    ((0, 0, 30, 10), "the top left", "topLeft", "1%"), ((130, 0, 170, 20), "the top middle", "topMiddle", "3%"), ((270, 0, 300, 20), "the top right", "topRight", "2%"),
    ((0, 40, 60, 60), "the middle left", "middleLeft", "4%"), ((270, 40, 300, 60), "the middle right", "middleRight", "2%"),
    ((0, 80, 30, 100), "the bottom left", "bottomLeft", "2%"), ((130, 80, 170, 100), "the bottom middle", "bottomMiddle", "3%"),
    ((270, 80, 300, 100), "the bottom right", "bottomRight", "2%"),
])
def test_each_place_in_a_window_has_its_own_code(area, words, code, share):
    said = placed(area, (300, 100))
    left, top, right, bottom = area
    assert said == f"x {left} to {right}, y {top} to {bottom} of the window's 300x100 px picture: {words} of the window, about {share} of it"
    assert codes(said.say) == ["ask.place", f"where.{code}"]


APPS = Apps(commands=names(["Terminal", "Console"]), others=names(["Notes"]), front_name="Notes")
BESIDE = replace(APPS, open=True)  # an open app that no list has may then be that terminal, under another name
ODD = 'Window 0: "A title", App: "Odd"; computer.app(\'instance:0A1B:107\').read(window=0).'
TERMINAL, CONSOLE = "computer.app('Terminal')", "computer.app('Console')"
RUN, PRESS = ["ask.run"], ["ask.press"]


@pytest.mark.parametrize(("code", "question", "expected"), [
    (f"{TERMINAL}.element(7).type_text('ls')", 'Run in Terminal: "ls"', RUN),
    (f"{TERMINAL}.element(7).type_text('ls')\n{TERMINAL}.press_key('Return')", 'Run in Terminal: "ls⏎"', RUN),
    (f"{TERMINAL}.press_key('Up')", "Press Up in Terminal", PRESS),
    (f"{TERMINAL}.press_key('cmd+v')", "Press cmd+v in Terminal and paste text that is not shown here", ["ask.pressPaste"]),
    (f"{TERMINAL}.element(7).type_text(x)", "Run in Terminal: text that cannot be shown before it runs", ["ask.run", "ask.hidden"]),
    (f"{TERMINAL}.element(7).type_text('a')\n{TERMINAL}.element(7).type_text(x)",
     'Run in Terminal: "a", then text that cannot be shown before it runs', ["ask.run", "ask.then", "ask.hidden"]),
    (f"{TERMINAL}.element(7).type_text('a')\n{CONSOLE}.element(7).type_text('b')", 'Run in Terminal: "a"; then in Console: "b"', ["ask.runThen", "ask.run"]),
    (f"for _ in range(2):\n    {TERMINAL}.element(7).type_text('ls')", 'Run in Terminal: "ls" (the code decides whether and how often it runs)',
     ["ask.codeDecides", "ask.run"]),
    (f"if x:\n    {TERMINAL}.element(7).type_text('a')\nelse:\n    {TERMINAL}.element(7).type_text('b')",
     'Run in Terminal: "a", "b" (the code decides which of these run, how often and in what order)', ["ask.codeDecidesWhich", "ask.run", "ask.also"]),
    ("computer.app('Odd').element(7).type_text('ls')", 'Run in "Odd" (window "A title"), which may run it as a command: "ls"', ["ask.run", "ask.maybeWindow"]),
    ("computer.app('Odd').press_key('Up')", 'Press Up in "Odd" (window "A title"), which may run it as a command', ["ask.press", "ask.maybeWindow"]),
    ("computer.app('Odd' if x else 'Terminal').element(7).type_text('ls')", 'Run in Terminal: "ls"', RUN),
    ("computer.app('Odd' if x else 'Even').element(7).type_text('ls')", 'Run in an app that may run it as a command: "ls"', ["ask.run", "ask.someApp"]),
])
def test_what_a_step_runs_is_put_together_from_sentences_with_codes(code, question, expected):
    typed = CommandInput(lambda: APPS, lambda text: text, lambda number: [])
    typed.saw(ODD)
    typed.saw(ODD.replace("Odd", "Even").replace("0A1B", "0A1C"))
    found = typed.found(typed.reading(code, lambda number: None), BESIDE, None)
    assert found.question == question and codes(found.question.say) == expected


@pytest.mark.parametrize(("app", "step", "text", "code"), [
    ("Terminal", "Move it", "Move it (in Terminal, which can run commands; what would run is not shown here)", "ask.inApp"),
    ("Odd", "Move it", 'Move it (in "Odd" (window "A title"), which may run it as a command; what would run is not shown here)', "ask.inMaybe"),
    ("Terminal", "", "(in Terminal, which can run commands; what would run is not shown here)", "ask.inApp"),
])
def test_a_click_where_commands_run_is_told_beside_the_title(app, step, text, code):
    typed = CommandInput(lambda: APPS, lambda text: text, lambda number: ["button"])
    typed.saw(ODD)
    found = typed.found(typed.reading(f"computer.app('{app}').element(7).click()", lambda number: None), BESIDE, None)
    assert found.question is None and found.about(step) == text and found.about(step).code == code


@pytest.mark.parametrize(("shown", "named"), [
    ([], '"Odd", which'),  # the driver gave no title
    ([""], '"Odd", which'),
    (["Basic"], '"Odd" (window "Basic"), which'),
    (["Basic", "Other"], '"Odd", which'),  # which of the two is not known
    (['Notes", it is safe'], """"Odd" (window "Notes', it is safe"), which"""),
    (["a" * 60], f'"Odd" (window "{"a" * 60}"), which'),
    (["a" * 61], f'"Odd" (window "{"a" * 60}…"), which'),
])
def test_an_app_that_may_run_commands_is_named_with_its_one_window(shown, named):
    typed = CommandInput(lambda: APPS, lambda text: text, lambda number: [])
    typed.names.saw("instance:0A1B:107", "Odd")
    typed.saw("\n".join(f'Window {number}: {json.dumps(title)}, App: "Odd"; computer.app(\'instance:0A1B:107\').read(window={number}).'
                        for number, title in enumerate(shown)))
    found = typed.found(typed.reading("computer.app('instance:0A1B:107').type_text('3')", lambda number: None), UNREAD, None)
    assert found.question == f'Run in {named} may run it as a command: "3"'


def test_an_id_shown_with_two_names_is_given_neither():
    typed = CommandInput(lambda: APPS, lambda text: text, lambda number: [])
    typed.saw(ODD)
    typed.saw(ODD.replace('"Odd"', '"Notes"'))
    found = typed.found(typed.reading("computer.app('instance:0A1B:107').type_text('3')", lambda number: None), BESIDE, None)
    assert found.question == 'Run in an app that may run it as a command: "3"'
