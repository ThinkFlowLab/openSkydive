import asyncio

import pytest

from openskydive_bridge.confirmation import Confirmations, allow_label, question_for, take_over_question


def test_the_question_is_the_title_asked():
    assert question_for("Send the reply") == "Send the reply?"


def test_the_question_does_not_double_its_punctuation():
    assert question_for("Send the reply. ") == "Send the reply?"


def test_the_allow_button_is_the_first_word_of_the_title():
    assert allow_label("send the reply") == "Send"


def test_a_title_with_no_words_still_gets_a_button():
    assert (question_for(""), allow_label("")) == ("Continue?", "Allow")


async def test_asking_waits_for_the_answer_with_the_same_id():
    confirmations = Confirmations()
    request_id, answer = confirmations.open()
    confirmations.answer("someone-else", True)
    assert not answer.done()
    confirmations.answer(request_id, False)
    assert await answer is False


async def test_each_request_has_its_own_id():
    confirmations = Confirmations()
    assert confirmations.open()[0] != confirmations.open()[0]


async def test_an_answer_given_twice_counts_once():
    confirmations = Confirmations()
    request_id, answer = confirmations.open()
    confirmations.answer(request_id, True)
    confirmations.answer(request_id, False)
    assert await answer is True


async def test_a_request_that_was_given_up_on_ignores_a_late_answer():
    confirmations = Confirmations()
    request_id, answer = confirmations.open()
    answer.cancel()
    await asyncio.sleep(0)
    confirmations.answer(request_id, True)
    assert answer.cancelled()


def test_a_title_in_the_ing_form_is_asked_as_an_instruction():
    assert question_for("Sending email to Mara") == "Send email to Mara?"
    assert allow_label("Sending email to Mara") == "Send"


@pytest.mark.parametrize(
    ("gerund", "verb"),
    [("Sending", "Send"), ("Deleting", "Delete"), ("Paying", "Pay"), ("Submitting", "Submit"),
     ("Purchasing", "Purchase"), ("Buying", "Buy"), ("Entering", "Enter"), ("Typing", "Type"),
     ("Emptying", "Empty"), ("Removing", "Remove"), ("Posting", "Post"), ("Publishing", "Publish"),
     ("Transferring", "Transfer"), ("Confirming", "Confirm")],
)
def test_every_risky_ing_word_has_its_plain_verb(gerund, verb):
    assert question_for(f"{gerund} it") == f"{verb} it?" and allow_label(f"{gerund.lower()} it") == verb


def test_only_the_first_word_is_reworded():
    assert question_for("Confirm sending the reply") == "Confirm sending the reply?"


def test_an_ing_word_that_is_not_in_the_table_is_left_alone():
    assert (question_for("Bring the invoice forward"), allow_label("Clicking Send")) == (
        "Bring the invoice forward?", "Clicking",
    )


@pytest.mark.parametrize(
    ("title", "label"),
    [("发送邮件给财务部并附上第三季度报告", "发送"), ("请删除草稿箱里的旧邮件。", "删除"), ("提交表单", "提交"), ("刪除舊郵件", "刪除"),
     ("发送 Q3 报告给 Anna", "发送"), ("输入“30”到金额栏", "输入"), ("打开微信", "打开"), ("支付", "支付"), ("提出问题", "提出"),
     ("把第三季度的销售报告和所有附件一起发送给财务部的全体同事", "发送"), ("将草稿箱里的旧邮件删除", "删除"),
     ("メールを経理部に送信する", "送信"), ("下書きを削除してください。", "削除"), ("保存ボタンをクリックします", "クリック"), ("設定を開く", "開く"),
     ("재무팀에 이메일 보내기", "보내기"), ("임시 저장함의 메일을 삭제합니다", "삭제"), ("저장 버튼 클릭", "클릭")],
)
def test_a_title_without_spaces_between_words_is_allowed_by_its_verb(title, label):
    assert allow_label(title) == label


@pytest.mark.parametrize(
    "title",
    ["点击“发送”按钮", "打开邮件并发送", "删除草稿并发送邮件", "取消发送", "打开付款页面",  # a second action, or what a control is called
     "发送按钮变灰", "发送失败的邮件", "付款页面加载", "已发送文件夹", "将草稿箱里已发送的邮件删除", "把草稿未发送", "把已发送的邮件移到归档", "给王五发送邮件", "在 Excel 中输入 30",
     "发送给王五后把原件删除", "发送后关闭窗口", "付款方式选择", "财务部的第三季度报告",
     "送信ボタンを押す", "送信を取り消す", "下書きを削除してメールを送信する", "購入手続きの画面", "전송 취소", "초안을 삭제하고 메일 보내기", "재무팀에 보고"],
)
def test_a_title_whose_one_verb_is_not_plain_is_allowed_by_a_plain_word(title):
    assert allow_label(title) == "Allow"


@pytest.mark.parametrize("title", ["把第三季度的销售报告和所有附件一起发送给财务部的全体同事并且抄送给上海和北京两个分公司的负责人", "メールを経理部に送信する"])
def test_the_question_beside_the_button_keeps_the_whole_title(title):
    assert question_for(title) == f"{title}?" and title in question_for(title) and len(allow_label(title)) <= 5


def test_a_title_that_starts_in_english_keeps_its_first_word():
    assert (allow_label("Open 微信"), allow_label("Sending 报告 to Anna")) == ("Open", "Send")


@pytest.mark.parametrize(
    ("title", "question"),
    [("Click Save", "Take over your mouse and keyboard to click Save?"),
     ("Sending the reply.", "Take over your mouse and keyboard to send the reply?"),
     ("", "Take over your mouse and keyboard?")],
)
def test_a_step_that_takes_over_asks_for_the_mouse_and_keyboard(title, question):
    assert take_over_question(title) == question


def test_a_step_that_types_into_the_app_in_front_names_it():
    assert take_over_question("Type the name", "Contacts") == (
        "Take over your mouse and keyboard to type the name? The keys go to Contacts, the app in front now."
    )
