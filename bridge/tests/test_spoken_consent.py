"""A clear yes to a question on screen counts once, or the bar says at once why not and the next one counts."""


import pytest

from openskydive_bridge.arbiter import pause_button, resume_button, voice_pause
from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import (ANSWER_ECHO_ZH, ANSWER_ONLY_EN, ANSWER_ONLY_ZH, ANSWER_OVER_VOICE_ZH, ANSWER_PAUSED_EN,
                                           ANSWER_PAUSED_ZH, ANSWER_SLOW_EN, ANSWER_SLOW_ZH, TOO_QUIET_ZH, UNFINISHED_ZH,
                                           VOICE_CANNOT_RESUME, _Turn)
from openskydive_bridge.voice_decide import restates

from .spoken_consent import JUST_AFTER, LATER, READ, STEP, TIMES, WHILE_READ, Asked

RESTATED = "发送，把新建文件夹重命名为123"  # all of the question on screen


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
    (f"确认{RESTATED}。", f"确认{RESTATED}"), (f"确认{RESTATED}。", "确认发送把新建文件夹重命名为一二三"), (RESTATED, RESTATED),
    ("发送，把新建文件夹重命名为一二三", RESTATED), (f"{RESTATED}，同意。", "")])
@pytest.mark.parametrize("kind", ["change", "request", "unclear", "question", "chat", "ack"])
async def test_the_whole_question_said_back_changes_nothing_and_the_next_yes_counts(words, local, kind):
    async with Asked() as asked:
        await asked.says(words, at=LATER, kind=kind, local=local)
        app = asked.app
        assert asked.why == ["said_back"] and asked.alerts == [ANSWER_ONLY_ZH]
        assert not (app.of("voice_steer") or app.of("voice_number") or app.of("paused") or app.of("voice_request"))
        assert len(app.of("confirm")) == 1
        await asked.says("同意。", at=LATER + 6)
        assert asked.allowed == [True]


@pytest.mark.parametrize("step, words, local", [
    ("Delete all files except report.txt", "Delete all files", "DELETE ALL FILES"),
    ("Send the email to Bob and Alice", "Send the email to Bob", "SEND THE EMAIL TO BOB"),
    ("Send the reply to Bob", "Yes but don't send the reply to Bob", "YES BUT DON'T SEND THE REPLY TO BOB"),
    ("Send the reply to Bob", "Send the reply to Bob", "DON'T SEND THE REPLY TO BOB"),
    ("Send the reply to Bob", "Send the reply to Bob tomorrow", ""),
    ("发送：把报告发送给张三和李四", "把报告发送给张三", "把报告发送给张三"),
    ("发送：把报告发送给张三和李四", "发送，把报告发送给张三", ""),
    (STEP, f"确认{RESTATED}。", "确认发送把新建文件夹重命名为一百二十"),
    (STEP, "把新建文件夹重命名为123", "")])
@pytest.mark.parametrize("kind", ["change", "request"])
async def test_a_part_of_the_question_or_anything_beside_it_is_a_change(step, words, local, kind):
    async with Asked(step=step, read=words) as asked:
        await asked.says(words, at=LATER, kind=kind, local=local, seconds=1.5)
        app = asked.app
        assert "said_back" not in asked.why and ANSWER_ONLY_ZH not in asked.alerts and ANSWER_ONLY_EN not in asked.alerts
        assert app.of("voice_steer") or app.of("voice_queue") or app.session._arbiter.paused


KINDS = ["answer", "change", "request", "unclear", "question", "chat"]


@pytest.mark.parametrize("words", [READ, "这一步需要你确认", "要发送，把新建文件夹重命名为一二三吗？"])
@pytest.mark.parametrize("kind", KINDS)
async def test_the_apps_own_voice_heard_word_for_word_says_nothing_on_the_bar(words, kind):
    async with Asked() as asked:
        await asked.says(words, at=WHILE_READ, kind=kind)
        assert asked.allowed == [] and asked.alerts == [] and not asked.app.session._arbiter.paused
        await asked.says("同意。", at=LATER + 6)
        assert asked.allowed == [True]


