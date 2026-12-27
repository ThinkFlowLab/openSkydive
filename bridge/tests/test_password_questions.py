"""Both modes ask before a password to sign in with is typed, and say where it goes. A code, a payment password, one for the computer itself and any field it cannot tell are the user's to type in both modes."""

import re
from dataclasses import replace
from pathlib import Path

import pytest

from openskydive_bridge.arbiter import pause_button
from openskydive_bridge.authorizer import APPS_NOT_READ, INTERRUPTED, NAME_THE_FIELD, NOT_RUN, NOT_SEEN, THEIRS_UNLESS_ASKED
from openskydive_bridge.password_fields import sign_in_field, without_passwords

from .test_normal_mode import CHAT, steps
from .test_question_codes import codes
from .test_terminal_input_asks import Reply, names

PAGE = 'Window 0, App: "Chat"\nTree: full\n\t3 text field Name\n\t4 secure text field Password, Protected: true\n\t5 button Sign in\n'
SAID = "Log in to Chat as bob, the password is Blue-Fox7"
CODE = 'computer.app("Chat").element(4).type_text("Blue-Fox7")'
FIELD = "secure text field Password, Protected: true"
FIXTURES = Path(__file__).parent / "fixtures"
EDGE = [(FIXTURES / "edge-sign-in" / f"{number}.txt").read_text(encoding="utf-8") for number in (1, 2, 3)]  # Edge on Windows, of a local page
APPS = replace(CHAT, others=names(["Chat", "Notes", "微信", "Windows Security", "Microsoft Edge"]))


def reads(run, page=PAGE):
    looks = []

    async def look(code):
        looks.append(code)
        return page if isinstance(page, Reply) else Reply(True, page)
    run.authorize.reads_with(look)
    return looks


def shows(page=PAGE, fresh=None, safe=True):
    run = steps(safe=safe, apps=APPS)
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
    assert await run.authorize("Fill in the form", CODE) == THEIRS_UNLESS_ASKED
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
    assert await run.authorize("Fill in the form", code) == THEIRS_UNLESS_ASKED and run.questions == []


@pytest.mark.parametrize("safe", [True, False])
@pytest.mark.parametrize("fresh", [Reply(False, "No such window"), Reply(True, "")])
async def test_a_window_that_cannot_be_read_leaves_it_to_the_user(fresh, safe):
    run = shows(fresh=fresh, safe=safe)
    assert await run.authorize("Fill in the form", CODE) == THEIRS_UNLESS_ASKED and run.questions == []


@pytest.mark.parametrize("safe", [True, False])
@pytest.mark.parametrize("kind", ["commands", "launchers"])
async def test_an_app_that_runs_what_is_typed_leaves_it_to_the_user(kind, safe):
    run = steps(safe=safe, apps=replace(APPS, **{kind: names(["Chat"])}, others=names(["Notes"])))
    reads(run)
    run.authorize.saw(PAGE)
    assert await run.authorize("Fill in the form", CODE) == THEIRS_UNLESS_ASKED and run.questions == []


@pytest.mark.parametrize("safe", [True, False])
async def test_where_it_cannot_be_told_what_the_app_does_nothing_is_typed(safe, monkeypatch):
    run = shows(safe=safe)

    async def late(reading):
        raise TimeoutError
    monkeypatch.setattr(run.authorize, "_step_apps", late)
    assert await run.authorize("Fill in the form", CODE) == APPS_NOT_READ and run.questions == []


@pytest.mark.parametrize("safe", [True, False])
@pytest.mark.parametrize("title", ["Fill in the form", "Type password Blue-Fox7", "Type Blue-Fox7 into Mail", ""])
async def test_the_question_names_the_app_and_the_field_and_never_the_password(title, safe):
    run = shows(safe=safe)
    assert await run.authorize(title, CODE) is None
    [asked] = run.questions
    assert "Chat" in asked and "Password" in asked and "Blue-Fox7" not in asked


async def test_the_question_can_be_told_in_the_language_of_the_interface():
    run = shows(PAGE.replace("Chat", "微信").replace("Password", "密码"))
    assert await run.authorize("登录", CODE.replace("Chat", "微信")) is None
    [asked] = run.questions
    assert "微信" in asked and "密码" in asked
    assert codes(asked.say) == ["ask.question", "ask.typesPassword"]


@pytest.mark.parametrize("safe", [True, False])
async def test_no_is_no(safe):
    run = shows(safe=safe)
    confirmations = run.authorize._confirmations  # noqa: SLF001
    answer = confirmations.answer
    confirmations.answer = lambda which, allow: answer(which, False)
    assert await run.authorize("Fill in the form", CODE) == NOT_RUN["act"] and len(run.questions) == 1


@pytest.mark.parametrize("safe", [True, False])
async def test_a_window_that_changed_while_the_question_was_open_leaves_it_to_the_user(safe):
    run, pages = shows(safe=safe), [PAGE, PAGE.replace(FIELD, "text field Verification code")]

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
    assert await run.authorize("Fill in the form", code) == THEIRS_UNLESS_ASKED and run.questions == []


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


# --- which field is one to sign in with ------------------------------------------------------------------------------

AT = "Control value: http://chat.example/login"
BAR = "Value: chat.example/login"


def web_field(tree):
    return int(re.search(r"(\d+) 编辑 [^\n]*Protected: true", tree)[1])


