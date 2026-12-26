"""A number read back, with a page that shows a button for it: the question stays until the person answers it, says
another thing, or its time is over, and a press does what a spoken yes or no does."""

import asyncio

import pytest

from openskydive_bridge import live_voice
from openskydive_bridge.arbiter import pause_button
from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import AS_ONE_EN, TOO_QUIET_EN, TOO_QUIET_ZH
from openskydive_bridge.voice_numbers import ask_both, is_no, read_back

from .test_live_voice import SLOW, App, Steerable, call, ear
from .test_live_voice_answer import FakeQwen, asking
from .test_live_voice_answer import ear as allows
from .test_live_voice_clarify import Responds
from .test_live_voice_numbers import PAY, once
from .test_local_words import FakeSpotter
from .test_voice_number_yes import alert, hands, holder, says
from .test_voice_undelivered import Refusing
from .test_voice_whole_transcript import LOUD

CORRECTED = AS_ONE_EN.format(words=f"{PAY}, no, 1900")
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
    if yes and app.live._pressed is not None:
        await asyncio.wait({app.live._pressed}, timeout=2)  # 20 ms alone is now and then too short for it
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


def hand_moves(app, ago):
    """Your hand pauses the task, as the session does it, ``ago`` seconds before now."""
    now = app.live._clock
    app.live._clock = lambda: now() - ago
    assert app.session._pause_for_hands("pointer_motion") and holder(app) == "user_input"
    app.live._clock = now


@pytest.mark.parametrize("ago, goes_on", [(0.0, True), (1.9, True), (2.1, False), (60.0, False)])
async def test_a_press_ends_only_the_pause_of_the_hand_that_just_reached_for_it(ago, goes_on):
    app, agent = await asked()
    hand_moves(app, ago)
    await press(app, True)
    assert len(agent.steered) == 1 and not is_open(app) and holder(app) == (None if goes_on else "user_input")
    assert [e.type for e in app.events if e.type in ("paused", "resumed")][-1] == ("resumed" if goes_on else "paused")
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
    await stays_paused(app, PAY)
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
    # What the model could not place may have been a change: the number goes, and the task waits for it.
    lost = kind in ("unclear", None)
    assert len(agent.steered) == 1 and holder(app) == ("voice" if lost else None)
    assert not lost or words in alert(app)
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


async def test_a_yes_said_beside_a_steps_question_is_for_neither_however_often():
    app = await beside_a_card()
    await app.speak("yes")
    await app.backend.says(allows(True, "yes"), LiveEvent("turn_done"))
    assert not app.of("voice_answer") and not app.of("voice_steer") and waits(app)
    assert alert(app).code == "voiceSaid.twoQuestions"
    await app.speak("yes")
    await app.backend.says(allows(True, "yes"), LiveEvent("turn_done"))
    assert not app.of("voice_answer") and not app.of("voice_steer") and is_open(app)
    app.live.answer_number(shown(app)["id"], False)  # only the step waits now
    await app.speak("yes")
    await app.backend.says(allows(True, "yes"), LiveEvent("turn_done"))
    assert [e.fields["allow"] for e in app.of("voice_answer")] == [True] and not app.of("voice_steer")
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


async def test_a_change_with_no_number_is_not_sent_and_another_request_goes_alone():
    app, agent = await asked()
    await says(app, "use the blue one", "", ear("change", "use the blue one"))
    assert agent.steered == [] and not is_open(app)
    assert alert(app) == f"Not sent: \u201c{PAY}, use the blue one\u201d. Say the whole request again"
    await stays_paused(app, PAY, "use the blue one")  # the change is not lost in silence
    await says(app, "use the blue one", "", ear("change", "use the blue one"))
    assert len(agent.steered) == 1 and agent.steered[0].endswith("use the blue one") and PAY not in agent.steered[0]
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
    assert len(agent.steered) == 1 and agent.steered[0].endswith(CORRECTED) and holder(app) is None
    await app.session.close()


async def test_a_correction_that_did_not_get_through_drops_the_first_number():
    app, agent = await asked()
    await says(app, "no, 1900", "", ear("unclear", "no, 1900"))
    assert agent.steered == [] and not is_open(app) and alert(app).startswith(NOT_SENT)
    await app.session.close()


async def test_a_correction_is_a_question_of_its_own_and_a_press_answers_it():
    app, agent = await asked()
    await says(app, "no, 1900", "", ear("change", "no, 1900"))
    assert agent.steered == [] and shown(app)["question"] == ask_both(f"{PAY}, no, 1900", False) and not app.of("voice_alert")
    await press(app, True)
    assert len(agent.steered) == 1 and not is_open(app)
    await app.session.close()


