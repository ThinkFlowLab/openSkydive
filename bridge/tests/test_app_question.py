"""An app's own "save changes?" or "replace the file?" is not answered for the user unless their words say which."""

import pytest

from openskydive_bridge.app_question import DISCARD, LEFT, REPLACE, said
from openskydive_bridge.gate import Gate
from openskydive_bridge.preamble import mode_preamble
from openskydive_bridge.scope import EveryApp

from .test_always_ask import authorizer_for
from .test_normal_mode import bridge, start

NOTEPAD = 'Tree: full\n0 window Notepad\n\t3 text Do you want to save changes to a.txt?\n\t5 button Save\n\t6 button Don\'t Save\n\t7 button Cancel\n'
NOTEPAD_ZH = "Tree: full\n0 窗口 记事本\n\t3 text 你想将更改保存到 无标题 吗?\n\t5 button 保存(S)\n\t6 button 不保存(N)\n\t7 button 取消\n"
OLD_APP = "Tree: full\n0 window Editor\n\t3 text Save changes to a.txt?\n\t5 button Yes\n\t6 button No\n\t7 button Cancel\n"
SAVE_AS = "Tree: full\n0 window Confirm Save As\n\t3 text a.txt already exists. Do you want to replace it?\n\t6 button Yes\n\t7 button No\n"
SAVE_AS_ZH = "Tree: full\n0 窗口 确认另存为\n\t3 text a.txt 已存在。要替换它吗?\n\t6 button 是(Y)\n\t7 button 否(N)\n"
MAC_SHEET = "Tree: full\n0 window Save\n\t3 text “a.txt” already exists. Do you want to replace it?\n\t6 button Replace\n\t7 button Cancel\n"
DRAFT = "Tree: full\n0 window Mail\n\t3 text You have unsaved changes.\n\t6 button Discard\n\t7 button Keep editing\n"
COPY = "Tree: full\n0 窗口 替换或跳过文件\n\t6 button 替换目标中的文件\n\t7 button 跳过该文件\n"
FIND = "Tree: full\n0 window Notepad\n\t6 button Replace\n\t7 button Replace all\n"
CASES = [(NOTEPAD, DISCARD), (NOTEPAD_ZH, DISCARD), (OLD_APP, DISCARD), (DRAFT, DISCARD),
         (SAVE_AS, REPLACE), (SAVE_AS_ZH, REPLACE),
         (MAC_SHEET, REPLACE), (COPY, REPLACE)]
CLICK = 'computer.app("App").element(6).click()'


def asked(tree: str, *words: str, safe=False):
    authorize, _, questions = authorizer_for(confirm=safe)
    for said_words in words:
        authorize.app_question.heard(said_words)
    authorize.saw(tree)
    return authorize, questions


@pytest.mark.parametrize("tree, lost", CASES)
async def test_normal_mode_leaves_the_apps_question_to_the_user(tree, lost):
    authorize, questions = asked(tree, "关闭这个窗口")
    assert await authorize("Go on", CLICK) == LEFT[lost]
    assert questions == []
    assert await authorize("Cancel", CLICK.replace("6", "7")) is None


@pytest.mark.parametrize("tree, lost", CASES)
async def test_safe_mode_asks_the_user_instead(tree, lost):
    authorize, questions = asked(tree, "关闭这个窗口", safe=True)
    assert await authorize("Go on", CLICK) is None
    assert len(questions) == 1


@pytest.mark.parametrize("tree, lost", CASES)
async def test_what_the_user_said_is_done_without_a_question(tree, lost):
    words = {DISCARD: ("关闭记事本，不保存", "Close it without saving"), REPLACE: ("存为 a.txt，有同名就替换", "Overwrite a.txt")}
    for request in words[lost]:
        authorize, questions = asked(tree, request)
        assert await authorize("Go on", CLICK) is None
        assert questions == []


async def test_a_change_to_the_task_answers_too_and_the_newest_word_counts():
    authorize, _ = asked(SAVE_AS, "把它存为 a.txt", "替换掉")
    assert await authorize("Go on", CLICK) is None
    authorize, _ = asked(SAVE_AS, "存为 a.txt，覆盖原来的", "不要覆盖了")
    assert await authorize("Go on", CLICK) == LEFT[REPLACE]


async def test_the_buttons_of_find_and_replace_and_other_questions_are_pressed():
    for tree in (FIND, "Tree: full\n5 button Save\n6 button Replace\n", "Tree: full\n5 button OK\n6 button 放弃\n",
                 "Tree: full\n3 text Restart now?\n6 button Yes\n7 button No\n",
                 "Tree: full\n3 text Is this right?\n6 button 否\n"):
        authorize, questions = asked(tree, "修正错字")
        assert await authorize("Go on", CLICK) is None and questions == []


async def test_a_number_the_question_had_is_read_again():
    authorize, _ = asked(NOTEPAD, "关闭这个窗口")
    authorize.saw("Tree: full\n6 button Next\n")
    assert await authorize("Go on", CLICK) is None


async def test_the_button_is_known_by_its_name_and_only_a_press_counts():
    authorize, _ = asked(NOTEPAD_ZH, "关闭这个窗口")
    assert await authorize("Go on", 'computer.app("App").element("不保存(N)").click()') == LEFT[DISCARD]
    assert await authorize("Read", 'computer.app("App").element(6).read()') is None


async def test_a_task_of_another_agent_whose_words_are_not_known_is_not_held_back():
    authorize, questions = asked(NOTEPAD)
    assert await authorize("Go on", CLICK) is None and questions == []


@pytest.mark.parametrize("mode", ["dry", "guide"])
async def test_a_preview_shows_the_step(mode):
    authorize, _ = asked(NOTEPAD, "关闭这个窗口")
    authorize._gate = Gate(mode, EveryApp(), confirm=False)  # noqa: SLF001
    assert await authorize("Go on", CLICK) != LEFT[DISCARD]


async def test_the_session_hands_over_the_users_words(monkeypatch):
    app = bridge(monkeypatch, [("Close", CLICK)])
    plain = app.agent.run

    async def run(query, conversation_id, emit, authorize):
        authorize.saw(NOTEPAD)
        return await plain(query, conversation_id, emit, authorize)

    app.agent.run = run
    app.pipe.write(start("关闭记事本"))
    await app.until(lambda: app.said("done"))
    assert app.agent.ran == [] and app.agent.note == LEFT[DISCARD] and app.said("confirm") == []
    await app.close()


@pytest.mark.parametrize("words, answers", [
    ("打开记事本", {}),
    ("保存文件", {DISCARD: False}),
    ("don't save it", {DISCARD: True}),
    ("放弃更改并关闭", {DISCARD: True}),
    ("不要放弃更改", {DISCARD: False}),
    ("不要替换原来的文件", {REPLACE: False}),
    ("输入“不保存”", {}),
])
def test_what_the_words_say(words, answers):
    assert said(words) == answers


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_the_model_is_told_to_leave_the_question_open(monkeypatch, platform):
    monkeypatch.setattr("openskydive_bridge.preamble.sys.platform", platform)
    assert "leave its question open" in mode_preamble("act")
    assert all("leave its question open" not in mode_preamble(mode) for mode in ("dry", "guide"))
