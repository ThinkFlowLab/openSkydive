"""Last observations and voice requests around task completion."""

import asyncio

import pytest

from .test_live_voice import LiveEvent, _ended_while_speaking, call
from .test_session import Overlay, Scripted


@pytest.mark.parametrize("command", ["start_task", "steer"])
async def test_late_copy_of_just_finished_request_is_not_run(command):
    app = await _ended_while_speaking("打开计算器")
    try:
        await app.backend.says(call(command, text="打开计算器"), LiveEvent("turn_done"))
        assert not app.of("voice_request")
        assert "重复" in app.of("voice_alert")[-1].fields["text"]
        await app.speak("再打开计算器")
        await app.backend.says(call("start_task", text="再打开计算器"), LiveEvent("turn_done"))
        assert [e.fields["text"] for e in app.of("voice_request")] == ["再打开计算器"]
    finally:
        await app.session.close()


DRAFT = "打开微信，给测试联系人输入 hello，不要发送"
PROJECT = "打开 IDEA，新建项目，编写 Hello World"
EMPTY = 'Window 0, App: "WeChat".\nTree: full\n1 text Test\n3 textbox Message, Value: \n4 button Send'
SDK = 'Window 0, App: "IntelliJ IDEA".\nTree: full\n1 text No SDK selected\n2 button Create, disabled'


@pytest.mark.parametrize("request_text,trees,reason", [
    (DRAFT, [EMPTY], "failed.wechatEmpty"), (DRAFT, [EMPTY, EMPTY.replace("Value: ", "Value: hello")], ""),
    ("打开微信，发送 hello 给测试联系人", [EMPTY], ""),
    (DRAFT, [EMPTY.replace("textbox Message, Value: ", '编辑 (text-input) 消息, Value: ""')], "failed.wechatEmpty"),
    ("打开微信，给测试联系人发 hello 消息", [EMPTY.replace("1 text Test", "1 alert 发送失败")], "failed.wechatNotSent"),
    (PROJECT, [SDK.replace("Create, disabled", "(reported disabled) Create, Click: deferred")], "failed.noSdk"),
    (PROJECT, [SDK], "failed.noSdk"), (PROJECT, [SDK, SDK.split("1 text")[0] + "1 text Main.java"], ""),
    (PROJECT, [SDK.replace("IntelliJ IDEA", "TextEdit")], ""),
    ("查看 IDEA 当前 SDK 状态", [SDK], ""),
])
async def test_completion_checks_only_evidence_for_the_requested_app(request_text, trees, reason):
    async def script(emit, authorize):
        for tree in trees:
            emit("tool_result", {"name": "computer_use", "result": {"content": [{"type": "text", "text": tree}]}})
        return "任务已完成"

    app = Overlay(Scripted(script))
    try:
        await app.send("start", task="t", text=request_text, mode="act")
        await asyncio.wait_for(app.session._worker, 2)
        end = app.events[-1]
        assert end.type == ("failed" if reason else "done")
        if reason:
            assert end.fields["reason"].code == reason
    finally:
        await app.session.close()
