"""What the user said no to is remembered until they say something new, and a later step that does the same is not run.

The model's answers here are written by the test: how often the real model is right is not measured by it.
"""

import json

import pytest

from openskydive_bridge import ask_first, delete_item
from openskydive_bridge.app_bindings import UNKNOWN, App
from openskydive_bridge.ask_first import AskFirst
from openskydive_bridge.authorizer import NOT_RUN
from openskydive_bridge.confirmation import STEERED_NOTE
from openskydive_bridge.refused import Refused, without_folders

from .test_ask_first import EXPLORER, FOLDER, NOTHING, Judge, slow
from .test_delete_item import DOCS, Disk, desk, says
from .test_normal_mode import steps

SEND = ("Send the reply", 'computer.app("Explorer").element(7).click()')
BY_KEY = ("Press Return", 'computer.app("Explorer").press_key("Return", window=0)')
READ = ("Look", 'computer.app("Explorer").read()')
AT_A_POINT = 'app = computer.app("Explorer")\napp.click(at=app.point((3, 4), window=1))'
AGAIN, OTHER = '{"refused": "again"}', '{"refused": "other"}'


def refused(answer, *, task="never", safe=True, tree=FOLDER):
    """A run whose user says no to the first question and yes to any other, and whose model gives this answer about a step."""
    judge = Judge(answer, task)
    run = steps(safe=safe, apps=EXPLORER, element="button Next")
    run.authorize.ask_first = AskFirst(judge, "Send it", (), lambda text: run.authorize.hides(run.authorize.scrub(text)))
    run.authorize.saw(tree)
    run.asked = []

    async def answer_no(question, allow, shown=None):
        run.asked.append(question)
        return len(run.asked) > 1
    run.authorize._answer = answer_no  # noqa: SLF001
    return run, judge


async def test_the_same_in_another_way_is_not_run_and_not_asked_about():
    run, judge = refused(AGAIN)
    assert await run.authorize(*SEND) == NOT_RUN["act"] and judge.steps == []
    assert await run.authorize(*BY_KEY) == NOT_RUN["act"] == await run.authorize(*SEND)
    assert len(run.asked) == 1 and len(judge.steps) == 1  # the very same step needs no model
    assert "- Send the reply (on: button Next)" in judge.steps[0] and BY_KEY[1] in judge.steps[0]


@pytest.mark.parametrize("model", ["wrong", "private", "none"])
@pytest.mark.parametrize("safe", [False, True])
@pytest.mark.parametrize("code", [
    SEND[1], BY_KEY[1], AT_A_POINT, 'computer.app("Explorer").press_key("Return", window=w)',
    f'{BY_KEY[1].replace("Return", "Tab").replace("window=0", "window=2")}\n{BY_KEY[1]}'], ids=["element", "key", "point", "a name for the window", "two windows"])
async def test_the_very_same_step_is_not_run_whatever_its_title_and_with_no_model_asked(code, safe, model):
    run, judge = refused(OTHER, safe=safe)
    assert await run.authorize("Send the reply", code, always_ask=True) == NOT_RUN["act"]
    run.authorize.ask_first.private = model == "private"
    if model == "none":
        run.authorize.ask_first.without_model()
    assert await run.authorize("Go on", code) == NOT_RUN["act"] == await run.authorize("Send the reply", code, always_ask=True)
    assert len(run.asked) == 1 and judge.steps == []
    run.authorize.new_app_request("Send it after all")
    assert await run.authorize("Send the reply", code) is None


@pytest.mark.parametrize("code, tree", [
    (SEND[1].replace("7", "8"), FOLDER), (SEND[1].replace("Explorer", "Notes"), FOLDER), (BY_KEY[1].replace("window=0", "window=1"), FOLDER)], ids=["element", "app", "window"])
async def test_another_target_is_not_held_back_by_it(code, tree):
    run, _ = refused(OTHER, safe=False)
    first = BY_KEY[1] if "press_key" in code else SEND[1]
    assert await run.authorize("Send the reply", first, always_ask=True) == NOT_RUN["act"]
    run.authorize.saw(tree)
    assert await run.authorize("Go on", code) is None


