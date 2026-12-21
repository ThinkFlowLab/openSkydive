"""Offline checks at the boundary between a conversation and desktop commands."""

import asyncio

import pytest

from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import same_words

from .test_live_voice import App, call
from .test_local_words import FakeSpotter, spoken


class FinishingTask:
    """The last step can complete while its follow-up is still being transcribed."""

    def __init__(self, fail):
        self.finish = asyncio.Event()
        self.fail = fail

    async def run(self, query, conversation_id, heard, authorize):
        await self.finish.wait()
        if self.fail:
            raise RuntimeError("Task failed")
        return "计算器已打开"


@pytest.mark.parametrize("intent", ["steer", "start_task"])
@pytest.mark.parametrize("outcome", ["done", "failed", "stop", "replacement", "side"])
async def test_late_follow_up_is_reviewable_only_after_normal_completion(intent, outcome):
    agent = FinishingTask(outcome == "failed")
    app = App(agent)
    try:
        await app.voice_on()
        await app.send("start", task="t1", text="打开计算器", mode="act")
        words = "小王你帮我算一下三加五" if outcome == "side" else "算一下三加五"
        await app.speak()
        if outcome == "stop":
            await app.send("stop", task="t1")
        else:
            worker = app.session._worker
            agent.finish.set()
            await asyncio.wait_for(worker, 1)
        if outcome == "replacement":
            agent.finish.clear()
            await app.send("start", task="t2", text="打开记事本", mode="act")
        await app.backend.says(LiveEvent("heard", text=words), call(intent, text="算一下3加5"),
                               call(intent, text="重复"), LiveEvent("turn_done"))
        drafts = [event.fields for event in app.of("voice_request")]
        assert drafts == ([{"text": words, "heard": words, "submit": False}] if outcome == "done" else [])
        assert not app.of("voice_steer")
        assert not app.live._lines
    finally:
        await app.session.close()


@pytest.mark.parametrize("heard, proposed", [
    ("用计算器算一下三加五", "用计算器算一下3加5"),
    ("查一下尾号零零三五的交易", "查一下尾号0035的交易"),
    ("请在金额列输入一百二十三元", "请在金额列输入123元"),
    ("打开第十二个文件", "打开第12个文件"),
    ("将金额列筛选为三万", "将金额列筛选为３００００"),
    ("按顺序输入二点五", "按顺序输入2.5"),
    ("把金额填为壹佰贰拾叁元", "把金额填为123元"),
    ("金额是.5元", "金额是0.5元"),
    ("金额是负 100元", "金额是-100元"),
])
def test_equivalent_numbers(heard, proposed):
    assert same_words(proposed, heard)


@pytest.mark.parametrize("heard, proposed", [
    ("尾号1234", "尾号1235"), ("尾号0035", "尾号35"), ("一百元", "一千元"),
    ("2.50", "250"), ("-125", "125"), ("10%", "10"), ("第1页第23行", "第12页第3行"),
    ("3、45", "34、5"), ("一千二", "1002"), ("1.2万", "12万"), ("一万元", "一元"),
    ("零零三五", "零零三六"), ("三百五十", "三百五十一"),
    ("人民币壹佰元", "人民币壹仟元"), ("人民币100元", "人民币100分"),
    (".5元", "5元"), ("- 100元", "100元"), ("负 100元", "100元"), ("-.5", "5"),
])
def test_a_small_change_to_a_number_cannot_pass_on_similarity(heard, proposed):
    prefix = "请按照表格中的记录查找刚才选中的项目，注意核对"
    assert not same_words(prefix + proposed, prefix + heard)


async def test_a_number_mismatch_waits_for_review_with_the_original_words():
    app = App()
    try:
        await app.voice_on()
        heard = "请筛选交易记录中尾号1234的银行卡"
        await app.speak(heard)
        await app.backend.says(call("start_task", text=heard.replace("1234", "1235")), LiveEvent("turn_done"))
        assert app.of("voice_request")[-1].fields == {"heard": heard, "text": heard, "submit": False}
    finally:
        await app.session.close()


async def test_a_mismatched_amount_never_reaches_the_running_task():
    app = App()
    try:
        await app.voice_on()
        await app.start()
        await app.speak("请在这个表格里把金额改成一百元")
        await app.backend.says(call("steer", text="请在这个表格里把金额改成一千元"), LiveEvent("turn_done"))
        assert not app.of("voice_steer")
        assert app.session._arbiter.holder == "voice"
    finally:
        await app.session.close()


async def test_number_formatting_never_substitutes_the_models_words():
    app = App()
    try:
        await app.voice_on()
        heard = "用计算器算一下三加五"
        await app.speak(heard)
        await app.backend.says(call("start_task", text="用计算器算一下3加5"), LiveEvent("turn_done"))
        assert app.of("voice_request")[-1].fields == {"heard": heard, "text": heard, "submit": True}
    finally:
        await app.session.close()


@pytest.mark.parametrize("words", ["小王，你继续", "小王你继续", "李经理你来继续"])
async def test_a_side_conversation_cannot_resume_a_paused_task(words):
    app = App()
    try:
        await app.voice_on()
        await app.start()
        await app.speak("停一下")
        await app.backend.says(call("pause"), LiveEvent("turn_done"))
        await app.speak(words)
        await app.backend.says(call("resume"), LiveEvent("turn_done"))
        assert app.session._arbiter.holder == "voice"
    finally:
        await app.session.close()


@pytest.mark.parametrize("words", ["小王，帮我打开计算器", "张经理，请打开报表", "李经理请打开报表", "这句话不是对你说的",
                                  "做到哪了？", "现在进度怎么样", "我知道了", "How far along are you?"])
async def test_side_speech_and_progress_questions_cannot_start_tasks(words):
    app = App()
    try:
        await app.voice_on()
        await app.speak(words)
        await app.backend.says(call("start_task", text=words), LiveEvent("turn_done"))
        assert not app.of("voice_request")
    finally:
        await app.session.close()


async def test_the_local_recognizer_can_veto_a_command_addressed_to_someone_else():
    app = App(spotter=FakeSpotter("小李，麻烦你打开报表"))
    try:
        await app.voice_on()
        await spoken(app)
        await app.backend.says(LiveEvent("heard", text="麻烦你打开报表"),
                               call("start_task", text="麻烦你打开报表"), LiveEvent("turn_done"))
        assert not app.of("voice_request")
    finally:
        await app.session.close()


@pytest.mark.parametrize("with_call", [True, False])
async def test_a_vetoed_aside_cannot_supply_the_action_for_the_next_sentence(with_call):
    aside = "小李，帮我删除那个"
    spotter = FakeSpotter(aside)
    app = App(spotter=spotter)
    try:
        await app.voice_on()
        await spoken(app)
        words = "帮我删除那个" if with_call else aside
        calls = [call("start_task", text=words)] if with_call else []
        await app.backend.says(LiveEvent("heard", text=words), *calls, LiveEvent("turn_done"))
        assert not app.of("voice_request") and not app.live._lines and app.live._vague is None
        spotter.partial = spotter.final = "红色那个"
        await spoken(app)
        await app.backend.says(LiveEvent("heard", text="红色那个"), call("start_task", text="红色那个"),
                               LiveEvent("turn_done"))
        assert all("删除" not in event.fields["text"] for event in app.of("voice_request"))
    finally:
        await app.session.close()
