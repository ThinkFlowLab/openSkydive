"""A clear yes to a question on screen counts once, or the bar says at once why not and the next one counts."""


import pytest

from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import (ANSWER_ECHO_ZH, ANSWER_ONLY_EN, ANSWER_ONLY_ZH, ANSWER_OVER_VOICE_ZH, TOO_QUIET_ZH,
                                           UNFINISHED_ZH, _Turn)
from openskydive_bridge.voice_decide import restates

from .spoken_consent import JUST_AFTER, LATER, READ, STEP, TIMES, WHILE_READ, Asked

RESTATED = "把新建文件夹重命名为123"


@pytest.mark.parametrize("at", TIMES.values(), ids=TIMES)
@pytest.mark.parametrize("words", ["同意。", "允许。", "确认。", "确认执行。", "我确认。", "好。", f"允许{RESTATED}。"])
async def test_a_yes_counts_or_the_bar_says_why_and_a_second_one_counts(words, at):
    async with Asked() as asked:
        await asked.says(words, at=at)
        if not asked.allowed:
            assert len(asked.alerts) == 1 and asked.app.session._open_question() is not None
            assert not asked.app.session._arbiter.paused
            await asked.says("同意。")  # at once: the rest of the read-out is not said over it
        assert asked.allowed == [True]


@pytest.mark.parametrize("words", ["同意。", "允许。", "确认。", "确认执行。", "我确认。", "好。"])
async def test_a_yes_said_seconds_after_the_read_out_counts_the_first_time(words):
    async with Asked() as asked:
        await asked.says(words, at=LATER)
        assert asked.allowed == [True] and asked.alerts == []


@pytest.mark.parametrize("words, at, told", [
    ("确认。", WHILE_READ, ANSWER_ECHO_ZH), ("确认。", JUST_AFTER, ANSWER_ECHO_ZH), ("同意。", WHILE_READ, ANSWER_OVER_VOICE_ZH)])
async def test_a_yes_over_the_read_out_is_told_why_it_did_not_count(words, at, told):
    async with Asked() as asked:
        await asked.says(words, at=at)
        assert asked.allowed == [] and asked.alerts == [told]


async def test_a_yes_too_faint_to_count_is_told_so():
    async with Asked() as asked:
        asked.now = asked.began + LATER
        await asked._read_to_the_end()
        asked.spotter.final = "同意"
        await asked.app.live.speech_start()
        await asked.app.live.audio(b"\x00\x01" * 320, speech_s=0.4)
        await asked.app.live.speech_end()
        await asked.app.backend.says(LiveEvent("heard", text="同意。"), LiveEvent("call", call_id="c1", name="intent", args={
            "kind": "answer", "answer": "allow", "evidence": "同意。"}), LiveEvent("turn_done"))
        assert asked.allowed == [] and asked.alerts == [TOO_QUIET_ZH]


@pytest.mark.parametrize("words, local", [
    (f"确认{RESTATED}。", f"确认{RESTATED}"), (f"确认{RESTATED}。", "确认把新建文件夹重命名为一百二十"), (RESTATED, RESTATED),
    (f"{RESTATED}，我同意。", f"{RESTATED}我同意"), (f"我确认要{RESTATED}。", "")])
@pytest.mark.parametrize("kind", ["change", "request", "unclear"])
async def test_the_question_said_back_changes_nothing_and_the_next_yes_counts(words, local, kind):
    async with Asked() as asked:
        await asked.says(words, at=LATER, kind=kind, local=local)
        app = asked.app
        assert asked.why == ["said_back"] and asked.alerts == [ANSWER_ONLY_ZH]
        assert not (app.of("voice_steer") or app.of("voice_number") or app.of("paused") or app.of("voice_request"))
        assert len(app.of("confirm")) == 1
        await asked.says("同意。", at=LATER + 6)
        assert asked.allowed == [True]