async def test_a_correction_after_other_words_is_asked_about_and_waits_for_continue():
    app, agent = await asked()
    await says(app, "what is the weather", "", ear("chat", "what is the weather"))
    await says(app, "no, 1900", "", ear("change", "no, 1900"))
    assert agent.steered == [] and is_open(app)
    await app.backend.says(LiveEvent("turn_done"))  # the question, said aloud
    await says(app, "yes", "yes")
    assert agent.steered[0].endswith(CORRECTED) and holder(app) == "voice" and not is_open(app)
    await says(app, "continue", "continue", ear("resume", "continue"))
    assert holder(app) is None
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


# --- a change that did not get through, around the question ---
CHANGE = "use the blue one instead"


async def with_a_lost_change(agent=None):
    """A change that the model could not place pauses the task; then a number is asked about."""
    agent = agent or Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW)
    app = App(agent, backend=Responds)
    await app.voice_on(ui=["voice_number"])
    await app.start()
    await says(app, CHANGE, "", ear("unclear", CHANGE))
    assert holder(app) == "voice" and CHANGE in alert(app)
    await asks(app)
    return app, agent


async def stays_paused(app, *lost):
    """"continue" alone does not go on, the bar has said which words were lost, and Resume still goes on."""
    told = alert(app)
    await says(app, "continue", "continue", ear("resume", "continue"))
    assert app.session._arbiter.paused
    assert all(words in told for words in lost) and "say continue" not in told
    await app.send("resume", task="t1")
    assert not app.session._arbiter.paused


@pytest.mark.parametrize("kind", ["unclear", None, "chat", "ack", "resume"])
async def test_a_correction_that_was_lost_keeps_the_task_paused(kind):
    app, agent = await asked()
    await says(app, "no, 1900", "", *([ear(kind, "no, 1900")] if kind else []))
    assert agent.steered == [] and not is_open(app)
    await stays_paused(app, PAY, "no, 1900")
    await app.session.close()


async def test_a_correction_too_quiet_to_act_on_keeps_the_task_paused():
    app, agent = await asked()
    await says(app, "no, 1900", "", ear("unclear", "no, 1900"), loud=False)
    await stays_paused(app, PAY, "no, 1900")
    await app.session.close()


@pytest.mark.parametrize("no", ["no", "stop"])
@pytest.mark.parametrize("kind", ["chat", None])
async def test_a_spoken_no_or_stop_settles_no_earlier_change(no, kind):
    app, _ = await with_a_lost_change()
    await says(app, no, "", *([ear(kind, no)] if kind else []))
    assert not is_open(app)
    await stays_paused(app, PAY, CHANGE)
    await app.session.close()


async def test_a_change_that_was_refused_at_the_question_is_lost_also_with_a_hold_in_it():
    app, _ = await asked()
    await says(app, "wait, the blue one", "", ear("change", "use the green one"))
    await press(app, False) if is_open(app) else None
    await stays_paused(app, PAY)
    await app.session.close()


async def test_a_never_mind_settles_no_earlier_change():
    app, _ = await with_a_lost_change()
    await says(app, "never mind", "", ear("cancel_queued", "never mind"))
    await stays_paused(app, PAY, CHANGE)
    await app.session.close()


async def test_the_time_limit_settles_no_earlier_change(monkeypatch):
    monkeypatch.setattr(live_voice, "NUMBER_WAITS_S", 0.05)
    app, _ = await with_a_lost_change()
    await asyncio.sleep(0.1)
    assert not is_open(app)
    await stays_paused(app, PAY, CHANGE)
    await app.session.close()


async def test_a_press_on_no_settles_no_earlier_change():
    app, _ = await with_a_lost_change()
    await press(app, False)
    await stays_paused(app, PAY, CHANGE)
    await app.session.close()


async def test_a_new_request_settles_no_earlier_change():
    app, _ = await with_a_lost_change()
    await says(app, "open notes", "", ear("request", "open notes"))
    assert app.live._queued == ["open notes"] and not is_open(app)
    await stays_paused(app, PAY, CHANGE)
    await app.session.close()


async def test_a_change_the_task_takes_settles_what_was_lost_before_it():
    app, agent = await with_a_lost_change()
    await says(app, "no", "", ear("chat", "no"))
    await says(app, "use the red one", "", ear("change", "use the red one"))
    assert len(agent.steered) == 1 and not is_open(app)
    await says(app, "continue", "continue", ear("resume", "continue"))
    assert not app.session._arbiter.paused
    await app.session.close()


@pytest.mark.parametrize("end", ["no", "press"])
async def test_two_numbers_settle_no_earlier_change_and_both_go(end):
    app, agent = await with_a_lost_change()
    await asks(app, "no, 1900")
    await (press(app, False) if end == "press" else says(app, "no", "", ear("chat", "no")))
    assert agent.steered == []
    await stays_paused(app, "1900", CHANGE)
    await app.session.close()

    app, agent = await asked()
    await asks(app, "no, 1900")
    await press(app, False)
    await says(app, "continue", "continue", ear("resume", "continue"))
    assert not app.session._arbiter.paused and agent.steered == []
    await app.session.close()