@pytest.mark.parametrize("words, local", [
    ("把新建文件夹重命名为124", None), ("不要，把新建文件夹重命名为124", None), ("不要把新建文件夹重命名为123", None),
    ("把新建文件夹重命名为1234", None), ("要发送，把新建文件夹重命名为122吗", None), ("把新建文件夹重命名为123", "把新建文件夹重命名为一二四"),
    ("把新建文件夹重命名为123", "先不要把新建文件夹重命名为一二三"), ("把新建文件夹重命名", None), ("把新建文件夹重命名为123吗", None), ("要发送", None)])
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("at", [WHILE_READ, JUST_AFTER])
async def test_a_change_near_the_read_out_is_told_and_the_next_yes_does_not_run_the_old_step(words, local, kind, at):
    async with Asked() as asked:
        await asked.says(words, at=at, kind=kind, local=local)
        assert asked.allowed == [] and len(asked.alerts) == 1
        await asked.says("同意。", at=LATER + 6)
        assert asked.allowed == [] and (len(asked.alerts) == 2 and words in asked.alerts[1] or asked.app.of("voice_steer")
                                        or asked.app.session._arbiter.paused)


@pytest.mark.parametrize("step, read, words", [
    ("Delete all files, except report.txt", "Shall I go on? Delete all files, except report.txt?", "Delete all files"),
    ("把报告发送给张三，抄送李四", "要把报告发送给张三，抄送李四吗？", "要把报告发送给张三"), ("把报告发送给张三，抄送李四", "把报告发送给张三，抄送李四，要执行吗？", "把报告发送给张三"),
    ("Send to Bob, Alice, and Carl", "Send to Bob, Alice, and Carl?", "Send to Bob"), ("Send to Bob, Alice, and Carl", "Send to Bob, Alice, and Carl?", "Send to Bob, Alice"),
    ("Delete all files, except report.txt", "要删除所有文件，除了 report.txt 吗？", "要删除所有文件"),  # read out in another language
    ("Delete all files, except report.txt", "Shall I go on? Delete all files, except report.txt?", "Shall I go on? Delete all files")])
@pytest.mark.parametrize("kind", KINDS)
async def test_a_whole_phrase_of_the_question_said_over_it_is_told_and_holds_back_the_next_yes(step, read, words, kind):
    async with Asked(step=step, read=read) as asked:
        await asked.says(words, at=WHILE_READ, kind=kind, seconds=1.2)
        assert asked.allowed == [] and len(asked.alerts) == 1
        await asked.says("Yes.", at=LATER + 6)
        assert asked.allowed == []


async def test_part_of_the_people_it_is_sent_to_is_no_echo():
    async with Asked(step="发送：把报告发送给张三和李四", read="要把报告发送给张三和李四吗？") as asked:
        await asked.says("把报告发送给张三", at=WHILE_READ, kind="change")
        assert len(asked.alerts) == 1
        await asked.says("同意。", at=LATER + 6)
        assert asked.allowed == []
        await asked.says("同意。", at=LATER + 10)  # told what was heard before: this one counts
        assert asked.allowed == [True]


@pytest.mark.parametrize("words", ["Send the reply to Rob", "Don't send the reply to Bob", "Send the reply to Bob tomorrow"])
@pytest.mark.parametrize("kind", KINDS[1:])
async def test_an_english_change_over_the_read_out_is_told_and_holds_back_the_next_yes(words, kind):
    async with Asked(step="Send the reply to Bob", read="Shall I go on? Send the reply to Bob?") as asked:
        await asked.says(words, at=WHILE_READ, kind=kind, seconds=1.5)
        queued = asked.app.of("voice_queue")  # a request of its own: the bar shows that it waits
        assert asked.allowed == [] and (queued or len(asked.alerts) == 1)
        held = queued or asked.app.session._arbiter.paused  # taken for a change: the overlay takes no yes in the pause
        await asked.says("Yes.", at=LATER + 6)
        assert held or asked.allowed == []


