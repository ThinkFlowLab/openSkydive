"""Offline checks at the boundary between a conversation and desktop commands."""

import pytest

from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import same_words

from .test_live_voice import App, call
from .test_local_words import FakeSpotter, spoken


@pytest.mark.parametrize("heard, proposed", [
    ("用计算器算一下三加五", "用计算器算一下3加5"),
    ("查一下尾号零零三五的交易", "查一下尾号0035的交易"),
    ("请在金额列输入一百二十三元", "请在金额列输入123元"),
    ("打开第十二个文件", "打开第12个文件"),
    ("将金额列筛选为三万", "将金额列筛选为３００００"),
    ("按顺序输入二点五", "按顺序输入2.5"),
    ("把金额填为壹佰贰拾叁元", "把金额填为123元"),
])
def test_equivalent_numbers(heard, proposed):
    assert same_words(proposed, heard)


@pytest.mark.parametrize("heard, proposed", [
    ("尾号1234", "尾号1235"), ("尾号0035", "尾号35"), ("一百元", "一千元"),
    ("2.50", "250"), ("-125", "125"), ("10%", "10"), ("第1页第23行", "第12页第3行"),
    ("3、45", "34、5"), ("一千二", "1002"), ("1.2万", "12万"), ("一万元", "一元"),
    ("零零三五", "零零三六"), ("三百五十", "三百五十一"),
    ("人民币壹佰元", "人民币壹仟元"), ("人民币100元", "人民币100分"),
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


@pytest.mark.parametrize("words", ["小王，帮我打开计算器", "张经理，请打开报表", "这句话不是对你说的",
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