async def test_voice_off_and_on_again_settles_no_earlier_change():
    app, _ = await with_a_lost_change()
    await app.send("set_live_voice", on=False, why="switch")
    assert alert(app) == NOT_SENT and app.session._arbiter.paused
    assert [turn.heard for turn in app.live._unsettled] == [[CHANGE]]
    await app.session.close()


async def test_the_end_of_the_task_settles_everything():
    app, _ = await with_a_lost_change()
    await app.send("stop", task="t1")
    assert not is_open(app) and alert(app) == NOT_SENT
    await app.send("start", task="t2", text="Export it again", mode="act")
    await asyncio.sleep(0.02)
    assert app.live._unsettled == [] and not app.session._arbiter.paused
    await app.session.close()


@pytest.mark.parametrize("words", [CHANGE, "no, 1900"])
async def test_a_change_lost_after_the_question_ended_keeps_the_task_paused(words):
    app, _ = await asked()
    await press(app, False)
    await says(app, words, "", ear("unclear", words))
    await stays_paused(app, words)
    await app.session.close()


async def test_a_number_nobody_took_in_your_hands_pause_is_lost_though_it_is_short():
    app = App(Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW), backend=Responds)
    await app.voice_on(ui=["voice_number"])
    await app.start()
    hands(app)
    await says(app, "no, 1900", "")
    await asks(app)
    await says(app, "no", "", ear("chat", "no"))
    await says(app, "continue", "continue", ear("resume", "continue"))
    assert holder(app) == "user_input"
    await app.session.close()


@pytest.mark.parametrize("words, loud, lost", [
    ("hmm", True, False), ("make it blue please", True, False), ("make it blue now please", True, True),
    ("make it blue now please", False, False), ("", True, True)])
async def test_a_few_or_faint_words_with_no_call_are_no_loss_in_your_hands_pause(words, loud, lost):
    app = App(Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW), backend=Responds)
    await app.voice_on(ui=["voice_number"])
    await app.start()
    hands(app)
    await says(app, words, "", loud=loud, seconds=1.2)
    await app.backend.says(LiveEvent("turn_done"))
    await says(app, "continue", "continue", ear("resume", "continue"))
    assert holder(app) == ("user_input" if lost else None)
    await app.session.close()


@pytest.mark.parametrize("words, lost", [("mm hmm", False), ("嗯嗯", False), ("yes", False), ("no, 1900", True), (CHANGE, True)])
@pytest.mark.parametrize("ui", [["voice_number"], []])
async def test_a_hum_that_the_model_cannot_place_is_no_loss_in_a_pause_by_voice(ui, words, lost):
    app = App(Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW), backend=Responds)
    await app.voice_on(ui=ui)
    await app.start()
    await says(app, "stop", "stop", ear("pause", "stop"))
    await says(app, words, "", ear("unclear", words))
    await says(app, "continue", "continue", ear("resume", "continue"))
    assert holder(app) == ("voice" if lost else None)
    await app.session.close()


@pytest.mark.parametrize("kind", ["change", "request"])
@pytest.mark.parametrize("words", ["嗯嗯", "halt", "mm hmm"])
async def test_a_short_sound_taken_for_a_change_sends_nothing_and_keeps_the_question(words, kind):
    app, agent = await asked()
    await says(app, words, "", ear(kind, words), seconds=0.4)
    assert agent.steered == [] and app.live._queued == [] and holder(app) == "voice" and waits(app)
    await press(app, True)
    assert len(agent.steered) == 1 and agent.steered[0].endswith(PAY)
    await app.session.close()


@pytest.mark.parametrize("words, seconds, taken", [("use the blue one please", 1.2, True), ("嗯嗯", 0.4, False)])
async def test_a_change_is_measured_by_all_of_its_speech_also_when_it_went_to_the_model_early(words, seconds, taken):
    app, agent = await asked()
    app.live._spotter = FakeSpotter("")
    await app.live.speech_start()
    for frame in range(1, round(seconds * 50) + 1):
        await app.live.audio(LOUD, speech_s=frame / 50)
        if frame == 10:
            await app.live._hand_over(app.live._turn)
    await app.live.speech_end()
    await app.backend.says(LiveEvent("heard", text=words), ear("change", words), LiveEvent("turn_done"))
    await asyncio.sleep(0.02)
    assert agent.steered == [] and is_open(app) != taken  # a change with no number: the question is over, or it was a hum
    await app.session.close()