@pytest.mark.parametrize("words, kind", [("执行。", "answer"), ("要。", "answer"), (RESTATED, "answer"), (RESTATED, "change"),
                                         (RESTATED, "chat"), (READ, "question")])
async def test_what_is_said_just_after_the_read_out_is_told_why_it_did_not_count(words, kind):
    async with Asked(read=READ + "执行吗？") as asked:
        await asked.says(words, at=JUST_AFTER, kind=kind)
        assert asked.allowed == [] and len(asked.alerts) == 1


async def test_a_no_in_a_pause_is_handed_on_and_the_step_does_not_run():
    async with Asked() as asked:
        asked.app.live._hands.pause()
        await asked.says("不要。", at=LATER, answer="deny")
        assert asked.allowed == [False] and asked.why == []
        assert asked.app.session._open_question() is None and asked.app.session._arbiter.paused


@pytest.mark.parametrize("words", ["把新建文件夹重命名为124", "不要把新建文件夹重命名为123", "把新建文件夹重命名为报告", "改成456"])
async def test_a_change_to_what_is_asked_still_goes_to_the_task_or_holds_it(words):
    async with Asked() as asked:
        await asked.says(words, at=LATER, kind="change")
        assert asked.allowed == [] and "said_back" not in asked.why
        assert asked.app.of("voice_steer") or asked.app.session._arbiter.paused


async def test_a_yes_alone_is_never_told_to_say_only_yes():
    async with Asked() as asked:
        await asked.says("好。", at=LATER, local="")
        await asked.says("好。", at=LATER + 4, local="")
        assert asked.allowed == [] and asked.alerts == [UNFINISHED_ZH, UNFINISHED_ZH]


@pytest.mark.parametrize("lost, again", [("同意", "允许。"), ("确认允许", "确认允许。")])
async def test_a_yes_that_was_lost_may_have_gone_on_and_holds_back_one_other_yes(lost, again):
    """The recognizer here may have heard only the "同意" of "同意，等一下，先别发"."""
    async with Asked() as asked:
        asked.app.live._lost_at = asked.app.session._open_question()[0], [_Turn(0, local_words=lost)]
        await asked.says("好。", at=LATER)
        assert asked.allowed == [] and len(asked.alerts) == 1 and lost in asked.alerts[0]
        await asked.says(again, at=LATER + 4)
        assert asked.allowed == [True]


@pytest.mark.parametrize("words, seconds, told", [
    ("同意。", 1.0, ANSWER_SLOW_ZH), ("确认。", 1.0, ANSWER_SLOW_ZH), ("Yes.", 1.0, ANSWER_SLOW_EN), ("确认执行。", 1.8, ANSWER_SLOW_ZH),
    ("Yes, please go ahead with it.", 6.0, ANSWER_SLOW_EN)])
async def test_a_slow_yes_never_counts_and_is_told_to_be_said_at_the_usual_pace(words, seconds, told):
    async with Asked() as asked:
        for again in range(3):
            await asked.says(words, at=LATER + 8 * again, seconds=seconds)
            assert asked.allowed == [] and asked.why == ["unfinished"] * (again + 1) and asked.alerts == [told] * (again + 1)
        await asked.says(words, at=LATER + 24, seconds=0.6)
        assert asked.allowed == [True] and len(asked.alerts) == 3


