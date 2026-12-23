"""Live tests, 2026-12-23: a spoken request was heard and the ear called the intent tool, and still no task began. The
ear's quote and the transcript are two hearings of one sentence, and ``grounded`` refuses the request when they differ.

A real difference (the ear quotes "deme.txt" where the transcript has "dmtxt") is rightly not run. But the run log then
said ``text_len`` 0, as if the ear had quoted nothing.

The transcripts are from those runs. The quotes are not: the run log does not keep them, so they are made up here."""
import pytest

from openskydive_bridge.voice_decide import NOT_GROUNDED, grounded, quote_edits, quote_gap

from .test_live_voice import App, LiveEvent
from .test_voice_intent_tool import intent

FILE_HEARD, FILE_QUOTED = "打开磁盘 , 创建 dmtxt , 并写入 hello world 。", "打开D盘，创建deme.txt，并写入hello world。"


async def said(transcript, quote):
    """The app after one sentence with no task running, and the ear's call for it."""
    app = App()
    await app.voice_on()
    await app.speak(transcript)
    await app.backend.says(intent("request", quote), LiveEvent("turn_done"))
    await app.session.close()
    return app


async def test_the_run_log_tells_a_quote_that_differs_from_no_quote():
    logged = []
    for quote in (FILE_QUOTED, ""):
        app = await said(FILE_HEARD, quote)
        (mark,) = [fields for name, fields in app.marks if name == "live_intent"]
        assert mark["why"] == NOT_GROUNDED and FILE_QUOTED not in str(app.marks)
        logged.append((mark["text_len"], mark["quote_edits"], mark["quote_gap"]))
    assert logged == [(len(FILE_QUOTED), 3, "words"), (0, 0, "empty")]  # D for 磁, and two letters more in the file name


@pytest.mark.parametrize("quote, transcript, edits", [
    ("打开记事本", "请 打开计时本。", 2), ("打开 记事本!", "请打开记事本。", 0),  # part of the transcript is enough
    ("不要删除报告", "删除报告", 2), ("one to thirty", "count 1 to 30", 0), ("记事本", "", 3),
    ("99 42", "算 99-42", 0)])  # refused, but only for its sign: no other character differs
def test_the_edits_are_counted_as_the_check_compares(quote, transcript, edits):
    assert quote_edits(quote, transcript) == edits


@pytest.mark.parametrize("quote, transcript, gap", [
    ("。", "打开记事本", "empty"), ("算 12 * 8", "算 12 * 7", "number"), ("删除报告", "不要打开报告", "words"),
    ("99 42", "算 25+18, 99-42", "sign"), ("算 12+7", "不要算 12+7", "negation"), ("？12", "2000？12", "number")])
def test_the_log_tells_what_kind_of_difference_it_was(quote, transcript, gap):
    assert not grounded(quote, transcript) and quote_gap(quote, transcript) == gap


def test_a_very_long_quote_is_counted_in_part():
    assert quote_edits("甲" * 100_000, "乙") == 500
