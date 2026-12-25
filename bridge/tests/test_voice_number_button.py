"""A number read back, with a page that shows a button for it: the question stays until the person answers it, says
another thing, or its time is over, and a press does what a spoken yes or no does."""

import asyncio

import pytest

from openskydive_bridge import live_voice
from openskydive_bridge.arbiter import pause_button
from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import TOO_QUIET_EN, TOO_QUIET_ZH
from openskydive_bridge.voice_numbers import is_no, read_back

from .test_live_voice import SLOW, App, Steerable, call, ear
from .test_live_voice_answer import FakeQwen, asking
from .test_live_voice_answer import ear as allows
from .test_live_voice_clarify import Responds
from .test_live_voice_numbers import PAY, once
from .test_voice_number_yes import alert, hands, holder, says
from .test_voice_undelivered import Refusing

NOT_SENT = f"Not sent: \u201c{PAY}\u201d."


def shown(app):
    return app.of("voice_number")[-1].fields


def is_open(app):
    return shown(app)["id"] != ""


def waits(app):
    """The question is on screen, and says what to do."""
    return is_open(app) and shown(app)["question"] == read_back(PAY) and shown(app)["note"].code == "voiceSaid.numberWaits"


async def press(app, yes, id=None):
    await app.send("voice_number_answer", id=shown(app)["id"] if id is None else id, yes=yes)
    await asyncio.sleep(0.02)


async def asks(app, words=PAY, name="steer"):
    await app.speak()
    await app.backend.says(once(words), call(name, text=words), LiveEvent("turn_done"), LiveEvent("turn_done"))


async def asked(agent=None):
    agent = agent or Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW)
    app = App(agent, backend=Responds)
    await app.voice_on(ui=["voice_number"])
    await app.start()
    await asks(app)
    return app, agent


async def asked_with_nothing_running():
    app = App(backend=Responds)
    await app.voice_on(ui=["voice_number"])
    await asks(app, name="start_task")
    return app


def requests(app):
    return [e.fields["text"] for e in app.of("voice_request")]


# --- the buttons -----------------------------------------------------------------------------------------------
async def test_the_question_is_shown_with_its_buttons_and_yes_sends_the_number_once():
    app, agent = await asked()
    assert is_open(app) and shown(app)["question"] == read_back(PAY) and shown(app)["note"] == ""
    assert not app.of("voice_alert")
    first = shown(app)["id"]
    await press(app, True)
    assert len(agent.steered) == 1 and agent.steered[0].endswith(PAY) and holder(app) is None and not is_open(app)
    assert not app.of("voice_alert") and app.live._pressed.exception() is None
    await press(app, True, first)
    assert len(agent.steered) == 1
    await app.session.close()


async def test_no_sends_nothing_and_continue_goes_on_without_it():
    app, agent = await asked()
    await press(app, False)
    assert agent.steered == [] and not is_open(app) and holder(app) == "voice"
    assert alert(app) == f"{NOT_SENT} Paused: say continue, or press Resume"
    await says(app, "continue", "continue", ear("resume", "continue"))
    assert holder(app) is None and agent.steered == []
    await app.session.close()


@pytest.mark.parametrize("yes", [True, False])
async def test_with_nothing_running_a_press_starts_the_request_or_drops_it(yes):
    app = await asked_with_nothing_running()
    await press(app, yes)
    assert requests(app) == ([PAY] if yes else []) and not is_open(app)
    assert yes or alert(app) == NOT_SENT
    await app.session.close()


async def test_a_press_after_a_spoken_yes_and_a_spoken_yes_after_a_press_send_it_once():
    app = await asked_with_nothing_running()
    question = shown(app)["id"]
    await says(app, "yes", "yes")
    await press(app, True, question)
    assert requests(app) == [PAY] and not is_open(app) and not app.of("voice_alert")
    await app.session.close()

    app, agent = await asked()
    await app.live.speech_start()  # the yes is being said as the button is pressed
    await press(app, True)
    await app.live.speech_end()
    await app.backend.says(LiveEvent("heard", text="yes"), call("steer", text="yes"), LiveEvent("turn_done"))
    await asyncio.sleep(0.02)
    assert len(agent.steered) == 1
    await app.session.close()


