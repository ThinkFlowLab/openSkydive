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


@pytest.mark.parametrize("words,summary,expected", [
    ("Append a paragraph in Word and save", "未能完成：已在指定句子后新起段落，但备注文字没有出现在文档中，保存快捷键也未能执行。", "failed"),
    ("在文末追加备注并保存", "备注文字没有出现在文档中，已保存空段落。", "failed"),
    ("在文末追加备注并保存", "备注文字没有出现在文档中，重试后已成功写入并保存。", "done"),
    ("写入“文字没有出现在文档中”", "已写入“文字没有出现在文档中”。", "done"),
    ("在 Word 文末追加备注并保存", "备注文字未成功写入，文末目前只有一个新建的空段落。", "failed"),
    ("Append a note to report.docx and save", "The text was not written to the file.", "failed"),
    ("Write a note", "I couldn't insert the text.", "failed"),
    ("在文末追加备注并保存", "备注文字没有出现在文档中，随后已成功写入并保存。", "done"),
    ("在文末追加备注并保存", "备注文字没有出现在文档中，随后已成功保存空段落。", "failed"),
    ("保存文档", "已通过菜单保存，保存快捷键未能执行。", "done"),
    ("保存文档", "保存快捷键未能执行。", "failed"),
    ("保存文档", "保存快捷键未能执行，已通过菜单保存。", "done"),
    ("保存文档", "文件保存失败。", "failed"),
    ("保存文档", "保存失败，重试后未成功保存。", "failed"),
    ("写入备注，不要保存", "未成功写入", "failed"),
    ("Write hello but do not save", "I could not write hello.", "failed"),
    ("保存文档", "已保存未保存的文档。", "done"),
    ("写入备注并保存", "未成功写入，重试后已成功保存空文档。", "failed"),
    ("Append a note and save", "Text was not inserted. After retrying I successfully saved the empty document.", "failed"),
    ("写入备注，不要保存", "已写入备注，未保存。", "done"),
    ("Write a note and save", "Text was not written. After retrying I successfully wrote it and saved.", "done"),
    ("Append a note and save", "Text was not inserted. File saved successfully.", "failed"),
    ("保存文档", "第一次保存失败，重试后已成功保存。", "done"),
    ("Write a note", "The note was saved.", "done"),
    ("Close without saving, do not save", "I did not save the file.", "done"),
    ("只读查看保存失败的原因", "文件保存失败。", "done"),
    ("Explain the error", "The text was not written.", "done"),
    ("写入“保存失败”", "已写入“保存失败”。", "done"),
])
async def test_reported_write_failure_cannot_finish_as_done(words, summary, expected):
    async def script(emit, authorize):
        return summary

    app = Overlay(Scripted(script))
    try:
        await app.send("start", task="t", text=words, mode="act")
        await asyncio.wait_for(app.session._worker, 2)
        end = app.events[-1]
        assert end.type == expected
        if expected == "failed":
            assert summary in end.fields["reason"]
            assert not app.of("done")
    finally:
        await app.session.close()
