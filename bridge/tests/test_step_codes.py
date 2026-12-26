"""Titles and summaries that the bridge writes itself: the Demo's, a shortcut's and those around the model's own words."""

import asyncio
from types import SimpleNamespace

import pytest

from openskydive_bridge.code_loop import NOT_CLEARED_TOLD, Worker
from openskydive_bridge.fake_agent import DEMO_SCRIPT, FakeAgent
from openskydive_bridge.instant import abort_message
from openskydive_bridge.mapping import MAX_TITLE, EventMapper, fit_title
from openskydive_bridge.messages import Message, says
from openskydive_bridge.run import Run

from .test_session import Overlay


async def test_every_text_of_the_demo_has_a_code():
    overlay = Overlay(FakeAgent(DEMO_SCRIPT))
    await overlay.send("start", task="t1", text="export it", mode="act")
    await asyncio.wait_for(overlay.session._worker, 5)
    assert [says(event.fields)["title"]["code"] for event in overlay.of("step")] == [
        "step.demoRead", "step.demoMenu", "step.demoExport", "step.demoCheck"]
    assert says(overlay.of("done")[0].fields)["summary"] == {"code": "done.allSteps", "values": {"total": 4}}


@pytest.mark.parametrize(("title", "shown", "code"), [
    ("", "Working", "step.working"), (None, "Working", "step.working"), ("List the running apps", "List the running apps", "step.listApps"),
    ("列出正在运行的应用", "列出正在运行的应用", "step.listApps"), (Message("step.demoMenu"), "Opening the File menu", "step.demoMenu"),
])
def test_a_title_of_the_bridge_has_a_code_also_after_it_was_json(title, shown, code):
    [event] = EventMapper("t1").map("tool_call", {"arguments": {"title": title}})
    assert event.fields["title"] == shown and says(event.fields)["title"]["code"] == code


@pytest.mark.parametrize("title", ["Click Save", "点击保存", "x" * 500, "Working on it"])
def test_a_title_of_the_model_has_none(title):
    [event] = EventMapper("t1").map("tool_call", {"arguments": {"title": title}})
    assert "title" not in says(event.fields)


@pytest.mark.parametrize(("asked", "shown"), [("export", "Click it (on your other screen)"), ("导出", "Click it（在另一块屏幕上）")])
def test_a_spot_on_another_screen_is_told_with_the_models_title_as_a_value(monkeypatch, asked, shown):
    sent = []
    run = Run("t1", sent.append)
    run.asked_for = asked
    monkeypatch.setattr(run._pointer, "place", lambda code: None)
    monkeypatch.setattr(run._pointer, "on_another_screen", lambda code: True)
    run.guided("Click it", "app.click(1, 2)")
    assert sent[0].fields["title"] == sent[0].fields["label"] == shown
    assert says(sent[0].fields)["title"] == says(sent[0].fields)["label"] == {"code": "step.onOtherScreen", "values": {"title": "Click it"}}


@pytest.mark.parametrize("code", ["incomplete", "missing", "not_foreground", "ambiguous", "anything else"])
def test_a_shortcut_that_was_not_sent_says_why_in_the_language_spoken_with_one_code(code):
    english, chinese = abort_message(code), abort_message(code, cjk=True)
    assert english.startswith("Not run") and chinese.startswith("未执行") and english.say == chinese.say


@pytest.mark.parametrize(("summary", "text", "code"), [("Saved it.", f"Saved it.\n\n{NOT_CLEARED_TOLD}", "done.and"), ("", NOT_CLEARED_TOLD, "done.notCleared")])
async def test_a_warning_after_the_models_answer_keeps_its_code(summary, text, code):
    async def reset():
        return SimpleNamespace(isError=True)

    worker = Worker(reset)
    await worker.running(lambda: asyncio.sleep(0))
    await worker.clear()
    told = worker.told(summary)
    assert told == text and told.say["code"] == code


def test_a_title_of_the_bridge_as_long_as_a_title_may_be_is_not_cut():
    room = MAX_TITLE - len(Message("step.onOtherScreen", title=""))
    whole = Message("step.onOtherScreen", title="x" * room)
    assert len(whole) == MAX_TITLE and fit_title(whole) is whole
    cut = fit_title(Message("step.onOtherScreen", title="x" * (room + 1)))
    assert len(cut) == MAX_TITLE and not isinstance(cut, Message)
