"""A spoken "continue" in a language that this computer's recognizer does not know goes by the cloud's transcript alone
(the user's decision, 2026-12-26). The local hearings are what the recognizer wrote for synthetic voices."""

import json
from pathlib import Path

import pytest

import openskydive_bridge
from openskydive_bridge.voice_decide import (DEFAULT, LOCAL_DIFFERS, PAUSE, QUIET, RELEASE, RESUME, UNFINISHED,
                                             Heard, State, decide)
from openskydive_bridge.voice_numbers import is_english_yes

from .test_voice_go_on import app_with, says
from .test_voice_resume import ear, holder

PAUSED = State(running=True, voice_paused=True, paused_at_start=True)
OTHER_LANGUAGES = [("Продолжай.", "BREDO JA"), ("Продолжить.", "BRADOLGE"), ("Weiter.", "VITA"), ("Continúa.", "CONTINU"),
                   ("再開して。", "SAY GUYS"), ("계속해.", "KISO"), ("استمر.", "STAMIR"), ("تابع.", "代"), ("Vai avanti.", "VAYAVANTI")]
GO_ON_PHRASES = [phrase for lists in json.loads(
    (Path(openskydive_bridge.__file__).parent / "spoken_go_on.json").read_text(encoding="utf-8")).values() for phrase in lists["go_on"]]


def go_on(cloud, local, kind="resume", **more):
    return Heard(kind=kind, evidence=cloud, transcript=cloud, local=local, **more)


@pytest.mark.parametrize("cloud, local", OTHER_LANGUAGES)
def test_a_continue_in_a_language_the_recognizer_does_not_know_goes_on(cloud, local):
    assert decide(go_on(cloud, local), PAUSED) == (RESUME, "")
    assert decide(go_on(cloud, local), State(running=True, hands_paused=True)) == (RESUME, "")
    assert decide(go_on(cloud, local), State(running=True)) == (RELEASE, "")


@pytest.mark.parametrize("cloud, local", [
    ("Continue.", "DON'T CONTINUE"), ("Continue.", "BREDO JA"), ("继续。", "不要继续"), ("继续", "BREDO JA"),
    ("Continue the task.", "DON'T CONTINUE THE TASK"), ("Keep working.", "NEVER KEEP WORKING"),  # English, not in the list
    *((cloud, noise) for noise in ("BREDO JA", "CAN'T WORK", "PLEASE JUST WAIT A MINUTE", "DISCONTINUE TASKS") for cloud in (
        "Keep working.", "Get back to work.", "Continue task.", "Resume now", "Move on.", "Do the rest.", "You can continue",
        "Let's go on", "继续用Excel", "继续 task", "Continuez the task.", "Weiter with it.")),
    *((cloud, "BREDO JA") for cloud in (  # English or Chinese with a name or a letter of another script in it
        "Continue with Отчёт.", "Continue Отчётность", "Keep working in Яндекс", "Keep working on カラオケ", "Resume 5 µm", "Continue Ω",
        "继续做カラオケ", "繼續做カラオケ", "Сontinue.", "Letʼs keep working", "慢々继续", "继续𠮷", "Ωmega continue",
        "接着做カラオケ", "接著做カラオケ", "X продолжай", "OK, continue Отчётность", "OK, 继续做カラオケ", "Okра continue")),
    ("继续用Excel", "先等等用EXCEL"), ("继续做PPT", "中断做PPT"), ("继续做PPT", "没继续做PPT")])
def test_a_continue_in_chinese_or_english_still_needs_both_hearings(cloud, local):
    assert decide(go_on(cloud, local), PAUSED) == (DEFAULT, LOCAL_DIFFERS)


@pytest.mark.parametrize("local", ["NO CONTINU", "NICHT WEITER MACHEN", "DON'T", "DON’T VITA", "NOT VITA", "NEVER VITA", "NEIN VITA", "STOP", "WAIT VITA", "HOLD ON",
                                   "停", "不要", "别", "VITA ONE TWO THREE",
                                   "CAN'T", "WON'T", "CANNOT", "DONT", "HALT", "HANG ON", "HOLD IT", "LATER", "QUIT", "ABORT", "CANCEL",
                                   "等等", "稍等", "还没", "住手", "中断", "终止", "結束", "结束", "算了", "VITA?",
                                   "先WAIT", "STOP一下", "CAN'T做", "NO做"])
def test_a_no_a_stop_or_clearly_more_heard_here_keeps_the_task_paused(local):
    assert decide(go_on("Weiter.", local), PAUSED) == (DEFAULT, LOCAL_DIFFERS)