async def test_with_nothing_running_a_short_sound_starts_nothing_either():
    app = await asked_with_nothing_running()
    await says(app, "嗯嗯", "", ear("request", "嗯嗯"), seconds=0.4)
    assert requests(app) == [] and waits(app)
    await app.session.close()


async def test_a_short_yes_no_or_number_still_answers_and_so_does_a_longer_change():
    for words, sent, still_open in (("yes", [PAY], False), ("no", [], False), ("1900", [], True), ("rot, bitte", [], False)):
        app, agent = await asked()
        await says(app, words, "", ear("change", words), seconds=0.6 if " " in words else 0.4)
        assert [said.endswith(want) for said, want in zip(agent.steered, sent, strict=True)] == [True] * len(sent)
        assert is_open(app) == still_open
        await app.session.close()


async def test_a_no_the_model_takes_for_a_change_is_not_sent_however_long_it_took():
    app, agent = await asked()
    await says(app, "no, thanks", "", ear("change", "no, thanks"), seconds=1.0)
    assert agent.steered == [] and not is_open(app) and alert(app).startswith(NOT_SENT)
    await app.session.close()


@pytest.mark.parametrize("words, kind", [("open notes", "request"), ("never mind", "cancel_queued")])
async def test_a_hum_from_before_the_question_is_over_once_the_person_moves_on(words, kind):
    app, _ = await asked()
    await app.send("resume", task="t1")
    await says(app, "mm hmm", "", ear("unclear", "mm hmm"))  # in a task that runs, it pauses
    await asks(app)
    await says(app, words, "", ear(kind, words))
    await says(app, "continue", "continue", ear("resume", "continue"))
    assert holder(app) is None
    await app.session.close()


async def test_the_bar_names_the_newest_of_two_lost_changes():
    app, _ = await with_a_lost_change()
    await says(app, "no, 1900", "", ear("unclear", "no, 1900"))
    assert "no, 1900" in alert(app) and CHANGE not in alert(app)
    await app.session.close()

    app, _ = await asked()
    for words in (CHANGE, "use the green one instead"):
        await says(app, words, "", ear("unclear", words))
    await press(app, True)
    assert "green" in alert(app) and CHANGE not in alert(app)
    await app.session.close()


async def test_a_hand_that_paused_exactly_two_seconds_ago_reached_for_the_button():
    app, agent = await asked()
    app.live._clock = lambda: 100.0
    hand_moves(app, 2.0)
    await press(app, True)
    assert holder(app) is None
    await app.session.close()


async def test_a_second_number_after_other_words_leaves_the_pause_when_it_is_confirmed():
    app, agent = await asked()
    await says(app, "Evet.", "", ear("ack", "Evet."))
    await asks(app, "no, 1900")
    await says(app, "yes", "yes")
    assert len(agent.steered) == 1 and holder(app) == "voice"
    await says(app, "continue", "continue", ear("resume", "continue"))
    assert holder(app) is None
    await app.session.close()


async def test_a_change_lost_after_the_question_outlasts_the_press_on_yes_too():
    app, agent = await asked()
    await says(app, CHANGE, "", ear("unclear", CHANGE))
    assert waits(app)
    await press(app, True)
    assert len(agent.steered) == 1 and holder(app) == "voice"
    await stays_paused(app, CHANGE)
    await app.session.close()


async def test_a_yes_settles_what_was_lost_before_it():
    app, agent = await with_a_lost_change()
    await says(app, "yes", "yes")
    assert len(agent.steered) == 1 and CHANGE not in agent.steered[0]
    await says(app, "continue", "continue", ear("resume", "continue"))
    assert not app.session._arbiter.paused
    await app.session.close()


# --- pages without the button -------------------------------------------------------------------------------------
async def test_a_page_that_does_not_show_it_gets_it_as_a_notice():
    app = App(Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW), backend=Responds)
    await app.voice_on(ui=["confirm_picture"])
    await app.start()
    await asks(app)
    assert not app.of("voice_number") and alert(app) == read_back(PAY)
    told = len(app.of("voice_alert"))
    await says(app, "Evet.", "", ear("ack", "Evet."))
    assert alert(app).startswith(NOT_SENT) and len(app.of("voice_alert")) == told + 1  # never given up in silence
    await says(app, "yes", "yes", ear("ack", "yes"))
    assert not app.of("voice_number") and len(app.of("voice_alert")) == told + 1
    await app.session.close()


async def test_a_page_that_does_not_show_it_is_told_to_say_a_lost_answer_again():
    app = App(backend=Responds)
    await app.voice_on()
    await asks(app, name="start_task")
    await says(app, "Evet.", "")
    assert [e.fields["text"].code for e in app.of("voice_alert")][-2:] == ["voiceSaid.sayAgain", "voiceSaid.notSent"]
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
