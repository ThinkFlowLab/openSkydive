"""The run log says why a voice intent was not done, with a fixed reason code and, for an answer, word-free flags
(v8.2 test, 2026-12-21: two card answers and a request failed with nothing in the log to say why). Never the words."""
import asyncio
import re

import pytest

from .test_live_voice import SLOW, App, LiveEvent, Steerable, call
from .test_live_voice_answer import ANSWER, asking
from .test_voice_undelivered import Refusing, running, said_while_running

_HAN = re.compile(r"[\u3400-\u9fff]")


def intents(app):
    return [f for m, f in app.marks if m == "live_intent"]


def no_words_logged(app):
    for m, f in app.marks:
        assert not any(isinstance(v, str) and _HAN.search(v) for v in f.values()), (m, f)


@pytest.mark.parametrize("heard, why", [("", "no_words"), ("发", "too_short"), ("好的", "backchannel")])
async def test_a_change_not_caught_says_why(heard, why):
    app = running()
    await said_while_running(app, heard, call("steer", text="改成发给李四"))
    assert intents(app)[0]["why"] == why
    no_words_logged(app)
    await app.session.close()


async def test_a_change_not_taken_says_why():
    app = running(Refusing([("Reading", "app.read()")] * 30, step_delay=SLOW))
    await said_while_running(app, "改成发给李四", call("steer", text="改成发给李四"))
    assert intents(app)[0]["why"] == "not_taken"
    await app.session.close()


async def test_a_done_intent_has_no_reason():
    app = running()
    await said_while_running(app, "改成发给李四", call("steer", text="改成发给李四"))
    assert intents(app)[0]["done"] is True and "why" not in intents(app)[0]
    await app.session.close()


@pytest.mark.parametrize("said, flags", [
    ("批准粘贴", {"has_yes": True, "has_no": False, "extra": True}),  # v8.2 test, turns 2 and 3 (the user's words)
    ("同意粘贴", {"has_yes": True, "has_no": False, "extra": True}),
    ("嗯，可以", {"has_yes": True, "has_no": False, "extra": True}),
    ("粘贴", {"has_yes": False, "has_no": False, "extra": True}),
])
async def test_an_answer_not_taken_says_why_and_its_shape_without_the_words(said, flags):
    app = await asking()
    await app.speak(said)
    await app.backend.says(call(ANSWER, allow=True), LiveEvent("turn_done"))
    answer = [f for f in intents(app) if f["intent"] == ANSWER][-1]
    assert answer["done"] is False and answer["why"] == "not_yes_or_no"
    assert {k: answer[k] for k in flags} == flags
    no_words_logged(app)
    await app.session.close()
