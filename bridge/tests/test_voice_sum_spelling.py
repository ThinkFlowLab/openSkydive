"""The voice model quotes a sum in words where the transcript has it in signs ("12乘以7", "12 * 7"): the same request, and it
was refused (live tests, 2026-12-23). The transcripts are from those runs; the quotes are made up, as no log keeps them."""
import pytest

from openskydive_bridge.voice_decide import grounded

from .test_live_voice import App, LiveEvent
from .test_voice_intent_tool import intent

SUMS = "打开计算器, 依次算一下 12 * 7, 再算 25 + 18, 最后算 99 - 42。"
SUMS_IN_WORDS = "打开计算器依次算一下 12 乘以 7 , 再算 25 加 18 , 最后算 99 减 42 。"


async def said(transcript, quote):
    """The app after one sentence with no task running, and the ear's call for it."""
    app = App()
    await app.voice_on()
    await app.speak(transcript)
    await app.backend.says(intent("request", quote), LiveEvent("turn_done"))
    await app.session.close()
    return app


@pytest.mark.parametrize("quote, transcript", [
    ("算12乘以7", "算 12 * 7"), ("算12乘7", "算 12 × 7"), ("算25加18", "算 25 + 18"), ("算25加上18", "算 25+18"),
    ("算84除以2", "算 84 ÷ 2"), ("算99减42", "算 99 - 42"), ("算99减去42", "算 99−42"), ("算一下十二乘以七", "算一下 12*7。"),
    ("12 times 7", "12 * 7"), ("99 minus 42", "99 - 42"), ("算12乘以7等于多少", "算 12 * 7 等于多少？"),
    ("不要关计算器，算12乘以7", "不要关计算器, 算 12 * 7"), ("算1,500加3", "算 1500 + 3"),
    ("“算(3加4)乘以2”", "算 (3 + 4) 乘以 2。"), ("算12乘以7, 25加18", "算 12 * 7 25 + 18"),  # brackets stay in both
    ("算(3加4)", "算（3 + 4）"), ("算12乘以7，然后加3", "算 12 * 7 然后加 3"), ("算一百五十乘以2", "算 150 * 2"),
    ("算1,234,500加3", "算 1234500 + 3"), ("算5加-3", "算 5加 -3"), ("算12乘以7=?", "算 12 * 7 = ？"),
    ("算一百五乘以2", "算 150 * 2"), ("算3万加2", "算 30000 + 2"), ("算一万二加3", "算 12000 + 3"),
    ("算一千零五加3", "算 1005 + 3"), ("算3千二百加2", "算 3200 + 2"),
    (SUMS_IN_WORDS, SUMS)])
def test_a_sum_is_the_same_in_words_and_in_signs(quote, transcript):
    assert grounded(quote, transcript) and grounded(transcript, quote)


