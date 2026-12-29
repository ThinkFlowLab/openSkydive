"""Safe mode asks before it types a password to sign in with, and says where it goes. A code, a payment password, one for
the computer itself and any field it cannot tell are the user's to type in both modes."""

from dataclasses import replace

import pytest

from openskydive_bridge.arbiter import pause_button
from openskydive_bridge.ask_first import AskFirst
from openskydive_bridge.authorizer import APPS_NOT_READ, INTERRUPTED, NAME_THE_FIELD, NOT_RUN, NOT_SEEN, THEIRS_TO_TYPE, THEIRS_UNLESS_ASKED

from .test_given_password import CODE, PAGE, SAID, YES, its_part, reads
from .test_normal_mode import CHAT, steps
from .test_question_codes import codes
from .test_terminal_input_asks import Reply, names

FIELD = "secure text field Password, Protected: true"


APPS = replace(CHAT, others=names(["Chat", "Notes", "微信", "Windows Security"]))


def left(safe):
    return THEIRS_UNLESS_ASKED if safe else THEIRS_TO_TYPE


def says_yes():
    """A model that would have the password typed, so that what leaves it to the user is openSkydive's own check."""
    async def judge(question):
        return its_part(question, YES)
    return AskFirst(judge, "Log in to Chat")


def shows(page=PAGE, fresh=None, safe=True):
    run = steps(safe=safe, apps=APPS)
    run.authorize.given = [SAID]
    run.authorize.ask_first = None if safe else says_yes()
    run.looks = reads(run, page if fresh is None else fresh)
    run.authorize.saw(page)
    return run


@pytest.mark.parametrize("safe", [True, False])
@pytest.mark.parametrize("field", [
    "text field Verification code", "text field 验证码", "text field One-time code", "secure text field PIN, Protected: true",
    "secure text field Payment password, Protected: true", "secure text field 支付密码, Protected: true",
    "secure text field Passcode, Protected: true", "secure text field CVV, Protected: true",
    "secure text field, Protected: true", "secure text field Secret, Protected: true",
])
async def test_a_code_a_payment_password_and_a_field_it_cannot_tell_are_the_users_in_both_modes(field, safe):
    run = shows(PAGE.replace(FIELD, field), safe=safe)
    assert await run.authorize("Fill in the form", CODE) == left(safe)
    assert run.questions == []


@pytest.mark.parametrize("page", [
    PAGE.replace("button Sign in", "button Pay ¥30"), PAGE.replace("button Sign in", "button 确认付款"),
    PAGE.replace("Chat", "Windows Security"), PAGE.replace("text field Name", "secure text field New password, Protected: true"),
    PAGE.replace("Tree: full", "Tree: diff"), PAGE.replace("\t4 " + FIELD + "\n", ""),
])
@pytest.mark.parametrize("safe", [True, False])
async def test_a_window_that_may_be_for_something_else_leaves_it_to_the_user(page, safe):
    code = CODE.replace("Chat", "Windows Security") if "Windows Security" in page else CODE
    run = shows(PAGE.replace("Chat", "Windows Security") if code != CODE else PAGE, page, safe=safe)
    assert await run.authorize("Fill in the form", code) == left(safe) and run.questions == []


@pytest.mark.parametrize("safe", [True, False])
@pytest.mark.parametrize("fresh", [Reply(False, "No such window"), Reply(True, "")])
async def test_a_window_that_cannot_be_read_leaves_it_to_the_user(fresh, safe):
    run = shows(fresh=fresh, safe=safe)
    assert await run.authorize("Fill in the form", CODE) == left(safe) and run.questions == []


@pytest.mark.parametrize("safe", [True, False])
@pytest.mark.parametrize("kind", ["commands", "launchers"])
async def test_an_app_that_runs_what_is_typed_leaves_it_to_the_user(kind, safe):
    run = steps(safe=safe, apps=replace(APPS, **{kind: names(["Chat"])}, others=names(["Notes"])))
    run.authorize.given, run.authorize.ask_first = [SAID], says_yes()
    reads(run)
    run.authorize.saw(PAGE)
    assert await run.authorize("Fill in the form", CODE) == left(safe) and run.questions == []


@pytest.mark.parametrize("safe", [True, False])
async def test_where_it_cannot_be_told_what_the_app_does_nothing_is_typed(safe, monkeypatch):
    run = shows(safe=safe)

    async def late(reading):
        raise TimeoutError
    monkeypatch.setattr(run.authorize, "_step_apps", late)
    assert await run.authorize("Fill in the form", CODE) == APPS_NOT_READ and run.questions == []


@pytest.mark.parametrize("title", ["Fill in the form", "Type password Blue-Fox7", "Type Blue-Fox7 into Mail", ""])
async def test_the_question_names_the_app_and_the_field_and_never_the_password(title):
    run = shows()
    assert await run.authorize(title, CODE) is None
    [asked] = run.questions
    assert "Chat" in asked and "Password" in asked and "Blue-Fox7" not in asked


async def test_the_question_can_be_told_in_the_language_of_the_interface():
    run = shows(PAGE.replace("Chat", "微信").replace("Password", "密码"))
    assert await run.authorize("登录", CODE.replace("Chat", "微信")) is None
    [asked] = run.questions
    assert "微信" in asked and "密码" in asked
    assert codes(asked.say) == ["ask.question", "ask.typesPassword"]


async def test_no_is_no():
    run = shows()
    confirmations = run.authorize._confirmations  # noqa: SLF001
    answer = confirmations.answer
    confirmations.answer = lambda which, allow: answer(which, False)
    assert await run.authorize("Fill in the form", CODE) == NOT_RUN["act"] and len(run.questions) == 1