@pytest.mark.parametrize("local", ["PLEASE JUST WAIT A MINUTE", "先停一下再说吧", "YOU SHOULD STOP THAT NOW"])
@pytest.mark.parametrize("cloud", ["Продолжай, пожалуйста, с этой задачей сейчас.", "Ja, bitte, mach weiter, jetzt, bitte."])
def test_a_stop_word_in_a_long_sentence_keeps_the_task_paused(cloud, local):
    assert decide(go_on(cloud, local), PAUSED) == (DEFAULT, LOCAL_DIFFERS)


@pytest.mark.parametrize("cloud, local", [("Doorgaan.", "DO CHAN"), ("Продолжай.", "DO JAR"), ("Продолжай.", "THANK YOU")])
def test_noise_with_a_word_that_only_stands_beside_a_no_goes_on(cloud, local):
    assert decide(go_on(cloud, local), PAUSED) == (RESUME, "")


def test_no_listed_go_on_is_in_the_english_yes_list():
    assert [phrase for phrase in GO_ON_PHRASES if is_english_yes(phrase)] == []


@pytest.mark.parametrize("phrase", GO_ON_PHRASES)
def test_every_listed_go_on_goes_on(phrase):
    assert decide(go_on(phrase.capitalize() + ".", "BREDO JA"), PAUSED) == (RESUME, "")


@pytest.mark.parametrize("cloud, local", OTHER_LANGUAGES)
def test_nothing_but_a_continue_goes_by_the_cloud_alone(cloud, local):
    card = State(running=True, card=True)
    assert decide(go_on(cloud, local, kind="answer", answer="allow"), card) == (DEFAULT, LOCAL_DIFFERS)
    assert decide(go_on(cloud, local, kind="answer", answer="deny"), card) == (DEFAULT, LOCAL_DIFFERS)
    assert decide(go_on(cloud, local, kind="stop"), PAUSED)[0] == PAUSE
    assert decide(go_on(cloud, local, kind="cancel_queued"), State(running=True, queued=True)) == (DEFAULT, LOCAL_DIFFERS)


@pytest.mark.parametrize("cloud", ["OK, продолжай.", "Okay, продолжай", "Ok, 계속해", "Продолжай в Excel.", "作業を続けて", "再開して", "продолжай", "جاري", "जारी रखो."])
def test_a_sentence_mostly_in_another_script_goes_on(cloud):
    assert decide(go_on(cloud, "BREDO JA"), PAUSED) == (RESUME, "")


@pytest.mark.parametrize("cloud", ["Продолжать?", "¿Continúo?"])
def test_a_question_does_not_go_on(cloud):
    assert decide(go_on(cloud, "BREDO JA"), PAUSED)[0] == DEFAULT


def test_the_other_reasons_not_to_go_on_stay():
    heard = go_on("Продолжай.", "BREDO JA")
    assert decide(heard, State(running=True, voice_paused=True, quiet=True)) == (DEFAULT, QUIET)
    assert decide(heard, State(running=True, voice_paused=True, unfinished=True)) == (DEFAULT, UNFINISHED)
    assert decide(heard, State(running=True, voice_paused=True, echo=True))[0] == DEFAULT
    assert decide(heard, State(running=True, other_paused=True))[0] == DEFAULT
    part = Heard(kind="resume", evidence="продолжай", transcript="Не продолжай.", local="NIPRE DOLZA")
    assert decide(part, PAUSED)[0] == DEFAULT


@pytest.mark.parametrize("local", ["SAY GUYS", "等等"])
def test_chinese_characters_alone_still_need_both_hearings(local):
    assert decide(go_on("継続", local), PAUSED) == (DEFAULT, LOCAL_DIFFERS)
    assert decide(go_on("继续", local), PAUSED) == (DEFAULT, LOCAL_DIFFERS)


@pytest.mark.parametrize("cloud, local", OTHER_LANGUAGES)
async def test_a_task_paused_by_voice_goes_on_when_the_user_says_so_in_their_language(cloud, local):
    app = await app_with(paused=True)
    try:
        await says(app, local, cloud, ear("resume", cloud))
        assert holder(app) is None
        assert app.of("voice_intent")[-1].fields["done"] is True
    finally:
        await app.session.close()


async def test_a_no_that_only_this_computer_heard_keeps_a_real_task_paused():
    app = await app_with(paused=True)
    try:
        await says(app, "NO CONTINU", "Continúa.", ear("resume", "Continúa."))
        assert holder(app) == "voice"
    finally:
        await app.session.close()

