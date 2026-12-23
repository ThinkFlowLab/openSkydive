"""One table of ways to write a number, by the value they name. Two texts that name different values never get the same form
(``one_form``), in every pair of the table."""
import pytest

from openskydive_bridge.voice_numbers import han_digits, one_form

VALUES = {
    "0.05": ["0.05"], "0.5": [".5", "0.5", "half"], "0.50": [".50", "0.50"],
    "1.5": ["1.5", "ONE POINT FIVE", "一点五", "1½", "one and a half"], "2.5": ["2.5", "2½"], "5": ["5", "FIVE", "五"],
    "-5": ["-5", "MINUS FIVE", "负五", "NEGATIVE FIVE"], "+5": ["+5"], "5%": ["5%", "FIVE PERCENT", "百分之五"],
    "5‰": ["5‰"], "5k": ["5k", "5 K", "FIVE K", "5 thousand", "5 thousands"], "15": ["15", "FIFTEEN", "十五"],
    "20": ["20", "TWENTY", "二十", "2十"], "21": ["21", "TWENTY ONE", "二十一"], "21st": ["21st", "TWENTY FIRST"],
    "50": ["50", "FIFTY", "五十", "5十"], "51/2": ["51/2"], "5/12": ["5/12"], "52": ["52", "FIFTY TWO"], "5^2": ["5²"],
    "50.00": ["50.00"], "5.0": ["5.0"], "1:50": ["1:50"], "1 50": ["ONE FIFTY", "1 50"],
    "50 50": ["五十五十", "50 50", "FIFTY FIFTY"], "100": ["100", "ONE HUNDRED", "一百", "A HUNDRED"],
    "100 100": ["一百一百", "ONE HUNDRED ONE HUNDRED"], "105": ["105", "ONE HUNDRED FIVE", "一百零五"], "100 5": ["100 5"],
    "150": ["150", "ONE HUNDRED FIFTY", "一百五", "一百五十", "1百5"], "1,50": ["1,50"],
    "200": ["200", "TWO HUNDRED", "两百", "2百"], "2100": ["2100", "2,100", "两千一百", "2千1百"],
    "3000": ["3000", "3,000", "THREE THOUSAND", "三千", "3千"], "3-5": ["3-5", "三-五"],
    "3 to 5": ["3 to 5", "THREE TO FIVE"], "3到5": ["三到五", "3到5"], "3~5": ["3~5"],
    "5000": ["5000", "5,000", "FIVE THOUSAND", "五千", "5千"], "5 1000": ["FIVE ONE THOUSAND"],
    "5200": ["5200", "5,200", "FIVE THOUSAND TWO HUNDRED", "五千二"], "5000 200": ["5000 200"], "5100": ["5100", "五千一百"],
    "5t2h": ["5 thousand 2 hundred"], "2000 3000": ["TWO THOUSAND THREE THOUSAND", "两千三千"],
    "10002": ["10002", "一万零二"], "12000": ["12000", "12,000", "TWELVE THOUSAND", "一万二", "1.2万", "1万2", "一万二千"],
    "15000": ["15000", "1.5万", "一万五"], "31000": ["31000", "三万一千"], "35000": ["35000", "三万五", "3万5", "3.5万"],
    "50000": ["50000", "50,000", "FIFTY THOUSAND", "五万", "5万"], "510000": ["510000", "51万", "五十一万"],
    "30500": ["30500", "三万零五百", "3万500"], "2300": ["2300", "两千三百", "2千300"], "30050": ["30050", "3万50"],
    "53200": ["5万3千200"], "53000": ["53000", "5万3千", "5万3000", "五万三"], "500000000": ["5亿"],
    "5000000000": ["50亿", "五十亿"], "500000": ["500000", "FIVE HUNDRED THOUSAND", "五十万", "50万"],
    "2500000": ["2500000", "2.5百万", "二百五十万"], "4242": ["4242", "FOUR TWO FOUR TWO"],
    "42 42": ["42 42", "FORTY TWO FORTY TWO"], "4 2": ["FOUR TWO", "4 2"], "30000000": ["3,000万", "三千万"],
    "1.500": ["1.500"], "1,2,3": ["1,2,3"], "123": ["123", "ONE TWO THREE"], "5.12": ["5.12"], "5 1": ["5一"],
    "12百": ["一二百"],
}
SPELLINGS = [(value, spelling) for value, spellings in VALUES.items() for spelling in spellings]


@pytest.mark.parametrize("sentence", ["Pay {} dollars to Anna.", "转账{}元给李四", "pay {}", "{}"])
@pytest.mark.parametrize("value, spelling", SPELLINGS)
def test_no_other_value_has_the_same_form(value, spelling, sentence):
    form = one_form(sentence.format(spelling))
    assert [other for name, other in SPELLINGS if name != value and one_form(sentence.format(other)) == form] == []


@pytest.mark.parametrize("words, digits", [
    ("5万", "50000"), ("3千", "3000"), ("1.5万", "15000"), ("1.2百", "120"), ("3万5", "35000"), ("5万3000", "53000"), ("一万二", "12000"),
    ("一百十", "110"), ("3万500", "30500"), ("2千300", "2300"), ("1千500", "1500"),
    ("2百50", "250"), ("5万3千200", "53200"), ("3万50", "30050"), ("二十五万300", "250300"), ("一百二百", "一百二百"), ("五十五十", "五十五十"), ("5一", "5 1"), ("3.5", "3.5"), ("3,000万", "3,000万"), ("1,2万", "1,2万"), ("3.14二", "3.14二"), ("12.5万", "125000"),
    ("五三零零", "5300"), ("一千零五十", "1050")])
def test_a_chinese_number_in_digits(words, digits):
    assert han_digits(words) == digits


@pytest.mark.parametrize("one, other", [
    ("PAY FIFTY DOLLARS PLEASE", "Pay $50, please."), ("PAY FIVE THOUSAND DOLLARS", "Pay $5,000."), ("转账五万", "转账5万。"),
    ("转账一万五", "转账1.5万"), ("PAY FIVE K", "pay 5k")])
def test_the_same_amount_and_words_get_the_same_form(one, other):
    assert one_form(one) == one_form(other)
