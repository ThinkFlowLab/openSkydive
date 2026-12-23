"""A spoken request starts once its sentence is over: its numbers, a "which one?" about it, and what is said around it."""

import asyncio

import pytest

from openskydive_bridge.live_port import LiveEvent

from .test_live_voice import call, ear
from .voice_stand_ins import VoiceApp, voice_app


async def test_nothing_starts_before_the_sentence_is_over_and_then_one_task_does():
    app = await voice_app()
    await app.say("Open", "Open Calculator and", "Open Calculator and add 5")
    assert not app.of("voice_request") and not app.session._running()
    await app.finish("Open Calculator and add 5 and 6")
    await app.backend.says(LiveEvent("heard", text="Open Calculator and add 5 and 6."),
                           call("start_task", text="x"), LiveEvent("turn_done"))
    await asyncio.sleep(0.02)
    assert [e.fields["text"] for e in app.of("voice_request")] == ["Open Calculator and add 5 and 6."]
    assert app.session._running()
    await app.session.close()


def quoted(evidence):
    return LiveEvent("call", call_id="c1", name="intent", args={"kind": "request", "evidence": evidence})


SUM = "Open Calculator, and add 129312 plus 1231, no, 1232."


@pytest.mark.parametrize("evidence", [SUM, "add 129312 plus 1231", "1231, no, 1232"])
async def test_a_request_quoted_in_part_starts_whichever_of_its_numbers_the_quote_has(evidence):
    """Live, 2026-12-22: a sentence with a corrected number was refused as "the numbers don't match"."""
    app = await voice_app()
    await app.say("Open Calculator and", "Open Calculator and add")
    await app.finish("Open Calculator and add 129312 plus 1231 no 1232")
    await app.backend.says(LiveEvent("heard", text=SUM), quoted(evidence), LiveEvent("turn_done"))
    await asyncio.sleep(0.02)
    assert [e.fields["text"] for e in app.of("voice_request")] == [SUM] and app.session._running()
    await app.session.close()


@pytest.mark.parametrize(("local", "heard", "evidence"), [
    ("OPEN CALCULATOR AND ADD 129312 PLUS 1231", "Open Calculator, and add 129321 plus 1231.", "add 129321 plus 1231"),
    ("SET THE PRICE TO TWELVE FIFTY", "Set the price to 1250.", "set the price to 12.50"),
    ("SET THE PRICE TO TWELVE FIFTY", "Set the price to 12.50.", "set the price to 1250"),
    ("SET IT TO FIVE HUNDRED", "Set it to 500.", "set it to -500")])
async def test_two_hearings_or_a_quote_with_different_numbers_start_nothing(local, heard, evidence):
    app = await voice_app()
    await app.say("Set the price", "Set the price to")
    await app.finish(local)
    await app.backend.says(LiveEvent("heard", text=heard), quoted(evidence), LiveEvent("turn_done"))
    await asyncio.sleep(0.02)
    assert not app.of("voice_request") and not app.session._running()
    await app.session.close()


async def test_a_sentence_for_somebody_else_starts_nothing():
    app = await voice_app()
    await app.say("Mum I will", "Mum I will call you")
    await app.finish("Mum I will call you back")
    await app.backend.says(LiveEvent("heard", text="Mum, I will call you back."), LiveEvent("turn_done"))
    await asyncio.sleep(0.02)
    assert not app.of("voice_request") and not app.session._running() and app.live.on
    await app.session.close()


async def test_a_sentence_said_while_a_task_runs_holds_it():
    app = await voice_app()
    await app.start()
    await app.say("Open Calculator and add")
    assert not app.of("voice_request") and app.session._arbiter.holder == "voice_soft"
    await app.session.close()


class SlowApp(VoiceApp):
    """An overlay that takes a moment to start what voice asks for."""

    async def send(self, kind, **fields):
        if kind == "start":
            await asyncio.sleep(0.15)
        await super().send(kind, **fields)


@pytest.mark.parametrize("kind", [VoiceApp, SlowApp])
async def test_a_request_said_right_after_words_for_somebody_else_starts(kind):
    app = kind()
    await app.voice_on()
    for words in ("Mum I will call you back", "Open Mail"):
        await app.say(words)
        await app.finish(words)
    await app.backend.says(LiveEvent("heard", text="Mum, I will call you back."), LiveEvent("turn_done"))
    await app.backend.says(LiveEvent("heard", text="Open Mail."), call("start_task", text="x"), LiveEvent("turn_done"))
    await asyncio.gather(*app.tasks)
    await asyncio.sleep(0.02)
    assert [e.fields["text"] for e in app.of("voice_request")] == ["Open Mail."]
    assert app.session._running() and not app.live._queued
    await app.session.close()


@pytest.mark.parametrize("answer", ["红色的保存", "红色的保存按钮"])
@pytest.mark.parametrize("before", [(), ("Mum I will call you", "after lunch okay then")])
async def test_the_answer_to_which_one_goes_on_with_the_request_that_was_asked_about(before, answer):
    app = await voice_app()
    for words in before:  # sentence and task numbers part ways
        await app.say(words)
        await app.finish(words)
        await app.backend.says(LiveEvent("heard", text=words), LiveEvent("turn_done"))
    if before:
        await app.say("嗯")
        await app.live.speech_cancel()
    await app.say("点那个按钮")
    await app.finish("点那个按钮")
    await app.backend.says(LiveEvent("heard", text="点那个按钮"), ear("request", "点那个按钮", needs_which=True), LiveEvent("turn_done"),
                           LiveEvent("turn_done"))
    await asyncio.sleep(0.02)
    assert not app.session._running()
    await app.say(answer[:2])
    await app.finish(answer)
    await app.backend.says(LiveEvent("heard", text=answer), call("start_task", text=answer), LiveEvent("turn_done"))
    await asyncio.sleep(0.02)
    assert app.of("voice_request")[-1].fields["text"] == "点那个按钮，" + answer
    await app.session.close()


@pytest.mark.parametrize("next_words", ["Mum I will call you", "and add five and six"])
@pytest.mark.parametrize("answered", ["while they speak", "after the next sentence"])
async def test_a_request_runs_first_when_the_person_goes_on_before_its_reply(next_words, answered):
    app = await voice_app()
    await app.say("Open Mail")
    await app.finish("Open Mail")
    await app.live.speech_start()
    reply = [call("start_task", text="x"), LiveEvent("turn_done")]
    app.live._pending[0].heard.append("Open Mail please.")
    if answered == "while they speak":
        await app.backend.says(*reply)
    await app.say_more(next_words)
    await app.finish(next_words)
    if answered != "while they speak":
        await app.backend.says(*reply)
    nothing = next_words.startswith("Mum")
    await app.backend.says(LiveEvent("heard", text=next_words), *([] if nothing else [call("start_task", text="x")]),
                           LiveEvent("turn_done"))
    await asyncio.sleep(0.02)
    asked = [e.fields["text"] for e in (*app.of("voice_request"), *app.of("voice_steer"))]
    assert asked[0] == "Open Mail please." and app.session._running()
    assert app.live._queued == ([] if nothing else [next_words])
    await app.session.close()
