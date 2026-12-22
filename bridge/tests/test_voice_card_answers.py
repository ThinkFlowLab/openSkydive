"""RFC v2 step 4 (the user's decision, 2026-12-21): an answer to the card on screen is the ear's (intent kind answer),
with the user's words it rests on checked here to be in the transcript, for the card that was open when the sentence
began. Repro of the v8.2 run (runs/20261221-171423-...): "批准粘贴" and "同意粘贴" were refused by the word list."""
import pytest

from openskydive_bridge.live_port import ANSWER, LiveEvent

from .test_live_voice import call
from .test_live_voice_answer import asking, results, until


def answer(allow, evidence, kind="answer"):
    return LiveEvent("call", call_id="c1", name="intent",
                     args={"kind": kind, "answer": "allow" if allow else "deny", "evidence": evidence})


@pytest.mark.parametrize("said, evidence, allow", [
    ("批准粘贴", "批准粘贴", True), ("同意粘贴", "同意粘贴", True), ("嗯，可以", "嗯，可以", True), ("可以。", "可以", True),
    ("跳过", "跳过", False), ("No, don't send it.", "No, don't send it", False)])
async def test_the_ears_answer_with_the_users_words_answers_the_card(said, evidence, allow):
    app = await asking()
    await app.speak(said)
    await app.backend.says(answer(allow, evidence), LiveEvent("turn_done"))
    assert [e.fields for e in app.of("voice_answer")] == [{"task": "t1", "id": "c1", "allow": allow}]
    assert results(app) == ["allowed" if allow else "denied"]
    await until(app, "done")
    await app.session.close()


async def test_words_the_user_did_not_say_answer_nothing_and_the_card_stays():
    app = await asking()
    await app.speak("这是什么")
    await app.backend.says(answer(True, "可以"), LiveEvent("turn_done"))
    assert not app.of("voice_answer")
    assert app.session._open_question() is not None
    assert app.of("voice_intent")[-1].fields["intent"] == ANSWER and not app.of("voice_intent")[-1].fields["done"]
    await app.session.close()


async def test_a_call_of_the_tool_before_it_quotes_no_words_and_answers_nothing():
    app = await asking()
    await app.speak("可以")
    await app.backend.says(call(ANSWER, allow=True), LiveEvent("turn_done"))
    assert not app.of("voice_answer") and app.session._open_question() is not None
    await app.session.close()


async def test_this_machines_words_alone_answer_nothing():
    app = await asking()
    await app.speak("可以")
    await app.backend.says(LiveEvent("heard", text="可以"), LiveEvent("turn_done"))
    assert not app.of("voice_answer") and app.session._open_question() is not None
    await app.session.close()


async def test_a_card_check_hook_is_off_by_default_and_can_refuse():
    # Risky cards will need the tail number too (the number-check RFC): a hook, off by default, not built here.
    app = await asking()
    assert app.live.answer_check is None
    app.live.answer_check = lambda question_id, evidence: False
    await app.speak("可以")
    await app.backend.says(answer(True, "可以"), LiveEvent("turn_done"))
    assert not app.of("voice_answer") and app.session._open_question() is not None
    await app.session.close()


@pytest.mark.parametrize("local", ["不可以", "可以吗", "先别允许"])
async def test_an_answer_this_computer_heard_otherwise_answers_nothing(local):
    # Re-review S-2 (2026-12-22): this computer heard more, or a question, than the cloud transcript "可以".
    from .test_local_words import FakeSpotter
    app = await asking()
    try:
        app.live._spotter = FakeSpotter(local)
        await app.speak("可以")
        await app.backend.says(answer(True, "可以"), LiveEvent("turn_done"))
        assert not app.of("voice_answer")
        assert app.session._open_question() is not None
    finally:
        await app.session.close()
