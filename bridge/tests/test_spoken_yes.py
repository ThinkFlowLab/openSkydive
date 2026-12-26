"""The yes words of each language (spoken_yes.json): a yes approves a number, so a word that means anything else in
another language, and every sentence that is not wholly yes words of one language, is no yes."""

import unicodedata

import pytest

from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import TOO_QUIET_EN, UNFINISHED_EN
from openskydive_bridge.voice_decide import recognizer_knows
from openskydive_bridge.voice_numbers import is_yes

from .test_live_voice import ear
from .test_live_voice_numbers import PAY, asked
from .test_voice_number_yes import alert, asked_with_nothing_running, holder, says
from .test_voice_whole_transcript import LOUD

YES = {
    "de": ["ja", "Ja.", "Jawohl!", "Ja, genau.", "ja, das ist richtig", "Ja, das stimmt.", "Ich bestätige."],
    "fr": ["oui", "Oui, c'est ça.", "Oui, c’est exact", "Oui, d'accord.", "je confirme", "Oui, vas-y !"],
    "es": ["sí", "Sí.", "SÍ", "Sí, es correcto.", "sí, adelante", "Confirmo."],
    "it": ["sì", "Sì, è corretto.", "sì, esatto", "Confermo."],
    "pt": ["sim", "Sim, está correto.", "Sim, isso mesmo.", "Confirmo"],
    "nl": ["ja", "Ja, dat klopt.", "ja, juist", "Ik bevestig."],
    "pl": ["tak", "Tak, zgadza się.", "TAK, DOKŁADNIE", "Potwierdzam."],
    "ru": ["да", "Да.", "ДА", "Да, всё верно.", "да, все верно", "Подтверждаю."],
    "uk": ["Так, вірно.", "так, усе вірно", "Підтверджую.", "Так, підтверджую."],
    "ja": ["はい", "はい。", "はい、そうです。", "ハイ", "ﾊｲ", "はい、お願いします", "その通りです", "はいはい"],
    "ko": ["네", "네.", "예", "네, 맞아요.", "네 맞습니다", "네네"],
    "zh-Hant": ["沒問題", "好，沒問題", "可以", "確認", "對，可以"],
}


@pytest.mark.parametrize("words", [words for said in YES.values() for words in said])
@pytest.mark.parametrize("form", ["NFC", "NFD"])
def test_a_whole_yes_counts_in_its_language(words, form):
    assert is_yes(unicodedata.normalize(form, words))


@pytest.mark.parametrize("plain", [said[0] for said in YES.values()])
@pytest.mark.parametrize("around", ["{}?", "{}？", "¿{}", "{}؟", "{} 500", "500 {}", "{} ５００", "{} no", "no {}", "{} hello",
                                    "{} ладно", "{} привіт", "{} नहीं", "{} нет", "{} لا", "{}nt"])
def test_a_question_a_number_or_another_word_beside_a_yes_makes_it_none(plain, around):
    assert not is_yes(around.format(plain))


@pytest.mark.parametrize("words", [
    # agreement that is said to anything, or is heard out of a hum
    "ok", "ОК", "окей", "ладно", "gut", "vale", "d'accord", "va bene", "dobrze", "genau", "richtig", "correcto", "верно", "okej",
    "うん", "ええ", "いいです", "はい、いいです", "大丈夫です", "はい、大丈夫です", "結構です", "응", "좋아요", "맞아요", "好", "行",
    # a yes in one language and something else in another, or without its accent
    "si", "Si.", "так", "Так...", "da", "ja no", "no", "ne", "na", "em", "o", "nee", "nei", "ní", "si si", "no tak", "tack",
    "mm-hm", "ага", "угу", "doch", "jawel", "pois não", "вот так",
    # a no, also one that has a yes in it
    "nein", "non", "não", "nie", "нет", "ні", "いいえ", "아니요", "不可以", "沒問題嗎", "nej tak", "да нет", "ja nein",
    # a yes that takes something back
    "да ладно", "ja, gut", "ja, aber", "sí pero no", "oui mais", "はい、でも", "네, 하지만", "tak, ale", "아 네",
    # two languages
    "ja oui", "sí, sim", "да, вірно", "так, верно", "yes да", "はい 네", "はい可以", "sì, está bien", "yes, genau",
    # not words
    "", " ", "...", "\u0301", "👍", "\u200f"])
def test_what_is_no_clear_yes_is_none(words):
    assert not is_yes(words)