async def test_words_other_than_a_yes_said_during_the_press_still_count():
    app, agent = await asked()
    await app.live.speech_start()
    await press(app, True)
    assert holder(app) == "voice_soft"  # someone speaks: the task waits for the end of it
    await app.live.speech_end()
    await app.backend.says(LiveEvent("heard", text="use the blue one"), call("steer", text="use the blue one"), LiveEvent("turn_done"))
    await asyncio.sleep(0.02)
    assert len(agent.steered) == 2 and agent.steered[1].endswith("use the blue one") and holder(app) is None
    await app.session.close()


async def test_a_press_ends_the_pause_of_the_hand_that_reached_for_it():
    app, agent = await asked()
    hands(app)
    await press(app, True)
    assert len(agent.steered) == 1 and holder(app) is None
    await app.session.close()


async def test_a_press_leaves_a_task_paused_that_the_pause_button_holds():
    app, agent = await asked()
    app.session._arbiter.signal(pause_button("Paused"), running=True)
    await press(app, True)
    assert len(agent.steered) == 1 and holder(app) not in (None, "voice")
    await app.session.close()


async def test_a_press_leaves_a_task_paused_that_was_paused_before_the_question():
    app = App(agent := Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW), backend=Responds)
    await app.voice_on(ui=["voice_number"])
    await app.start()
    hands(app)
    await asks(app)
    await press(app, True)
    assert len(agent.steered) == 1 and holder(app) == "user_input"
    await app.session.close()


async def test_a_change_the_task_does_not_take_is_told():
    app, _ = await asked(Refusing([("Reading", "app.read()")] * 3, step_delay=SLOW))
    await press(app, True)
    assert alert(app).startswith(NOT_SENT) and holder(app) == "voice" and not is_open(app)
    await app.session.close()


@pytest.mark.parametrize("id", ["", "n999", "c1"])
async def test_a_press_for_another_question_does_nothing(id):
    app, agent = await asked()
    await press(app, True, id)
    assert agent.steered == [] and is_open(app)
    await app.session.close()


async def test_a_press_with_no_voice_does_nothing():
    app = App(with_voice=False)
    await app.send("voice_number_answer", id="n1", yes=True)
    assert app.events == []


# --- answers the app cannot place ---------------------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["ack", "resume", "unclear", "chat", "question", "answer", None])
@pytest.mark.parametrize("words", ["Evet.", "Так.", "嗯嗯", "continue", "نعم"])
async def test_an_answer_with_no_place_keeps_the_question_and_says_what_to_do(kind, words):
    app, agent = await asked()
    await says(app, words, "", *([ear(kind, words)] if kind else []))
    assert agent.steered == [] and holder(app) == "voice" and waits(app)
    told = [e.fields["text"].code for e in app.of("voice_alert")]
    assert "voiceSaid.undeliveredWords" not in told or kind in ("resume", "answer")
    await press(app, True)
    assert len(agent.steered) == 1 and holder(app) is None
    await app.session.close()


@pytest.mark.parametrize("kind", ["ack", "resume", "unclear", "chat", None])
async def test_with_nothing_running_it_is_the_same(kind):
    app = await asked_with_nothing_running()
    await says(app, "Evet.", "", *([ear(kind, "Evet.")] if kind else []))
    assert requests(app) == [] and waits(app)
    assert kind == "unclear" or not app.of("voice_alert")  # the question says what to do, and nothing else is asked for
    await press(app, True)
    assert requests(app) == [PAY]
    await app.session.close()


async def test_after_other_words_only_the_button_says_yes():
    app, agent = await asked()
    await says(app, "what is the weather", "", ear("question", "what is the weather"))
    await says(app, "yes", "yes", ear("ack", "yes"))  # it may answer what the voice said in between
    assert agent.steered == [] and waits(app)
    await app.session.close()


async def test_a_noise_and_a_quiet_yes_change_nothing_about_the_question():
    app, agent = await asked()
    await app.speak()
    await app.backend.says(LiveEvent("progress", text="no_speech"), LiveEvent("turn_done"))
    await says(app, "yes", "yes", ear("ack", "yes"), loud=False)
    assert is_open(app) and shown(app)["note"] == "" and alert(app) == TOO_QUIET_EN
    await says(app, "yes", "yes")
    assert len(agent.steered) == 1
    await app.session.close()