async def test_the_question_on_screen_said_back_is_known_though_it_was_read_out_in_other_words():
    async with Asked(read="May I send it?") as asked:
        await asked.says(f"确认{RESTATED}。", at=LATER, kind="change")
        assert asked.why == ["said_back"]


@pytest.mark.parametrize("words", ["把新建文件夹重命名为124", "不要把新建文件夹重命名为123", "把新建文件夹重命名为报告", "改成456"])
async def test_a_change_to_what_is_asked_still_goes_to_the_task_or_holds_it(words):
    async with Asked() as asked:
        await asked.says(words, at=LATER, kind="change")
        assert asked.allowed == [] and "said_back" not in asked.why
        assert asked.app.of("voice_steer") or asked.app.session._arbiter.paused


async def test_the_same_words_not_heard_out_twice_get_other_advice():
    async with Asked() as asked:
        await asked.says("好。", at=LATER, local="")
        await asked.says("好。", at=LATER + 4, local="")
        assert asked.allowed == [] and asked.alerts == [UNFINISHED_ZH, ANSWER_ONLY_ZH]


@pytest.mark.parametrize("lost, again", [("同意", "允许。"), ("确认允许", "确认允许。")])
async def test_a_yes_that_was_lost_may_have_gone_on_and_holds_back_one_other_yes(lost, again):
    """The recognizer here may have heard only the "同意" of "同意，等一下，先别发"."""
    async with Asked() as asked:
        asked.app.live._lost_at = asked.app.session._open_question()[0], [_Turn(0, local_words=lost)]
        await asked.says("好。", at=LATER)
        assert asked.allowed == [] and len(asked.alerts) == 1 and lost in asked.alerts[0]
        await asked.says(again, at=LATER + 4)
        assert asked.allowed == [True]


async def test_a_long_yes_not_heard_out_is_told_to_say_only_yes():
    async with Asked() as asked:
        await asked.says("Yes, please go ahead with it.", at=LATER, seconds=6.0, local="YES PLEASE GO AHEAD WITH IT")
        assert asked.allowed == [] and asked.alerts == [ANSWER_ONLY_EN]


@pytest.mark.parametrize("local, counts", [("允许重命名为一二三", True), ("允许重命名为一二四", False)])
async def test_a_number_in_a_yes_is_the_same_however_the_recognizer_here_writes_it(local, counts):
    async with Asked() as asked:
        await asked.says("允许重命名为123。", at=LATER, local=local, seconds=1.2)
        assert asked.allowed == ([True] if counts else [])


@pytest.mark.parametrize("heard, question, same", [
    ("允许把新建文件夹重命名为123", READ, True), ("把新建文件夹重命名为123", STEP, True), ("Yes, send the reply.", "Send the reply?", True),
    ("把新建文件夹重命名为一二三", READ, True), ("把新建文件夹重命名为12", READ, False), ("把新建文件夹重命名为1234", READ, False),
    ("把123重命名为新建文件夹", READ, False), ("不允许把新建文件夹重命名为123", READ, False), ("删除这个文件", "不删除这个文件？", False),
    ("delete the file", "Do not delete the file?", False), ("Send the reply to Bob", "Send the reply?", False),
    ("Don't send the reply", "Send the reply?", False), ("改成1.5元", "改成15元？", False), ("确认", READ, False), ("", READ, False),
    ("把新建文件夹重命名为123", "", False)])
def test_what_only_says_the_question_back(heard, question, same):
    assert restates(heard, question) is same


async def test_the_run_log_tells_how_long_a_refused_yes_took_and_none_of_its_words():
    async with Asked() as asked:
        await asked.says("确认执行。", at=LATER, seconds=1.8)
        fields = [fields for event, fields in asked.app.marks if event == "live_intent"][-1]
        assert (fields["why"], fields["speech_s"], fields["local_len"]) == ("unfinished", 1.8, 4)
        assert "确认" not in str(fields)