async def test_a_window_that_changed_while_the_question_was_open_leaves_it_to_the_user():
    run, pages = shows(), [PAGE, PAGE.replace(FIELD, "text field Verification code")]

    async def look(code):
        return Reply(True, pages.pop(0))
    run.authorize.reads_with(look)
    assert await run.authorize("Fill in the form", CODE) == THEIRS_UNLESS_ASKED and len(run.questions) == 1 and pages == []


@pytest.mark.parametrize("code", [
    'app = computer.app("Chat")\napp.element(4).click()\napp.type_text("Blue-Fox7")',
    'computer.app("Chat").element(3).type_text("bob")\ncomputer.app("Chat").element(4).type_text("Blue-Fox7")',
    'computer.app("Chat").element(4).type_text("Blue-Fox7\\n")',
    'computer.app("Chat").element(4).paste("Blue-Fox7")\ncomputer.app("Chat").element(5).click()',
    'word = "Blue-Fox7"\ncomputer.app("Chat").element(4).type_text(word)\ncomputer.app("Chat").element(5).click()',
])
@pytest.mark.parametrize("safe", [True, False])
async def test_a_step_that_does_more_than_type_it_is_not_run(code, safe):
    run = shows(safe=safe)
    assert await run.authorize("Fill in the form", code) == left(safe) and run.questions == []


async def test_a_step_that_does_not_say_which_field_is_told_to_name_it():
    run = shows()
    assert await run.authorize("Fill in the form", 'computer.app("Chat").type_text("Blue-Fox7")') == NAME_THE_FIELD
    assert run.questions == []


async def test_a_pause_while_the_window_is_read_ends_the_step():
    run = shows()

    async def look(code):
        run.authorize._arbiter.signal(pause_button("Paused"))  # noqa: SLF001
        return Reply(True, PAGE)
    run.authorize.reads_with(look)
    assert await run.authorize("Fill in the form", CODE) == INTERRUPTED and run.questions == []


# How a step may type into an app that was not read yet, so that nothing tells what the field is.
BLIND = {
    "found by its name": 'app.element(app.find("Name")[0]).type_text("Blue-Fox7")',
    "found, then kept": 'n = app.find("Name")[0]\napp.element(n).type_text("Blue-Fox7")',
    "found, a key": 'app.element(app.find("Name")[0]).press_key("4")',
    "where the focus is": 'app.type_text("Blue-Fox7")',
    "a paste": 'app.paste("Blue-Fox7")',
}


def unread(page, safe):
    run = steps(safe=safe, apps=APPS)
    run.authorize.given = [SAID]
    run.looks = reads(run, page)
    return run


@pytest.mark.parametrize("safe", [True, False])
@pytest.mark.parametrize("field", [FIELD, "text field Verification code", "secure text field PIN, Protected: true"])
@pytest.mark.parametrize("way", BLIND)
async def test_an_app_not_read_yet_is_read_before_anything_is_typed_there(way, field, safe):
    run = unread(PAGE.replace(FIELD, field), safe)
    assert await run.authorize("Go on", f'app = computer.app("Chat")\n{BLIND[way]}') == NAME_THE_FIELD
    assert run.questions == [] and len(run.looks) == 1


@pytest.mark.parametrize("way", BLIND)
async def test_one_without_such_a_field_is_read_once_and_typed_into_as_before(way):
    run = unread(PAGE.replace(FIELD, "text field Message"), False)
    for _ in range(2):
        assert await run.authorize("Go on", f'app = computer.app("Chat")\n{BLIND[way]}') is None
    assert run.questions == [] and len(run.looks) == 1


@pytest.mark.parametrize("safe", [True, False])
@pytest.mark.parametrize("opens", ["", "app.open()\n"])
async def test_one_that_cannot_be_read_or_is_not_open_yet_is_not_typed_into(opens, safe):
    run = unread(Reply(False, "No such window"), safe)
    said = await run.authorize("Go on", f'app = computer.app("Chat")\n{opens}app.type_text("Blue-Fox7")')
    assert said == NOT_SEEN.format(app="chat") and run.questions == []


@pytest.mark.parametrize("field", ["text field Message", FIELD])
async def test_one_opened_in_the_step_before_is_not_read_again(field):
    run = unread(Reply(False, "No such window"), False)
    assert await run.authorize("Open it", 'computer.app("Chat").open()') is None
    run.authorize.saw(PAGE.replace(FIELD, field))  # what the driver shows after that step
    said = await run.authorize("Go on", f'app = computer.app("Chat")\n{BLIND["where the focus is"]}')
    assert said == (NAME_THE_FIELD if field == FIELD else None) and run.looks == [] and run.questions == []


@pytest.mark.parametrize("safe", [True, False])
async def test_a_pause_during_that_read_leaves_the_step_undone(safe):
    run = unread(PAGE.replace(FIELD, "text field Message"), safe)

    async def look(code):
        run.authorize._arbiter.signal(pause_button("Paused"))  # noqa: SLF001
        return Reply(True, PAGE.replace(FIELD, "text field Message"))
    run.authorize.reads_with(look)
    assert await run.authorize("Go on", f'app = computer.app("Chat")\n{BLIND["a paste"]}') == INTERRUPTED
    assert run.questions == []


@pytest.mark.parametrize("safe", [True, False])
@pytest.mark.parametrize("way", BLIND)
async def test_an_app_the_driver_shows_under_another_name_is_told_too(way, safe):
    run = unread(PAGE, safe)
    for _ in range(2):
        assert await run.authorize("Go on", f'app = computer.app("chat.exe")\n{BLIND[way]}') == NAME_THE_FIELD
    assert run.questions == [] and len(run.looks) == 1