def in_page(tree, *lines):
    """The tree with these lines in its page, right before the button to sign in."""
    button = re.search(r"\n(\t+)\d+ 按钮 \(read-only\) 登录\n", tree)
    return tree[:button.start()] + "".join(f"\n{button[1]}{9000 + at} {each}" for at, each in enumerate(lines)) + tree[button.start():]


@pytest.mark.parametrize("tree", [PAGE, *EDGE])
@pytest.mark.parametrize("safe", [True, False])
async def test_a_password_is_typed_in_both_modes_after_one_yes(tree, safe):
    run = shows(tree, safe=safe)
    app, field = ("Chat", 4) if tree is PAGE else (re.search(r'App: "([^"]+)"', tree)[1], web_field(tree))
    said = await run.authorize("Fill in the form", f'computer.app("{app}").element({field}).type_text("Blue-Fox7")')
    assert (said, len(run.questions), len(run.looks)) == (None, 1, 2)  # read before the question and after the answer


@pytest.mark.parametrize("more", [
    "\t6 secure text field New password, Protected: true\n",
    "\t6 text field New password\n",
    "\t6 文本栏 确认密码\n",
    "\t6 text field Again, Protected: true\n",
])
def test_one_of_two_password_fields_may_be_to_set_or_confirm_one(more):
    assert sign_in_field(PAGE, 4) and sign_in_field(PAGE + more, 4) is None


@pytest.mark.parametrize("tree", EDGE)
def test_the_browsers_own_buttons_are_not_the_pages(tree):
    assert "立即购买，稍后支付" in tree  # in the toolbar
    assert sign_in_field(tree, web_field(tree)).name == "密码"


@pytest.mark.parametrize("change", [
    lambda tree: tree.replace(BAR, "Value: evil.test/login"),  # the bar and the page do not agree
    lambda tree: tree.replace(BAR, "Value: chat"),  # the bar is being typed in
    lambda tree: tree.replace(BAR, 'Value: ""'),
    lambda tree: tree.replace(AT, 'Control value: ""'),
    lambda tree: tree.replace("Tree: full", "Tree: partial"),
    lambda tree: tree.replace("文档 (value read-only", "区域 (value read-only"),  # what the page is cannot be told
    lambda tree: re.sub(r"(?m)^(\t*)(\d+ 编辑 [^\n]*Protected: true)", r"\t\2", tree),  # the field is outside the page
    lambda tree: tree + tree[tree.index("Tree: full"):],  # each element is there twice
])
def test_where_the_page_cannot_be_told_the_whole_window_counts(change):
    for tree in EDGE:
        changed = change(tree)
        assert changed != tree and sign_in_field(changed, web_field(changed)) is None


@pytest.mark.parametrize("words", ["按钮 (read-only) 立即支付", "按钮 (read-only) Pay now", "按钮 (read-only) 立即购买，稍后支付"])
def test_a_page_that_takes_payments_is_left_to_the_user(words):
    for tree in EDGE:
        tree = in_page(tree, words)
        assert sign_in_field(tree, web_field(tree)) is None


@pytest.mark.parametrize("name", ["验证码", "支付密码", "PIN"])
def test_a_code_or_a_payment_password_on_a_page_is_the_users(name):
    for tree in EDGE:
        tree = re.sub(r"(\d+ 编辑 \(text-input\)) 密码, Description: \"密码 \"", rf"\1 {name}", tree)
        assert name in tree and sign_in_field(tree, web_field(tree)) is None


def test_a_number_that_is_in_the_page_and_outside_is_not_told():
    for tree in EDGE:
        tree = in_page(tree, "按钮 (read-only) Help")
        assert sign_in_field(tree, web_field(tree))
        assert sign_in_field(re.sub(r"\d+( 按钮 \(collapsed\) 立即购买)", r"9000\1", tree), web_field(tree)) is None


def test_a_payment_button_beside_a_page_of_another_app_still_counts():
    tree = PAGE.replace("Tree: full\n", "Tree: full\n0 window Chat\n") + "\t6 button Pay now\n"
    assert sign_in_field(tree, 4) is None


def test_chrome_on_a_mac_is_told_in_the_same_way():
    tree = (FIXTURES / "driver-8f79c0b" / "chrome_form.txt").read_text(encoding="utf-8").replace("127.0.0.1:65349", "chat.example")
    tree = tree.replace("Delete everything", "Help").replace("Submit", "Sign in").replace("submitted: no", "")  # words of the page
    assert sign_in_field(tree, 17)
    assert sign_in_field(tree.replace("35 close button", "35 button Pay now"), 17)
    assert sign_in_field(tree.replace("button (collapsed) Help", "button (collapsed) Pay now"), 17) is None


def test_the_words_for_a_model_beside_the_work_are_without_it():
    assert without_passwords(SAID) == "Log in to Chat as bob, the password is [hidden]"
    assert without_passwords("Ask for a password, then delete it") == "Ask for a password, then delete it"
    assert without_passwords("The password is Blue-Fox7, yes, Blue-Fox7") == "The password is [hidden], yes, [hidden]"
    assert without_passwords("Log in, the password is Pay-Fox7") == "Log in, the password is [hidden]"
    assert without_passwords("Use Blue-Fox7 again", [SAID]) == "Use [hidden] again"
    assert "delete" in without_passwords("Open the password manager and delete every entry")