@pytest.mark.parametrize("code", [AT_A_POINT, SEND[1]])
async def test_a_name_on_it_that_comes_goes_or_changes_makes_it_no_other_step(code):
    run, judge = refused(OTHER, safe=False)
    at_it = {code.splitlines()[-1]: 'app.element(7).click()'}
    for listed, tree in ((at_it, FOLDER), ({}, FOLDER.replace("button Next", "button Back")), (at_it, FOLDER)):
        run.authorize._labels.stand_for(listed)  # noqa: SLF001
        run.authorize.saw(tree)
        assert await run.authorize("Send the reply", code, always_ask=True) == NOT_RUN["act"]
    assert len(run.asked) == 1 and judge.steps == []


@pytest.mark.parametrize("line", ["", 'app = computer.app("Explorer")\n'], ids=["the name of an earlier step", "a name that it gives itself"])
@pytest.mark.parametrize("now", [App("Notes"), App("Explorer"), UNKNOWN, None], ids=["another app", "the same again", "not known", "not bound"])
async def test_a_name_that_stands_for_something_else_by_now_makes_it_no_other_step(now, line):
    run, judge = refused(OTHER, safe=False)
    code = f'{line}app.press_key("Return", window=0)'
    assert await run.authorize("Send the reply", code, always_ask=True, names={"app": App("Explorer")}) == NOT_RUN["act"]
    assert await run.authorize("Go on", code, names={"app": now} if now else {}) == NOT_RUN["act"]
    assert await run.authorize("Go on", 'computer.app("Notes").press_key("Return", window=0)') is None  # written out, it is judged as any other
    assert len(run.asked) == 1


async def test_nor_does_an_element_that_an_earlier_step_left_under_its_name():
    run, judge = refused(OTHER, safe=False)
    for button in (7, 7, 8):
        run.authorize._kept.note(f'b = computer.app("Explorer").element({button}).click')  # noqa: SLF001
        assert await run.authorize("Send the reply", "b()", always_ask=not run.asked) == NOT_RUN["act"]
    assert await run.authorize("Go on", SEND[1].replace("7", "8")) is None and len(run.asked) == 1


async def test_the_same_in_other_words_is_left_to_the_model():
    run, judge = refused(AGAIN)
    await run.authorize("Send the reply", BY_KEY[1], always_ask=True)
    assert await run.authorize("Go on", BY_KEY[1].replace("Return", "Enter")) == NOT_RUN["act"] and len(judge.steps) == 1


async def test_a_click_at_a_button_s_own_place_is_told_by_the_button():
    run, judge = refused(OTHER)
    await run.authorize(*SEND)
    at_it = 'computer.app("Explorer").click(at=(3, 4), window=0)'
    run.authorize._labels.stand_for({at_it: SEND[1]})  # noqa: SLF001
    await run.authorize("Go on", at_it)
    assert "It acts on: button Next" in judge.steps[0]


@pytest.mark.parametrize("answer", [OTHER, "", "again or other", OSError("down"), slow])
async def test_another_step_and_one_that_was_not_judged_go(answer, monkeypatch):
    monkeypatch.setattr(ask_first, "STEP_S", 0.05)
    run, judge = refused(answer)
    await run.authorize(*SEND)
    assert await run.authorize(*BY_KEY) is None and len(judge.steps) == 1


async def test_a_step_that_only_looks_is_not_judged():
    run, judge = refused(AGAIN)
    await run.authorize(*SEND)
    assert await run.authorize(*READ) is None and judge.steps == []


async def test_new_words_of_the_user_clear_it():
    run, judge = refused(AGAIN)
    await run.authorize(*SEND)
    run.authorize.new_app_request("Send it after all")
    assert await run.authorize(*BY_KEY) is None and judge.steps == []


async def test_a_question_that_new_words_took_back_is_not_remembered():
    run, judge = refused(AGAIN)

    async def withdrawn(question, allow, shown=None):
        run.authorize._confirmations.withdraw()  # noqa: SLF001
        return False
    says_yes, run.authorize._answer = run.authorize._answer, withdrawn  # noqa: SLF001
    await run.authorize(*SEND)
    run.asked.append("the one before")
    run.authorize._answer = says_yes  # noqa: SLF001
    assert await run.authorize(*BY_KEY) is None and judge.steps == []


