"""Different hearings of one instruction must agree on amounts and identifiers."""

import pytest

from openskydive_bridge.voice_numbers import numbers_conflict, request_conflicts


@pytest.mark.parametrize("texts", [
    ("把金额改成两千元", "把金额改成20000元", "把金额改成2000元"),
    ("把账号改成零零一二三四五六", "把账号改成00123465", "把账号改成00123456"),
    ("账号00123456", "账号123456"),
    ("账号00123456", "账号00123456.00"),
    ("付款120.50元", "付款12050元"),
    ("账户1234，金额5678", "金额1234，账户5678"),
    ("账号1234，转账500元", "转账500元"),
    ("Set the amount to $25", "set the amount to $25.10"),
    ("Account 00123456", "account 00123465"),
    ("把金额改成十元", "把金额改成"),
    ("改成两千", "改成20000"),
    ("", "pay $25", "pay $250"),
])
def test_conflicting_values(texts):
    assert numbers_conflict(*texts)


@pytest.mark.parametrize("texts", [
    ("把金额改成两千元", "把金额改成2000元", "改成2,000.00元"),
    ("账号零零一二三四五六", "账号００１２３４５６", "00123456"),
    ("请看一下金额一百二十点五元", "金额120.50元"),
    ("转账一万零五元", "转账10,005.00元"),
    ("", "把金额改成2000元", "更新表单"),
    ("请看一下账号", "检查账号"),
    ("用计算器算9加1", "算一下三加五"),
    ("打开第一个文件", "打开文件2"),
    ("", ""),
])
def test_equivalent_or_not_sensitive(texts):
    assert not numbers_conflict(*texts)


LOCAL = ("OPEN CALCULATOR AND CALCULATE ONE HUNDRED TWENTY NINE THOUSAND THREE HUNDRED TWELVE PLUS ONE THOUSAND TWO HUNDRED "
         "THIRTY ONE NO ONE THOUSAND TWO HUNDRED THIRTY TWO")
SAID = "Open Calculator, and calculate 129312 plus 1231, no, 1232."


@pytest.mark.parametrize(("local", "heard", "model"), [
    (LOCAL, SAID, SAID),
    (LOCAL, SAID, "Open Calculator and calculate 129312 plus 1232."),  # live, 2026-12-22: refused in every run
    ("", "Pay $250, sorry, I mean $300 to Anna", "Pay $300 to Anna"),
    ("", "转账5000，不对，6000元", "转账6000元"),
    ("", "Set it to 100, no, 200, no, 300", "Set it to 300"),
])
def test_a_number_that_the_person_took_back_may_be_missing_from_the_model_s_words(local, heard, model):
    assert not request_conflicts(local, heard, model)


@pytest.mark.parametrize(("local", "heard", "model"), [
    (LOCAL, SAID, "Open Calculator and calculate 129312 plus 1231."),  # the number that was taken back
    (LOCAL, SAID, "Open Calculator and calculate 1232."),  # one that was not
    (LOCAL, SAID, "Open Calculator and calculate 129312 plus 1233."),
    (LOCAL, SAID.replace("1232", "1222"), "Open Calculator and calculate 129312 plus 1222."),  # the two hearings differ
    ("", "Pay $250 and $300", "Pay $300"),
    ("", "Pay $250, not $300", "Pay $300"),  # here the second number is the one taken back
])
def test_any_other_difference_is_still_a_conflict(local, heard, model):
    assert request_conflicts(local, heard, model)