# Asked back in the order of a question, or with its particle, as speech is often written: with no question mark.
ASKED_BACK = ["Is that right", "Is that correct", "Is it right", "Is it correct", "Is right", "Is that right then", "Is that okay",
              "Yes, is that right", "Is that a yes", "Did you say right", "对吗", "对么", "对吧", "对不对", "是吗", "是不是", "是对的吗", "没错吧", "可以吗", "可不可以",
              "對嗎", "對吧", "對不對", "是嗎", "沒錯吧", "Ist das richtig", "Stimmt das", "Ja, stimmt das so", "Est-ce correct", "Est-ce que c'est exact",
              "C'est bien ça", "Es correcto", "Está bien", "Es así", "È giusto", "È corretto", "Va bene", "Está certo", "É isso mesmo", "Is dat juist",
              "Klopt dat", "Czy to się zgadza", "Zgadza się", "Это верно", "Верно ли это", "Так ли это", "Чи це вірно", "Усе вірно", "そうですか",
              "合ってますか", "間違いありませんか", "맞습니까", "맞나요", "그렇습니까"]


@pytest.mark.parametrize("words", ASKED_BACK)
@pytest.mark.parametrize("end", ["", ".", "?"])
@pytest.mark.parametrize("case", [str, str.upper])
def test_a_question_asked_back_is_no_yes_whatever_sign_it_ends_with(words, end, case):
    assert not is_yes(case(words) + end)


@pytest.mark.parametrize("words", ["That is right", "that's right", "It is correct.", "It's right", "Yes, it is.", "Yes, that's correct",
                                   "yes please do it", "Allow that", "Confirm it", "yes, do that", "just do it then", "是对的", "对，没错", "對的"])
def test_a_yes_in_whole_words_stays_one(words):
    assert is_yes(words)


@pytest.mark.parametrize("words", ["да", "ja", "はい"])
def test_a_long_sentence_is_read_to_its_end(words):
    assert not is_yes(f"{words}, " + "и так далее " * 5000)
    assert is_yes(f"\u200f{words}\u200f" + " ." * 5000)


@pytest.mark.parametrize("words", ["да", "ja", "oui", "sí", "sim", "tak", "はい", "네"])
def test_the_recognizer_here_is_not_expected_to_write_a_yes_in_another_language(words):
    assert not recognizer_knows(words, kanji=False)


# --- the whole path ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("words", ["Да.", "はい", "Sí."])
@pytest.mark.parametrize("kind", ["ack", "change", "resume", None])
async def test_a_yes_gives_the_running_task_the_number(words, kind):
    app, agent = await asked()
    await says(app, words, "", *([ear(kind, words)] if kind else []))
    assert len(agent.steered) == 1 and agent.steered[0].endswith(PAY) and holder(app) is None
    await app.session.close()


async def test_a_yes_starts_the_request_that_waited_for_it():
    app = await asked_with_nothing_running()
    await says(app, "Да.", "")
    assert [e.fields["text"] for e in app.of("voice_request")] == [PAY]
    await app.session.close()


@pytest.mark.parametrize("local, loud, why", [("", False, TOO_QUIET_EN), ("no", True, UNFINISHED_EN), ("da net", True, UNFINISHED_EN)])
async def test_a_doubtful_yes_sends_nothing_and_keeps_the_question_open(local, loud, why):
    app, agent = await asked()
    await says(app, "Да.", local, ear("ack", "Да."), loud=loud)
    assert agent.steered == [] and holder(app) == "voice" and alert(app) == why
    await says(app, "Да.", "", ear("ack", "Да."))
    assert len(agent.steered) == 1 and holder(app) is None
    await app.session.close()


@pytest.mark.parametrize("words", ["Да?", "Да ладно.", "Да, 1900", "Так.", "Evet."])
async def test_what_is_no_clear_yes_sends_nothing(words):
    app, agent = await asked()
    await says(app, words, "", ear("ack", words))
    assert agent.steered == [] and holder(app) == "voice"
    await app.session.close()


async def test_a_yes_said_as_the_task_ended_is_told_that_nothing_was_sent():
    app, agent = await asked()
    await app.live.speech_start()
    app.live.forget()
    await app.live.audio(LOUD, speech_s=0.6)
    await app.live.speech_end()
    await app.backend.says(LiveEvent("heard", text="Да."), LiveEvent("turn_done"))
    assert agent.steered == [] and alert(app).startswith(f"Not sent: \u201c{PAY}\u201d.")
    await app.session.close()