async def test_a_step_that_is_judged_anyway_is_asked_about_in_the_same_request():
    run, judge = refused('{"step": "deletes_for_good"}', task="might", safe=False)
    assert await run.authorize(*SEND) == NOT_RUN["act"]
    assert len(judge.steps) == 1 and "said no" not in judge.steps[0]  # nothing was refused yet: as it always was
    judge.answers["step"] = '{"step": "deletes_for_good", "refused": "again"}'
    assert await run.authorize(*BY_KEY) == NOT_RUN["act"] and len(run.asked) == 1
    judge.answers["step"] = '{"step": "no", "refused": "other"}'
    assert await run.authorize("Open it", SEND[1].replace("click()", "click(count=2)")) is None
    assert len(judge.steps) == 3 and "- Send the reply (on: button Next)" in judge.steps[2]


async def test_no_answer_to_the_one_request_still_asks_about_deleting_and_is_not_asked_again():
    run, judge = refused('{"step": "deletes_for_good"}', task="might", safe=False)
    await run.authorize(*SEND)
    judge.answers["step"] = OSError("down")
    assert await run.authorize(*BY_KEY) is None and len(run.asked) == 2 and len(judge.steps) == 2


async def test_nothing_is_sent_in_private_mode_or_without_a_model():
    run, judge = refused(AGAIN)
    await run.authorize(*SEND)
    run.authorize.ask_first.private = True
    assert await run.authorize(*BY_KEY) is None
    run.authorize.ask_first.private = False
    run.authorize.ask_first.without_model()
    assert await run.authorize("Press Tab", 'computer.app("Explorer").press_key("Tab", window=0)') is None
    assert judge.steps == []


async def test_what_a_field_holds_is_not_sent():
    run, judge = refused(OTHER, tree='Window 0, App: "Explorer"\nTree: full\n\t7 text field (focused) Message, Value: "my own words"\n')
    await run.authorize(*SEND)
    await run.authorize("Click it", SEND[1].replace("click()", 'click(count=2)'))
    assert judge.steps and "Message" in judge.steps[0] and "my own words" not in "".join(judge.steps)


async def test_an_item_not_to_delete_is_not_deleted_in_another_way():
    run = desk(files := Disk("a.txt", "b.txt"), "Permanently delete a.txt and look at b.txt", says(), yes=False)
    assert await run.authorize.delete_item(["a.txt"], True) == (False, delete_item.DECLINED)
    told = []

    async def judge(question):
        told.append(question)
        return AGAIN
    run.authorize.ask_first = AskFirst(judge, "Permanently delete a.txt")
    assert await run.authorize("Clean up", 'computer.app("Explorer").element(7).click()') == NOT_RUN["act"]
    [question] = [one for one in told if "said no" in one]
    assert "a.txt" in question and DOCS not in question and json.dumps(DOCS) not in question
    assert not files.deleted and len(run.asked) == 1


async def test_an_item_whose_deleting_was_refused_as_a_step_is_not_deleted_by_the_tool():
    async def judge(question):
        return AGAIN if "said no" in question else await says()(question)
    run = desk(files := Disk("a.txt"), "Delete a.txt", judge)
    run.authorize.refused.add("Delete a.txt in the terminal")
    assert await run.authorize.delete_item(["a.txt"], False) == (False, delete_item.DECLINED) and not files.deleted
    run.authorize.new_app_request("Yes, delete it")
    assert (await run.authorize.delete_item(["a.txt"], False))[0]


async def test_without_a_no_nothing_more_is_asked_of_the_model():
    run, judge = refused(NOTHING, task="might", safe=False)
    assert await run.authorize("Open it", SEND[1]) is None
    assert "refused" not in judge.steps[0] and "said no" not in judge.steps[0]


async def test_the_record_tells_what_was_refused_and_nothing_of_a_password():
    run, _ = refused(AGAIN)
    kept = run.authorize.refused
    assert not kept
    await run.authorize(*SEND)
    assert [(one.title, one.names) for one in kept] == [("Send the reply", "button Next")]
    kept.clear()
    kept.add()  # a step that may type a password
    assert kept and kept.told() == ()
    run.authorize.new_app_request("Send it after all")
    assert not kept


