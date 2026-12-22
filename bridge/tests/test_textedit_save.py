"""Replay TextEdit's AX observations through the session. No desktop or filesystem access."""
import asyncio
import sys

import pytest

from .test_session import Overlay, Scripted

REQUEST = "用文本编辑新建纯文本文件 /Library/demo.txt，写入 hello world 并保存。"
APP = 'App: "文本编辑".\nTree: full\n'
SHEET = APP + '0 表单 保存, Actions: AXRaise\n\t5 文本栏 (text-input, reports focus) 保存为：, Value: demo.txt\n'
DENIED = (APP + '0 表单 (reports focus) 警告, Actions: AXRaise\n'
          '\t2 text 未能将文稿“未命名”保存为“demo.txt”。你没有权限。, Actions: AXShowMenu')
WRONG = (APP + '0 standard window /Library/demo.txt.rtf, Document: file:///Users/test/Downloads/:Library:demo.txt.rtf, Actions: AXRaise\n'
         '\t2 文本输入区 (text-input, reports focus) Value: Hello world, Actions: AXShowMenu')
RIGHT = APP + '0 standard window demo.txt, Document: file:///Library/demo.txt, Actions: AXRaise\n'


async def replay(monkeypatch, observation, *, request=REQUEST, platform="darwin", plan=False):
    monkeypatch.setattr(sys, "platform", platform)
    refusals = []

    async def script(emit, authorize):
        def read(text):
            emit("tool_result", {"name": "computer_use", "result": {"content": [{"type": "text", "text": text}]}})

        read(SHEET)
        emit("tool_call", {"name": "computer_use", "arguments": {"title": "保存", "code": "app.element(9).click()"}})
        if plan:
            authorize.saw(observation)
        else:
            read(observation)
        refusals.append(await authorize("保存", "app.element(9).click()"))
        return "已保存"

    agent = Scripted(script)
    overlay = Overlay(agent)
    await overlay.send("start", task="t1", text=request, mode="act")
    await asyncio.wait_for(overlay.session._worker, 2)
    await overlay.session.close()
    return overlay.events[-1], refusals[0], agent.conversations[0][0]


@pytest.mark.parametrize("plan", [False, True])
async def test_permission_dialog_stops_retries_even_when_model_claims_success(monkeypatch, plan):
    end, refused, _ = await replay(monkeypatch, DENIED, plan=plan)
    assert end.type == "failed" and "权限" in end.fields["reason"]
    assert refused and "Not run" in refused


async def test_document_url_beats_window_title(monkeypatch):
    end, _, _ = await replay(monkeypatch, WRONG)
    assert end.type == "failed" and "位置" in end.fields["reason"]
    assert "Users/test" not in str(end.fields)


async def test_filename_is_not_proof_of_save(monkeypatch):
    end, _, _ = await replay(monkeypatch, SHEET)
    assert end.type == "failed"


async def test_correct_url_and_guidance(monkeypatch):
    end, refused, query = await replay(monkeypatch, RIGHT + "2 text area (text-input) Value: hello world, Actions: AXShowMenu")
    assert end.type == "done" and refused is None
    assert "Cmd+Shift+G" in query and "Document:" in query


async def test_other_platform_and_other_tasks_unchanged(monkeypatch):
    for opts in ({"platform": "linux"}, {"request": "请阅读 /Library/demo.txt"}):
        end, refused, query = await replay(monkeypatch, DENIED, **opts)
        assert end.type == "done" and refused is None and "Cmd+Shift+G" not in query


async def test_capitalization_matters_even_when_the_url_matches(monkeypatch):
    def editor(value):
        return RIGHT + f"\t2 文本输入区 (text-input, reports focus) Value: {value}, Actions: AXShowMenu"

    end, _, _ = await replay(monkeypatch, editor("Hello world"))
    assert end.type == "failed" and "正文" in end.fields["reason"]
    end, _, _ = await replay(monkeypatch, editor("hello world"))
    assert end.type == "done"


def test_only_the_whole_path_in_the_save_sheet_is_refused(monkeypatch):
    from openskydive_bridge.textedit_save import TextEditSave

    monkeypatch.setattr(sys, "platform", "darwin")
    check = TextEditSave.requested("act", REQUEST)
    full = 'app.element(5).type_text("/Library/demo.txt")'
    assert check.refusal(full) is None
    check.saw(SHEET)
    assert "Cmd+Shift+G" in check.refusal(full)
    assert check.refusal('app.type_text("/Library")') is None
    assert check.refusal('app.type_text("demo.txt")') is None
    for mode in ("dry", "guide"):
        assert TextEditSave.requested(mode, REQUEST) is None
    assert TextEditSave.requested("act", "save /a.txt and /b.txt") is None
    assert TextEditSave.requested("act", "save https://example.org/a.txt") is None


async def test_english_alert_and_percent_encoded_url(monkeypatch):
    request = 'Save "/Library/my file.txt" in TextEdit'
    alert = 'App: "TextEdit".\n0 sheet Alert, Actions: AXRaise\n1 text “my file.txt” could not be saved. You don’t have permission.'
    end, _, _ = await replay(monkeypatch, alert, request=request)
    assert end.type == "failed" and "permission" in end.fields["reason"]
    end, _, _ = await replay(monkeypatch, RIGHT.replace("demo.txt", "my%20file.txt"), request=request)
    assert end.type == "done"

async def test_missing_body_cannot_confirm_literal_text(monkeypatch):
    end, _, _ = await replay(monkeypatch, RIGHT)
    assert end.type == "failed" and "正文" in end.fields["reason"]


def test_single_call_can_hide_the_save_sheet(monkeypatch):
    from openskydive_bridge.textedit_save import TextEditSave

    monkeypatch.setattr(sys, "platform", "darwin")
    check = TextEditSave.requested("act", REQUEST)
    check.saw(WRONG)
    assert "位置" in check.failure()


def test_unrelated_app_or_document_text_is_not_a_permission_alert(monkeypatch):
    from openskydive_bridge.textedit_save import TextEditSave

    monkeypatch.setattr(sys, "platform", "darwin")
    check = TextEditSave.requested("act", REQUEST)
    check.saw(DENIED.replace("文本编辑", "Other"))
    check.saw(APP + "1 text 未能将文稿“未命名”保存为“demo.txt”。你没有权限。")
    assert check.failure() is None
    assert check.refusal("app.element(1).click()") is None