@pytest.mark.parametrize("quote, transcript", [
    # another number, or its digits cut elsewhere
    ("算12乘以7", "算 12 * 8"), ("算12乘以7", "算 12 * 70"), ("算12乘以7", "算 112 * 7"), ("算99减42", "算 99 - 43"),
    ("算99减42", "算 9942"), ("算12乘以7", "算 1 2 * 7"), ("算12乘以7", "算 1.2 * 7"), ("算42减99", "算 99 - 42"),
    # another operation, or in another order
    ("算12乘以7", "算 12 + 7"), ("算25加18", "算 25 - 18"), ("算99减42", "算 99 + 42"), ("算84除以2", "算 84 * 2"),
    ("算1加2乘3", "算 1 * 2 + 3"), ("算84除2", "算 84 ÷ 2"),  # 84除2 is 2 ÷ 84
    # a negation, or anything else, that only one of them has
    ("算25加18", "不要算 25 + 18"), ("算25加18", "别算 25 + 18"), ("不要算25加18", "算 25 + 18"),
    ("算12乘以7", "不要算 12 * 7"), ("算99减42", "别算 99 - 42"), ("calculate 12 times 7", "don't calculate 12 * 7"),
    ("算12乘以7", "取消算 12 * 7"), ("算12乘以7", "无需算 12 * 7"), ("算12乘以7", "算 12 * 7 先不用了"),
    ("算25加18加3", "算 25 + 18"), ("打开计算器算12乘以7", "打开计时器算 12 * 7"),
    # a sign that only one of them has
    ("算5加3", "算 -5 + 3"), ("算5减3", "算 -5 - 3"), ("算5减3", "算 5 - -3"), ("算5乘以3", "算 5 * -3"),
    ("算5减3", "算 5 -3"), ("算12乘以7再加3", "算 12 * 7 再加 -3"),
    # a hyphen close to both numbers may be a range, a date or a phone number
    ("改到12减24", "改到 12-24"), ("改到2026减12减24", "改到 2026-12-24"), ("删除第3减5页", "删除第 3-5 页"),
    ("拨打138减1234", "拨打 138-1234"), ("算84除以2", "算 84/2"),
    # one sum agrees, and an operator, a sign, a bracket or a comparison elsewhere does not
    ("算 12乘以7/-3", "算 12 * 7 * -3"), ("算 12乘以7-3", "算 12 * 7 * -3"), ("算 2 / (3加4)", "算 2 * (3 + 4)"),
    ("算 12乘以7^2", "算 12 * 7 / 2"), ("算 12乘以7 2", "算 12 * 7 / 2"), ("算12乘以7再算84/2", "算12*7再算84–2"),
    ("算 5乘以3", "算 –5 * 3"), ("算 5乘以3", "算 —5 * 3"), ("算 5乘以3", "算 -$5 * 3"), ("算 (5加3)", "算 -(5 + 3)"),
    ("算 3 加 4 / 2", "算 (3 + 4) / 2"), ("算12乘以7<80", "算12*7>80"), ("算12乘以7打开 a/b.txt", "算12*7打开 ab.txt"),
    ("算12乘以7再cd ..", "算 12 * 7 再cd ."), ("算12乘以7再打开 deme.txt", "算 12 * 7 再打开 demetxt"), ("算12乘以7, 25", "算 12 * 725"),
    # a pause, or a mark, between two numbers is not one longer number or another operation
    ("算12乘以7，500加3", "算 12 * 7500 + 3"), ("算12乘以7，500", "算 12 * 7500"), ("算1乘以2026,100", "算 1 * 2026100"),
    ("算12乘以7，-3", "算 12 * 7-3"), ("算12乘以7。负3", "算 12 * 7-3"), ("算12乘以7 负3", "算 12 * 7-3"),
    ("算12乘以7: -3", "算 12 * 7-3"), ("算12乘以7，(3加4)", "算 12 * 7(3 + 4)"), ("算12乘以7，.5", "算 12 * 7.5"),
    ("算12乘以7²", "算 12 * 72"), ("算5²加3", "算 52 + 3"), ("算12乘以7½", "算 12 * 71⁄2"),
    # 一百五 is 150, and "twenty - five" is a sum
    ("算一百五乘以2", "算 105 * 2"), ("算一万二加3", "算 10002 + 3"), ("12 times twenty - five", "12 * 25"),
    # 3万 is 30000, and 五六百 (500 or 600), 三四万 and 二百三百 are no one number
    ("算3万加2", "算 310000 + 2"), ("算2百加3", "算 2100 + 3"), ("算12乘以7千米", "算 12 * 71000 米"),
    ("算五六百加3", "算 5600 + 3"), ("算三四十加2", "算 340 + 2"), ("算三四万加2", "算 340000 + 2"), ("算二十三十加2", "算 50 + 2"),
    ("算二百三百加3", "算 500 + 3"), ("算一千二百三百加3", "算 1500 + 3"), ("算十二三加3", "算 33 + 3"),
    ("算三四亿加2", "算 34亿 + 2"), ("算2加三四萬", "算 2 + 34萬"),
    # 一千零十二 is 1012, and "7二万" is two numbers
    ("算一千零十二加3", "算 1002 + 3"), ("算一万〇十五减3", "算 10005 - 3"), ("算12乘以7二万", "算 12 * 720000"),
    ("算25加18三万", "算 25 + 1830000"), ("算2加二3万", "算 2 + 230000"),
    # a negation in a question ("能不能", or "不要…？") is not told apart: as before, neither runs
    ("不要算12加7", "不要算 12 + 7？"), ("别算12乘以7?", "别算 12 * 7"), ("不要算 12 × 7？", "不要算 12 × 7？")])
def test_another_sum_is_still_not_what_was_said(quote, transcript):
    assert not grounded(quote, transcript) and not grounded(transcript, quote)


async def test_a_negated_sum_that_ends_as_a_question_starts_nothing():
    app = await said("不要算 12 × 7？", "不要算 12 × 7？")
    assert not app.of("voice_request")


async def test_a_request_with_sums_starts_when_the_quote_writes_them_in_words():
    app = await said(SUMS, SUMS_IN_WORDS)
    assert [e.fields["text"] for e in app.of("voice_request")] == [SUMS]  # what runs is the transcript


# The ear often quotes only part of a long sentence. The first two are from a live run (2026-12-25).
LONG = "我现在想请你帮我一个小忙，麻烦你先打开这台电脑上自带的计算器，然后再里面帮我算一下 25 + 18 等于多少。算好以后把结留在计算器上面就可了。"
PART = "麻烦你先打开这台电脑上自带的计算器，然后再里面帮我算一下25加18等于多少"


@pytest.mark.parametrize("quote, transcript", [
    (PART, LONG), (PART.replace("25加18", "25 + 18"), LONG.replace("25 + 18", "25 加 18")),
    ("算二十五加十八", "你好，算 25+18。谢谢"), ("算2.5加1.8", "你好，算 2.5 + 1.8。谢谢"), ("算1,500加3", "算 1,500 + 3。谢谢"),
    ("算25加18", "先打开计算器，算 25 + 18，再把 -5 写下来"), ("打开C++，算25加18", "你好。打开 C++ 算 25 + 18。谢谢"),
    ("calculate 25加18", "Hello. Calculate 25 + 18. Thanks")])