async def test_new_words_while_the_step_is_judged_are_told_and_not_the_old_no():
    run, _ = refused(AGAIN)
    await run.authorize(*SEND)

    async def judge(question):
        run.authorize._confirmations.withdraw()  # noqa: SLF001
        run.authorize.new_app_request("Send it after all")
        return AGAIN
    run.authorize.ask_first = AskFirst(judge, "Send it")
    assert await run.authorize(*BY_KEY) == STEERED_NOTE


async def test_new_words_while_a_deletion_is_judged_are_told_and_not_the_old_no():
    async def judge(question):
        if "said no" not in question:
            return await says()(question)
        run.authorize._confirmations.withdraw()  # noqa: SLF001
        run.authorize.new_app_request("Yes, delete it")
        return AGAIN
    run = desk(files := Disk("a.txt"), "Delete a.txt", judge)
    run.authorize.refused.add("Delete a.txt in the terminal")
    assert await run.authorize.delete_item(["a.txt"], False) == (False, STEERED_NOTE) and not files.deleted


async def test_a_step_without_a_title_is_known_by_what_it_pressed():
    run, judge = refused(AGAIN, tree='Window 0, App: "Explorer"\nTree: full\n\t7 button Send\n')
    assert await run.authorize("", SEND[1]) == NOT_RUN["act"]
    assert await run.authorize(*BY_KEY) == NOT_RUN["act"]
    assert "(on: button Send)" in judge.steps[0]


async def test_a_name_that_an_earlier_step_left_is_told_with_what_it_is():
    run, judge = refused(OTHER)
    await run.authorize(*SEND)
    run.authorize._kept_by = lambda code: ['b = computer.app("Explorer").element(7)']  # noqa: SLF001
    await run.authorize("Go on", "b.click()")
    assert "element(7)" not in judge.steps[-1] and "It acts on: button Next" in judge.steps[-1]


@pytest.mark.parametrize("text, sent", [
    ("Delete C:\\Users\\alice\\My Files\\a.txt", "Delete a.txt"), ("Open D:/work/plans/", "Open plans"),
    ("open('C:\\\\Users\\\\alice\\\\a.txt', 1)", "open('a.txt', 1)"), ("\\\\server\\share\\a b.txt", "a b.txt"),
    ("Copy C:\\Users\\alice\\Private\\x.txt to D:\\Clients\\Bob\\y.txt", "Copy x.txt to y.txt"),
    ("Copy C:\\Users\\alice\\x.txt, D:\\Clients\\y.txt", "Copy x.txt, y.txt"), ("把 C:\\Users\\alice\\x.txt 复制到 D:\\Clients\\Bob\\y.txt", "把 x.txt 复制到 y.txt"),
    ("复制 C:\\a\\x.txt到D:\\b\\y.txt", "复制 x.txt到y.txt"), ("Open C:\\Users\\alice", "Open the home folder"), ("ls /home/alice", "ls the home folder"),
    ("rm -r /home/alice/build now", "rm -r build now"), ("cat ~/notes/a.txt", "cat a.txt"),
    ("Go to https://example.com/a/b", "Go to https://example.com/a/b"), ("18/25/2 and 3 / 4", "18/25/2 and 3 / 4")])
def test_of_a_path_only_the_last_name_is_sent(text, sent):
    assert without_folders(text) == sent


async def test_no_folder_of_a_path_is_sent():
    run, judge = refused(OTHER, tree='Window 0, App: "Explorer"\nTree: full\n\t7 button C:\\Users\\alice\\Private\n')
    await run.authorize("Delete C:\\Users\\alice\\a.txt", SEND[1])
    await run.authorize("Delete C:\\Users\\alice\\a.txt again", BY_KEY[1])
    assert "Delete a.txt (on: button Private)" in judge.steps[0] and "alice" not in judge.steps[0]


def test_deleting_the_folder_of_an_item_not_to_delete_is_the_same():
    no = Refused()
    no.add("Delete a.txt", path="D:\\Work\\a.txt")
    assert no.item("d:\\work\\A.txt") and no.item("D:\\Work") and not no.item("D:\\Work\\a") and not no.item("D:\\Wor")
