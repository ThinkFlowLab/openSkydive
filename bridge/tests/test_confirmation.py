import asyncio
import unicodedata
from pathlib import Path

import pytest

from openskydive_bridge.confirmation import Confirmations, allow_label, question_for, take_over_question


def test_the_question_is_the_title_asked():
    assert question_for("Send the reply") == "Send the reply?"


def test_the_question_does_not_double_its_punctuation():
    assert question_for("Send the reply. ") == "Send the reply?"


def test_the_allow_button_is_the_first_word_of_the_title():
    assert allow_label("send the reply") == "Send"


def test_a_title_with_no_words_still_gets_a_button():
    assert (question_for(""), allow_label("")) == ("Continue?", "Allow")


async def test_asking_waits_for_the_answer_with_the_same_id():
    confirmations = Confirmations()
    request_id, answer = confirmations.open()
    confirmations.answer("someone-else", True)
    assert not answer.done()
    confirmations.answer(request_id, False)
    assert await answer is False


async def test_each_request_has_its_own_id():
    confirmations = Confirmations()
    assert confirmations.open()[0] != confirmations.open()[0]


async def test_an_answer_given_twice_counts_once():
    confirmations = Confirmations()
    request_id, answer = confirmations.open()
    confirmations.answer(request_id, True)
    confirmations.answer(request_id, False)
    assert await answer is True


async def test_a_request_that_was_given_up_on_ignores_a_late_answer():
    confirmations = Confirmations()
    request_id, answer = confirmations.open()
    answer.cancel()
    await asyncio.sleep(0)
    confirmations.answer(request_id, True)
    assert answer.cancelled()


def test_a_title_in_the_ing_form_is_asked_as_an_instruction():
    assert question_for("Sending email to Mara") == "Send email to Mara?"
    assert allow_label("Sending email to Mara") == "Send"


@pytest.mark.parametrize(
    ("gerund", "verb"),
    [("Sending", "Send"), ("Deleting", "Delete"), ("Paying", "Pay"), ("Submitting", "Submit"),
     ("Purchasing", "Purchase"), ("Buying", "Buy"), ("Entering", "Enter"), ("Typing", "Type"),
     ("Emptying", "Empty"), ("Removing", "Remove"), ("Posting", "Post"), ("Publishing", "Publish"),
     ("Transferring", "Transfer"), ("Confirming", "Confirm")],
)
def test_every_risky_ing_word_has_its_plain_verb(gerund, verb):
    assert question_for(f"{gerund} it") == f"{verb} it?" and allow_label(f"{gerund.lower()} it") == verb


def test_only_the_first_word_is_reworded():
    assert question_for("Confirm sending the reply") == "Confirm sending the reply?"


def test_an_ing_word_that_is_not_in_the_table_is_left_alone():
    assert (question_for("Bring the invoice forward"), allow_label("Clicking Send")) == (
        "Bring the invoice forward?", "Clicking",
    )


CJK_TITLES = [
    title for title in (Path(__file__).parent / "cjk_titles.txt").read_text(encoding="utf-8").splitlines() if not title.startswith("#")
]


@pytest.mark.parametrize("title", CJK_TITLES)
def test_a_title_in_chinese_japanese_or_korean_is_allowed_by_a_plain_word_and_asked_whole(title):
    asked = title.strip()
    assert allow_label(title) == "Allow" and question_for(title).startswith(asked.rstrip(".!?… "))


@pytest.mark.parametrize(
    ("title", "label"),
    [("Send the report to 王五", "Send"), ("Sending 报告 to Anna", "Send"), ("Delete the note 会议记录", "Delete"), ("type 你好", "Type"),
     ("Confirm 付款", "Confirm"), ("Enviar el correo a 王五", "Enviar"), ("Отправить отчёт 王五", "Отправить"), ("भेजें 王五", "भेजें"),
     ("Supprimer le fichier 报告.docx", "Supprimer"), ("Send ボタンを押す", "Send")],
)
def test_a_first_word_known_as_a_verb_names_the_button_beside_a_chinese_or_japanese_name(title, label):
    assert allow_label(title) == label


@pytest.mark.parametrize("title", ["Excel を開く", "1. 发送邮件", "Password を入力", "Slack 메시지 전송", "Open 微信", "Send邮件给王五", "𠮷野"])
def test_a_first_word_that_may_be_no_verb_does_not_name_the_button_of_such_a_title(title):
    assert allow_label(title) == "Allow"


def test_a_title_without_such_a_character_keeps_its_first_word_whatever_it_is():
    titles = ["Open Notes", "Password change", "1. Send the mail", "Enviar el correo", "Открыть файл", "Excel “Q3”, 30 €"]
    assert [allow_label(title) for title in titles] == ["Open", "Password", "1.", "Enviar", "Открыть", "Excel"]