def test_part_of_a_request_may_write_its_plus_another_way(quote, transcript):
    assert grounded(quote, transcript)


@pytest.mark.parametrize("quote, transcript", [
    # another number, or a part of one
    ("算25加18", "你好，算 25 + 19。谢谢"), ("算25加18", "你好，算 25 + 180。谢谢"), ("25加18", "你好，算 125 + 18。谢谢"),
    ("算18加25", "你好，算 25 + 18。谢谢"), ("算25加18加3", "你好，算 25 + 18。谢谢"),
    ("算25加18", "你好，算 2.5 + 18。谢谢"), ("算25加18", "你好，算 25 + 1.8。谢谢"), ("算25加1", "你好，算 25 + 1.8。谢谢"),
    ("5加18", "你好，算 2.5 + 18。谢谢"), ("算2.5加18", "你好，算 25 + 18。谢谢"),
    # a sign that only one of them has
    ("算25加18", "你好，算 25 + -18。谢谢"), ("算25加-18", "你好，算 25 + 18。谢谢"), ("算25加18", "你好，算 -25 + 18。谢谢"),
    ("25加18", "你好，算负 25 + 18。谢谢"), ("算25加18", "你好，算 25 + 负 18。谢谢"),
    # another operation
    ("算25加18", "你好，算 25 - 18。谢谢"), ("算25加18", "你好，算 25 * 18。谢谢"), ("算25加18", "你好，算 25 18。谢谢"),
    ("算25加18", "你好，算 25 = 18。谢谢"), ("算25加18", "你好，算 25 & 18。谢谢"),
    # a no in the sentence: none of it is quoted in part
    ("算25加18", "不要算 25 + 18。谢谢"), ("算 25 + 18", "不要算 25 加 18。谢谢"), ("25加18", "先别算 25 + 18。谢谢"),
    ("不要算25加18", "你好，算 25 + 18。谢谢"),
    # a plus that is not between two numbers is a word, a name or the start of a phone number
    ("加18个人", "你好， + 18 个人。谢谢"), ("加18个人", "你好， +18 个人。谢谢"), ("群里加18个人", "你好，群里 + 18 个人。谢谢"),
    ("打开C加加", "你好，打开 C++。谢谢"), ("打开C加加17", "你好，打开 C++17。谢谢"), ("打开 a加b.txt", "你好，打开 a+b.txt。谢谢"),
    ("拨打加86138", "你好，拨打 +86 138。谢谢"), ("拨打 86138", "你好，拨打 +86 138。谢谢"),
    ("算25加加18", "你好，算 25 ++ 18。谢谢"), ("算25加，18", "你好，算 25 + 18。谢谢"),
    # one sum agrees, and a number, a sign or a bracket elsewhere does not
    ("算25加18", "你好，算 25 + 18 + 3。谢谢"), ("算25加18", "你好，算 -(25 + 18)。谢谢"), ("算25加18*2", "你好，算 25 + 18 / 2。谢谢"),
    ("算25加18*2", "你好，算 (25 + 18) * 2。谢谢"), ("算25加18乘以2", "你好，算 25 + 18 * 2。谢谢"),  # only the plus may differ
    ("算三四万加2", "你好，算 340000 + 2。谢谢"), ("算25加18，500", "你好，算 25 + 18500。谢谢"), ("算25加18，500", "你好，算 25 + 18,500。谢谢"),
    # another pause beside a number may be another number
    ("算25加18，五", "你好，算 25 + 18.五。谢谢"), ("算25加18.五", "你好，算 25 + 18，五。谢谢"),
    ("算25加18，000", "你好，算 25 + 18 000。谢谢"), ("算25加18 000", "你好，算 25 + 18，000。谢谢"),
    ("算12 × 7，五", "你好，算 12 × 7.五。好"), ("算3加4，再算25加", "算 3 + 4，再算 25 加\n18。好"),
    ("5加18", "算 2。5 + 18。谢谢"),  # as before, a number does not begin just after another one
    # words left out or changed, which may be a no in any language
    ("算25加18", "无需算 25 + 18。谢谢"), ("算25加18", "我没让你算 25 + 18。谢谢"), ("算25加18", "你好，算 25 + 18 就免了。谢谢"),
    ("calculate 25加18", "Hello. Don't calculate 25 + 18. Thanks"),
    ("calculate 25加18", "Never calculate 25 + 18. Thanks"),
    (PART.replace("麻烦你先打开", "帮我先打开"), LONG), ("我先请你帮我一个小忙，" + PART, LONG)])
def test_part_of_another_request_is_still_not_what_was_said(quote, transcript):
    assert not grounded(quote, transcript)


async def test_a_long_request_starts_when_the_ear_quotes_part_of_it():
    app = await said(LONG, PART)
    assert [e.fields["text"] for e in app.of("voice_request")] == [LONG]  # what runs is all that was said


def test_a_very_long_transcript_is_not_searched_for_every_part():
    clauses = ["算 9 + 9"] * 400
    assert not grounded("算 9加9", "，".join(clauses)) and grounded("算 9加9", "，".join(clauses[:60]))
