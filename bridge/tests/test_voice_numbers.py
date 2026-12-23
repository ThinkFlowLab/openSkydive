"""Different hearings of one instruction must agree on amounts and identifiers."""

import pytest

from openskydive_bridge.voice_numbers import (find_conflict, find_quote_conflict, heard_once, numbers_conflict,
                                               quote_differs, read_back)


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


@pytest.mark.parametrize(("quote", "transcript"), [
    ("add 129312 plus 1231", "Add 129312 plus 1231, no, 1232."), ("1231, no, 1232", "Add 129312 plus 1231, no, 1232."),
    ("open the calculator", "Open the calculator and add 5 and 6."), ("from one to thirty", "Count from 1 to 30."),
    ("五千元", "转账5000元"), ("open mail", "Open Mail, please.")])
def test_a_quote_may_leave_numbers_out_or_write_them_another_way(quote, transcript):
    assert not quote_differs(quote, transcript)


@pytest.mark.parametrize(("quote", "transcript"), [
    ("12.50", "Set it to 1250."), ("1250", "Set it to 12.50."), ("-500", "Set it to 500."), ("no, 1800", "No, 1900."),
    ("129312 plus 1232", "Add 129312 plus 1231, no, 1232."), ("add 5", "Add it.")])
def test_a_quote_may_have_no_number_that_the_transcript_does_not_have_there(quote, transcript):
    assert quote_differs(quote, transcript)


HEARD_HERE = "打开计算器依次算一下十二乘以七再算二十五加十八最后算九十九减四十二"  # the recognizer on this computer
HEARD_THERE = "打开计算器，依次算一下12乘以7，再算25加18，最后算99-42。"


@pytest.mark.parametrize("texts", [
    (HEARD_HERE, HEARD_THERE),
    ("九十九减四十二", "99-42"),
    ("99 MINUS 142", "99-142"),
    ("从一百到二百", "100-200"),  # a range
    ("二零二六年十二月二十三日", "2026-12-23"),  # a date
    ("138 0013 8000", "138-0013-8000"),  # a phone number in the same groups
    ("零下四十二度", "-42°C"),
    ("一百块减五十块", "100-50块"), ("一百度到两百度", "100-200度"),
    ("负五度", "負5度"), ("零下五度", "−5度"),
    ("99 -42", "99-42"),  # as before: the hyphen may still be a sign
])
def test_a_hyphen_between_two_numbers_is_no_sign(texts):
    assert not numbers_conflict(*texts)
    assert not numbers_conflict(*reversed(texts))


@pytest.mark.parametrize("texts", [
    ("零下五度", "5度"), ("零下五度", "5"), ("负五", "5"), ("零下四十二度", "42度"),
    ("改成-500", "改成500"), ("100加-200", "100加200"), ("100 -200", "100 200"),
    ("九十九加四十二", "99-42"), ("99 PLUS 142", "99-142"), ("九十九乘以四十二", "99-42"),  # another operation
    ("一百块加五十块", "100-50块"), ("一百再加五十", "100-50"), ("一百加个五十", "100-50"), ("一百乘上五十", "100-50"),
    ("一百元乘以三", "100-3"), ("500 DOLLARS PLUS 200", "500-200"), ("500 MULTIPLIED BY 200", "500-200"),
    ("500/200", "500-200"), ("500 add 200", "500-200"), ("B二改成五百", "B2-500"),  # no list of operations
    ("九十九减二十四", "99-42"), ("一百二百三百", "100-200"),
    ("13800138000", "138-0013-8001"),
    (HEARD_HERE, HEARD_THERE.replace("12乘以7", "127")),
    (HEARD_HERE, HEARD_THERE.replace("42", "24")),
    (HEARD_HERE, HEARD_THERE.replace("再算25加18，", "再算25，")),
])
def test_a_real_difference_still_conflicts(texts):
    assert numbers_conflict(*texts)
    assert numbers_conflict(*reversed(texts))


@pytest.mark.parametrize(("quote", "transcript"), [
    ("99减42", HEARD_THERE), ("99-42", HEARD_THERE.replace("-", "减")), ("99 - 42", HEARD_THERE),
    ("算一下，12乘以7", "算一下12乘以7"), ("算一下12乘以7", "算一下，12乘以7"), ("帮我算一下：99-42", "帮我算一下99减42"),
    ("设为零下五", "设为零下五度"), ("归零下一步", "归0，下一步")])
def test_a_quote_may_write_a_minus_or_a_comma_another_way(quote, transcript):
    assert not quote_differs(quote, transcript)


@pytest.mark.parametrize(("quote", "transcript"), [
    ("99+42", "99-42"), ("99-42", "99加42"), ("99-24", "99-42"), ("5度", "零下五度"), ("5", "改成-5"),
    ("算一下，127", "算一下12乘以7"), ("点两下", "点一下"), ("一加二", "二加二")])
def test_a_quote_with_another_sign_or_number_still_differs(quote, transcript):
    assert quote_differs(quote, transcript)


@pytest.mark.parametrize(("texts", "why", "at", "counts"), [
    ((HEARD_HERE, HEARD_THERE.replace("12乘以7", "127")), "count", 5, (6, 5)),
    ((HEARD_HERE, HEARD_THERE.replace("42", "24")), "digits", 5, (6, 6)),
    (("改成500", "改成-500"), "sign", 0, (1, 1)),
    (("99加42", "99-42"), "operation", 1, (2, 2)),
    (("账户1234", "金额1234"), "kind", 0, (1, 1)),
])
def test_a_conflict_says_which_number_differs_and_how(texts, why, at, counts):
    assert find_conflict(*texts) == (why, at, counts)


def test_a_quote_s_conflict_says_where_it_agrees_the_longest():
    assert find_quote_conflict("25加18，99-24", HEARD_THERE) == ("digits", 3, (4, 6))
    assert find_quote_conflict("1，2", "1") == ("count", 1, (2, 1))


def test_the_numbers_told_to_the_person_keep_their_minus():
    assert read_back("99-142") == "I heard 99, -142. Is that right?"
    assert heard_once("把B2-500改了") == "听到的是2、-500"
    assert read_back("零下十五度") == "我听到的是负十五，对吗？"