@pytest.mark.parametrize("title", [
    "Cancel the subscription", "cancel it", "CANCEL", "Cancel.", "Cancels the order", "Canceling the order", "Cancelling the order",
    "Skip the intro", "Skipping the intro", "Decline the invitation", "Declining the invitation", "Reject the offer",
    "Rejecting the offer", "Refuse the call", "Refusing the call", "Deny the request", "Denying the request",
    "Dismiss the alert", "Dismissing the alert", "Abort the upload", "Aborting the upload", "Stop the recording",
    "Stopping the recording",
    "Cancela la suscripción", "Cancelar a assinatura", "Cancele a assinatura", "Anula la suscripción", "Anular la suscripción",
    "Anule la suscripción", "Annule mon abonnement", "Annuler mon abonnement", "Annulez mon abonnement",
    "Annulla l'abbonamento", "Annullare l'abbonamento", "Disdici l'abbonamento", "Disdire l'abbonamento",
    "Abbrechen", "Storniere das Abo", "Stornieren", "Annuleer het abonnement", "Annuleren",
    "Anuluj subskrypcję", "Anulować subskrypcję", "Отмени подписку", "Отменить подписку", "Отмените подписку",
    "Скасуй підписку", "Скасуйте підписку", "Скасувати підписку", "İptal et", "iptal et",
    "Batalkan langganan", "Membatalkan langganan", "Avbryt prenumerationen", "Avbryta prenumerationen", "रद्द करें",
    "Skips the intro", "Declines the offer", "Rejects the offer", "Refuses the call", "Denies the request",
    "Dismisses the alert", "Aborts the upload", "Stops the recording", "Lehne das Angebot ab",
    "Отмена подписки", "Скасування підписки", "Batal",
    # "not" and "no" before what is not done
    "Don't save the changes", "Don’t save the changes", "Dont save", "Do not save", "Not now", "No, keep it", "Never save",
    "Não salvar", "Ne pas enregistrer", "Nicht speichern", "Non salvare", "Niet opslaan", "Nie zapisuj", "Не сохранять",
    "Jangan simpan", "Tidak menyimpan", "Inte spara",
    # declining and skipping
    "Rechazar la oferta", "Rechaza la oferta", "Rechace la oferta", "Omitir la introducción", "Omite la introducción",
    "Recusar a oferta", "Recusa a oferta", "Recuse a oferta", "Rejeitar a oferta", "Rejeita a oferta", "Rejeite a oferta",
    "Refuser l'offre", "Refuse l'offre", "Refusez l'offre", "Rejeter l'offre", "Rejette l'offre", "Rejetez l'offre",
    "Ablehnen", "Überspringen", "Rifiuta l'offerta", "Rifiutare l'offerta", "Salta l'introduzione", "Saltare l'introduzione",
    "Weiger het aanbod", "Weigeren", "Odrzuć ofertę", "Odrzucić ofertę", "Pomiń wstęp", "Pominąć wstęp",
    "Отклонить заявку", "Отклони заявку", "Отклоните заявку", "Пропустить шаг", "Пропусти шаг", "Пропустите шаг",
    "Відхилити заявку", "Відхили заявку", "Відхиліть заявку", "Пропустити крок", "Пропустіть крок",
    "Reddet", "Atla", "Tolak tawaran", "Menolak tawaran", "Lewati langkah ini",
    "Avböj erbjudandet", "Avböja erbjudandet", "Avvisa erbjudandet", "Neka", "Hoppa över introt", "अस्वीकार करें",
    # the accents as characters of their own
    unicodedata.normalize("NFD", "Anulować subskrypcję"), unicodedata.normalize("NFD", "Скасуй підписку"),
])
def test_a_word_that_reads_as_no_does_not_name_the_button_that_says_yes(title):
    assert allow_label(title) == "Allow" and allow_label(title).code == "allow.allow"
    assert question_for(title) == f"{title.rstrip('.')}?"


@pytest.mark.parametrize(("title", "label"), [
    ("Discard the draft", "Discard"), ("End the call", "End"), ("Close the window", "Close"), ("Avsluta appen", "Avsluta"),
    ("Note the number", "Note"), ("Notera numret", "Notera"), ("Download it", "Download"),
    ("Cancellation page: open it", "Cancellation"), ("Stopwatch: start it", "Stopwatch:"), ("Skipper, call them", "Skipper,"),
])
def test_another_verb_or_a_longer_word_still_names_the_button(title, label):
    assert allow_label(title) == label


@pytest.mark.parametrize(
    ("title", "question"),
    [("Click Save", "Take over your mouse and keyboard to click Save?"),
     ("Sending the reply.", "Take over your mouse and keyboard to send the reply?"),
     ("", "Take over your mouse and keyboard?")],
)
def test_a_step_that_takes_over_asks_for_the_mouse_and_keyboard(title, question):
    assert take_over_question(title) == question


def test_a_step_that_types_into_the_app_in_front_names_it():
    assert take_over_question("Type the name", "Contacts") == (
        "Take over your mouse and keyboard to type the name? The keys go to Contacts, the app in front now."
    )