async def test_a_yes_after_your_hands_paused_the_task_asks_for_the_button():
    app, agent = await asked()
    hands(app)
    await says(app, "yes", "yes", ear("ack", "yes"))
    assert agent.steered == [] and holder(app) == "user_input" and waits(app)
    await app.session.close()


async def beside_a_card(answers=True):
    class Speaks(FakeQwen, Responds):
        pass

    app = await asking(answers, ui=["voice_number"])
    app.live.providers = {"qwen": lambda: app.backends.append(Speaks()) or app.backends[-1]}
    await asks(app)
    assert is_open(app) and app.session._confirmations.waiting
    return app


async def test_a_yes_said_beside_a_steps_question_is_for_neither_and_a_second_one_is_for_the_step():
    app = await beside_a_card()
    await app.speak("yes")
    await app.backend.says(allows(True, "yes"), LiveEvent("turn_done"))
    assert not app.of("voice_answer") and not app.of("voice_steer") and waits(app)
    assert alert(app).code == "voiceSaid.numberWaits"  # the bar shows the step's question, and this under it
    await app.speak("yes")
    await app.backend.says(allows(True, "yes"), LiveEvent("turn_done"))
    assert [e.fields["allow"] for e in app.of("voice_answer")] == [True] and not app.of("voice_steer") and is_open(app)
    await app.session.close()


async def test_with_approving_by_voice_off_a_yes_beside_a_steps_question_sends_no_number():
    app = await beside_a_card(answers=False)
    await app.speak("yes")
    await app.backend.says(allows(True, "yes"), LiveEvent("turn_done"))
    assert not app.of("voice_answer") and not app.of("voice_steer") and waits(app)
    await app.session.close()


async def test_a_press_for_the_number_allows_no_step():
    app = await beside_a_card()
    await press(app, True)
    assert not app.of("voice_answer") and [e.fields["text"] for e in app.of("voice_steer")] == [PAY]
    await app.session.close()


# --- what ends the question ------------------------------------------------------------------------------------
@pytest.mark.parametrize("words", ["no", "No, thanks.", "不要", "nein", "нет", "いいえ", "아니요", "stop"])
async def test_a_no_or_a_stop_ends_it_and_says_so(words):
    app, agent = await asked()
    await says(app, words, "", ear("chat", words))
    assert agent.steered == [] and not is_open(app) and alert(app).startswith(NOT_SENT)
    await app.session.close()


@pytest.mark.parametrize("more", [{"kind": "cancel_queued"}, {"kind": "answer", "answer": "deny"}])
async def test_a_no_that_only_the_model_knows_ends_it(more):
    app, agent = await asked()
    await says(app, "Hayır.", "", ear(more["kind"], "Hayır.", **{k: v for k, v in more.items() if k != "kind"}))
    assert agent.steered == [] and not is_open(app) and alert(app).startswith(NOT_SENT)
    await app.session.close()


async def test_another_request_or_change_goes_alone():
    app, agent = await asked()
    await says(app, "use the blue one", "", ear("change", "use the blue one"))
    assert len(agent.steered) == 1 and PAY not in agent.steered[0] and not is_open(app) and alert(app).startswith(NOT_SENT)
    await app.session.close()

    app = await asked_with_nothing_running()
    await says(app, "open notes", "", ear("request", "open notes"))
    assert requests(app) == ["open notes"] and not is_open(app) and alert(app) == NOT_SENT
    await app.session.close()


async def test_a_second_number_is_a_new_question_and_the_first_press_is_not_for_it():
    app, agent = await asked()
    first = shown(app)["id"]
    await asks(app, "no, 1900")
    assert is_open(app) and shown(app)["id"] != first and "1900" in shown(app)["question"] and not app.of("voice_alert")
    await press(app, True, first)
    assert agent.steered == []
    await press(app, True)
    assert len(agent.steered) == 1 and agent.steered[0].endswith(f"{PAY}, no, 1900") and holder(app) is None
    await app.session.close()


async def test_a_correction_that_did_not_get_through_drops_the_first_number():
    app, agent = await asked()
    await says(app, "no, 1900", "", ear("unclear", "no, 1900"))
    assert agent.steered == [] and not is_open(app) and alert(app).startswith(NOT_SENT)
    await app.session.close()


async def test_a_correction_that_got_through_takes_the_question_away():
    app, agent = await asked()
    await says(app, "no, 1900", "", ear("change", "no, 1900"))
    assert len(agent.steered) == 1 and not is_open(app) and not app.of("voice_alert")
    await app.session.close()