@pytest.mark.parametrize("words, told, again", [("同意。", ANSWER_PAUSED_ZH, ANSWER_SLOW_ZH), ("Yes.", ANSWER_PAUSED_EN, ANSWER_SLOW_EN)])
@pytest.mark.parametrize("by", ["voice", "the button"])
async def test_a_slow_yes_in_a_pause_is_told_to_go_on_with_the_task_first(words, told, again, by):
    async with Asked() as asked:
        arbiter = asked.app.session._arbiter
        arbiter.signal({"voice": voice_pause(), "the button": pause_button("Paused")}[by], running=True)
        assert arbiter.paused
        await asked.says(words, at=LATER, seconds=1.0)
        if by == "the button":  # a spoken "continue" does not end it
            told = "任务已手动暂停，请点击继续" if told == ANSWER_PAUSED_ZH else VOICE_CANNOT_RESUME
        assert asked.allowed == [] and asked.alerts == [told] and arbiter.paused
        arbiter.signal(resume_button(), running=True)
        await asked.says(words, at=LATER + 8, seconds=1.0)
        assert asked.allowed == [] and asked.alerts == [told, again]


@pytest.mark.parametrize("more, why", [
    ({"local": ""}, "unfinished"), ({"local": "同意先别发"}, "local_differs"), ({"local": "", "seconds": 0.5}, "unfinished")])
async def test_a_yes_refused_for_another_reason_is_not_called_slow(more, why):
    async with Asked() as asked:
        await asked.says("同意。", at=LATER, **{"seconds": 1.0, **more})
        assert asked.allowed == [] and asked.why == [why] and asked.alerts == [UNFINISHED_ZH]


async def test_a_slow_yes_over_the_read_out_is_told_of_the_read_out():
    async with Asked() as asked:
        await asked.says("确认。", at=WHILE_READ, seconds=1.0)
        assert asked.allowed == [] and asked.alerts == [ANSWER_ECHO_ZH]


async def test_a_long_yes_not_heard_out_is_told_to_say_only_yes():
    async with Asked() as asked:
        await asked.says("Yes, please go ahead with it.", at=LATER, seconds=6.0, local="")
        assert asked.allowed == [] and asked.alerts == [ANSWER_ONLY_EN]


@pytest.mark.parametrize("local, counts", [("允许重命名为一二三", True), ("允许重命名为一二四", False)])
async def test_a_number_in_a_yes_is_the_same_however_the_recognizer_here_writes_it(local, counts):
    async with Asked() as asked:
        await asked.says("允许重命名为123。", at=LATER, local=local, seconds=1.2)
        assert asked.allowed == ([True] if counts else [])


@pytest.mark.parametrize("heard, question, same", [
    (f"允许{RESTATED}", STEP, True), (RESTATED, STEP, True), ("Yes, send the reply.", "Send the reply?", True), ("发送把新建文件夹重命名为一二三", STEP, True),
    ("Do not delete the file", "Do not delete the file?", True), ("把新建文件夹重命名为123", STEP, False), ("发送把新建文件夹重命名为12", STEP, False),
    ("发送把新建文件夹重命名为1234", STEP, False), (f"不允许{RESTATED}", STEP, False), (f"确认后{RESTATED}", STEP, False), (f"是{RESTATED}", STEP, False),
    ("删除这个文件", "不删除这个文件？", False), ("delete the file", "Do not delete the file?", False), ("Ne supprime pas le fichier", "Supprime le fichier?", False),
    ("Nicht senden die Mail", "Senden die Mail?", False), ("Send the reply to Bob", "Send the reply?", False), ("Don't send the reply", "Send the reply?", False),
    ("改成1.5元", "改成15元？", False), ("删除C#文件", "删除C++文件？", False), ("删除C文件", "删除C++文件？", False), ("确认", STEP, False), ("", STEP, False), (RESTATED, "", False)])
def test_what_only_says_the_question_back(heard, question, same):
    assert restates(heard, question) is same


async def test_the_run_log_tells_how_long_a_refused_yes_took_and_none_of_its_words():
    async with Asked() as asked:
        await asked.says("确认执行。", at=LATER, seconds=1.8)
        fields = [fields for event, fields in asked.app.marks if event == "live_intent"][-1]
        assert (fields["why"], fields["speech_s"], fields["local_len"]) == ("unfinished", 1.8, 4)
        assert "确认" not in str(fields)
