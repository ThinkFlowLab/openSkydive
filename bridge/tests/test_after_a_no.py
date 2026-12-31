"""What the model is told once the user said no to a step: not to do the same in another way, whatever was asked about."""

import asyncio
import json

import pytest

from openskydive_bridge import delete_item, live_brain
from openskydive_bridge.authorizer import NOT_RUN, why_not_run
from openskydive_bridge.confirmation import AFTER_NO, STEERED_NOTE
from openskydive_bridge.live_brain import _ENDS_HERE, recap
from openskydive_bridge.task_outcome import TaskOutcome

from .test_live_brain import SYSTEM, act, gemini, result, sent
from .test_live_brain_controls import ask
from .test_normal_mode import SEND, bridge, start
from .test_session import SLOW, Overlay, SteerableScript
from .test_session import SEND as REPLY


async def test_a_step_the_user_said_no_to_is_not_to_be_done_in_another_way(monkeypatch):
    app = bridge(monkeypatch, SEND, safe=True)
    app.pipe.write(start("发送 123"))
    await app.until(lambda: app.said("confirm"))
    app.pipe.write(json.dumps({"dir": "command", "type": "answer", "task": "t1", "id": "c1", "allow": False}) + "\n")
    await app.until(lambda: app.said("done"))
    assert app.agent.note == NOT_RUN["act"] and AFTER_NO in app.agent.note and why_not_run(app.agent.note) == "declined"
    await app.close()


async def test_a_question_that_nobody_answers_waits_and_is_no_no():
    answers = []

    async def asks(on_event, authorize):
        answers.append(await authorize(*REPLY))

    overlay = Overlay(SteerableScript(asks))
    await overlay.start()
    await overlay.until("confirm")
    await overlay.quiet()
    assert answers == [] and overlay.session._confirmations.waiting
    await overlay.session.close()
    assert answers == []


async def test_a_question_that_a_new_instruction_takes_back_is_not_told_as_a_no():
    answers = []

    async def asks(on_event, authorize):
        answers.append(await authorize(*REPLY))
        await asyncio.sleep(SLOW)

    overlay = Overlay(SteerableScript(asks))
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("follow_up", task="t1", text="Not 30, make it 20")
    await overlay.quiet()
    assert answers == [STEERED_NOTE]
    await overlay.session.close()


def test_one_text_says_it_for_every_kind_of_no():
    outcome = TaskOutcome.__new__(TaskOutcome)
    outcome.forbidden, outcome.skipped, outcome.restricted, outcome.save_requested = set(), {"save"}, {"save"}, False
    for told in (NOT_RUN["act"], delete_item.DECLINED, outcome._decide({"save"})):
        assert AFTER_NO in told and "another way" in AFTER_NO and "Do something else" not in told
    assert _ENDS_HERE.search(NOT_RUN["act"])


@pytest.mark.parametrize("steps", [3, 200])
def test_a_no_from_long_ago_is_still_told_to_a_new_connection(steps):
    messages = [SYSTEM, {"role": "user", "content": "Open the folder"}]
    for n in range(steps):
        messages += [{"role": "assistant", "tool_calls": [{"id": f"c{n}", "function": {"name": "click", "arguments": "{}"}}]},
                     {"role": "tool", "tool_call_id": f"c{n}", "content": "Window 0 " * 60 if n else NOT_RUN["act"]}]
    said, _ = recap(messages, {})
    assert "the user said no. Do not" in said


ANSWER = "The folder could not be opened, but the sum is 450"


def finished(texts, answer=ANSWER, steer=None):
    b = gemini([*[[act(n, "click", app=1, element=n, title=f"Click {n}")] for n in range(1, len(texts) + 1)],
                *[[act(n, "finish", answer=answer)] for n in range(8, 14)]])
    history = [SYSTEM, {"role": "user", "content": "Open the folder and work out 18 times 25, which is 450"}]
    for text in texts:
        history += result(ask(b, history).calls[0]["id"], text)
    if steer:
        history.append({"role": "user", "content": steer})
    assert ask(b, history).text == answer
    return [s[2] for s in sent() if s[0] == "output" and s[2].startswith("Not finished")]


CLICKED = "Action [dispatched]: Element.click"


@pytest.mark.parametrize("texts", [[NOT_RUN["act"]], [NOT_RUN["act"], CLICKED], [delete_item.DECLINED]])
def test_an_answer_that_tells_of_the_no_is_not_sent_back_to_do_it_after_all(texts):
    sent_back = finished(texts)
    assert all(why.endswith(live_brain.EXCEPT_REFUSED) for why in sent_back)
    assert live_brain.OFF not in sent_back


def test_without_a_no_or_after_new_words_the_answer_is_sent_back_as_before():
    assert finished([CLICKED])[0] == live_brain.OFF