async def test_resume_and_a_stopped_task_end_it():
    for command in ("resume", "stop"):
        app, agent = await asked()
        question = shown(app)["id"]
        await app.send(command, task="t1")
        assert not is_open(app) and alert(app) == NOT_SENT
        await press(app, True, question)
        assert agent.steered == []
        await app.session.close()


async def test_a_task_that_begins_meanwhile_ends_it():
    app = await asked_with_nothing_running()
    await app.start()
    assert not is_open(app) and alert(app) == NOT_SENT and requests(app) == []
    await app.session.close()


async def test_voice_switched_off_ends_it():
    app, agent = await asked()
    question = shown(app)["id"]
    await app.send("set_live_voice", on=False, why="switch")
    assert not is_open(app) and alert(app) == NOT_SENT
    await press(app, True, question)
    assert agent.steered == []
    await app.session.close()


async def test_a_lost_connection_keeps_it():
    app, agent = await asked()
    await app.live._close()
    assert is_open(app)
    await press(app, True)
    assert len(agent.steered) == 1
    await app.session.close()


async def test_a_sentence_that_was_replaced_leaves_only_the_button():
    app, agent = await asked()
    await app.live.speech_start()
    await app.live.speech_end()
    await app.live.speech_start()
    await app.live.speech_end()
    app.live._end_spoken_over(app.live._pending.popleft(), LiveEvent("turn_done", reason=live_voice.REPLACED))
    assert waits(app)
    await app.session.close()


async def test_it_ends_after_its_time_and_says_so(monkeypatch):
    monkeypatch.setattr(live_voice, "NUMBER_WAITS_S", 0.05)
    app, agent = await asked()
    await says(app, "Evet.", "", ear("ack", "Evet."))
    await asyncio.sleep(0.1)
    assert agent.steered == [] and not is_open(app) and holder(app) == "voice" and alert(app).startswith(NOT_SENT)
    await app.session.close()


async def test_an_answered_question_does_not_end_the_next_one(monkeypatch):
    monkeypatch.setattr(live_voice, "NUMBER_WAITS_S", 0.2)
    app, _ = await asked()
    await asyncio.sleep(0.12)
    await asks(app, "no, 1900")
    await asyncio.sleep(0.12)
    assert is_open(app)
    await app.session.close()


# --- pages without the button -------------------------------------------------------------------------------------
async def test_a_page_that_does_not_show_it_gets_todays_notice():
    app = App(Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW), backend=Responds)
    await app.voice_on(ui=["confirm_picture"])
    await app.start()
    await asks(app)
    assert not app.of("voice_number") and alert(app) == read_back(PAY)
    told = len(app.of("voice_alert"))
    await says(app, "Evet.", "", ear("ack", "Evet."))
    await says(app, "yes", "yes", ear("ack", "yes"))
    assert not app.of("voice_number") and len(app.of("voice_alert")) == told
    await app.session.close()


async def test_a_page_that_does_not_show_it_is_told_to_say_a_lost_answer_again():
    app = App(backend=Responds)
    await app.voice_on()
    await asks(app, name="start_task")
    await says(app, "Evet.", "")
    assert alert(app).code == "voiceSaid.sayAgain"
    await app.session.close()


# --- the language of "too quiet" -------------------------------------------------------------------------------------
@pytest.mark.parametrize("words, why", [("はい", TOO_QUIET_EN), ("네", TOO_QUIET_EN), ("可以", TOO_QUIET_ZH), ("Да.", TOO_QUIET_EN)])
async def test_too_quiet_is_said_in_chinese_to_chinese_only(words, why):
    app, _ = await asked()
    await says(app, words, "", ear("ack", words), loud=False)
    assert str(alert(app)) == str(why)
    await app.session.close()


@pytest.mark.parametrize("words", ["no", "No.", "NO!", "no thanks", "nope", "不", "不要", "不用了", "nein", "non", "não", "нет", "ні", "いいえ", "아니요"])
def test_a_whole_no_is_one(words):
    assert is_no(words)


@pytest.mark.parametrize("words", ["", "no?", "no 1900", "yes", "no problem", "not sure", "不错", "да", "no, the blue one", "🙂"])
def test_anything_more_is_no_plain_no(words):
    assert not is_no(words)
