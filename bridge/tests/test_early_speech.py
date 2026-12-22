"""Acting while the person still speaks: what may run early, and how the rest of the sentence arrives."""

import asyncio

import pytest

from openskydive_bridge.early_speech import FINISHED, SPEAKING, NOT_YET, SpokenSoFar, runs_early
from openskydive_bridge.live_voice import enough_to_start


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 5))


@pytest.mark.parametrize(("title", "code"), [
    ("Open Calculator", 'app = computer.app("Calculator")\napp.read(view="both")'),
    ("List the apps", "print(computer.list_apps())"),
    ("Read the window", "app = computer.app(3)\napp.read()"),
    ("Scroll down", "app = computer.app(3)\napp.scroll(direction='down', pages=1)"),
    ("Open train times", "app = computer.app(3)\napp.click(12)\napp.read()"),
    ("Go to the inbox", "computer.app(3).click(4)"),
    ("打开火车时刻", "computer.app(3).click(4)"),
])
def test_opening_reading_and_scrolling_run_while_the_person_speaks(title, code):
    assert runs_early(title, code) is None


@pytest.mark.parametrize(("title", "code"), [
    ("Type the sum", 'computer.app("Calculator").type_text("129312")'),
    ("Press Return", 'computer.app("Calculator").press_key("Return")'),
    ("Select Berlin", "computer.app(3).click(9)"),
    ("Submit the form", "computer.app(3).click(9)"),
    ("Delete the draft", "computer.app(3).click(9)"),
    ("Open and send the mail", "computer.app(3).click(9)"),
    ("Open two things", "app = computer.app(3)\napp.click(4)\napp.click(5)"),
    ("Open it", "computer.click(4, 5)"),
    ("Open it", "computer.app(3).drag((1, 2), (3, 4))"),
    ("Open it", "f = computer.app(3).click\nf(4)"),
    ("Open it", "for n in range(9):\n    computer.app(3).click(n)"),
    ("Open it", "import os\nos.system('x')"),
    ("Open it", "not python ("),
])
def test_anything_else_waits_until_the_person_has_finished(title, code):
    assert runs_early(title, code) == NOT_YET


@pytest.mark.parametrize(("text", "is_enough"), [
    ("Open", False), ("Open Calculator", False), ("Open Calculator and", True), ("I need to", True),
    ("wait a moment", False), ("stop", False), ("", False), ("uh uh uh", False),
    ("打开", False), ("打开计算器", True), ("停一下", False), ("嗯嗯嗯嗯", False),
])
def test_a_task_starts_early_only_on_words_that_are_no_command_and_no_filler(text, is_enough):
    assert enough_to_start(text) is is_enough


def test_the_listener_gets_new_words_and_then_the_whole_sentence():
    async def go():
        speech = SpokenSoFar("Open Calculator and")
        waiting = asyncio.create_task(speech.more())
        await asyncio.sleep(0)
        assert not waiting.done()
        speech.hear("Open Calculator and calculate 5")
        first = await waiting
        last = asyncio.create_task(speech.more())
        await asyncio.sleep(0)
        taken = speech.finish("Open Calculator, and calculate 5 plus 6.")
        return first, await last, taken, speech.open

    first, last, taken, still_open = run(go())
    assert first == SPEAKING.format(words="Open Calculator and calculate 5")
    assert last == FINISHED.format(words="Open Calculator, and calculate 5 plus 6.")
    assert taken and not still_open


def test_words_that_came_while_the_model_was_thinking_are_given_at_once():
    async def go():
        speech = SpokenSoFar("Open Calculator and")
        speech.hear("Open Calculator and add")
        return await speech.more()

    assert "and add" in run(go())


def test_the_same_words_again_do_not_wake_the_listener():
    async def go():
        speech = SpokenSoFar("Open Calculator and")
        waiting = asyncio.create_task(speech.more())
        speech.hear("Open Calculator and")
        speech.hear("  open calculator AND ")
        await asyncio.sleep(0.01)
        done = waiting.done()
        waiting.cancel()
        return done

    assert run(go()) is False


def test_a_sentence_finished_with_nobody_listening_is_left_to_the_steering_queue():
    async def go():
        speech = SpokenSoFar("Open Calculator and")
        return speech.finish("Open Calculator, and add 5."), speech.open

    assert run(go()) == (False, False)


def test_nothing_is_heard_after_the_end():
    async def go():
        speech = SpokenSoFar("a b c")
        speech.finish("a b c d")
        speech.hear("something else entirely")
        return speech.words

    assert run(go()) == "a b c d"
