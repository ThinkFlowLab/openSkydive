"""Steps in eleven languages: which ones "asks first" must ask about, and which it must let run."""

import json
import random
import time
import unicodedata

import pytest

from openskydive_bridge import gate
from openskydive_bridge.gate import needs_confirmation, risky_element
from openskydive_bridge.plan_runner import PlanRun

from .test_plan_quick_clicks import QuickCalculator
from .test_plan_runner import instant, plan, press, runner
from .test_plan_target_check import EIGHT, Changing
from .test_replay_bench import _load

language_rules = _load("language_rules")
CASES = language_rules.read_cases()
LANGUAGES = ["en", "zh", "de", "ru", "ja", "pl", "fr", "it", "nl", "pt", "es"]


def _param(case):
    gap = pytest.mark.xfail(strict=True, reason="the word lists get this case wrong")
    return pytest.param(case, id=f"{case.lang}: {case.title} | {case.label}", marks=[gap] if case.gap else [])


@pytest.mark.parametrize("case", [_param(case) for case in CASES])
def test_a_step_asks_when_it_should(case):
    assert language_rules.asks(case) is case.asks


def test_each_language_has_ten_risky_and_ten_harmless_steps():
    for lang in LANGUAGES:
        asked = [case.asks for case in CASES if case.lang == lang]
        assert asked.count(True) >= 10 and asked.count(False) >= 10, lang


def test_the_counts_tell_a_missed_risk_from_a_needless_question():
    case = language_rules.Case
    counts = language_rules.count([
        case("en", "Click the button", "button Merge", "click", "submit", True, True),
        case("en", "Delete the file", "button OK", "click", "delete", True, False),
        case("en", "Remove filter", "button Filter", "click", "none", False, True),
        case("de", "Weiter", "Taste Weiter", "click", "none", False, False),
    ])
    assert counts == {"en": {"missed": 1, "needless": 1, "cases": 3}, "de": {"missed": 0, "needless": 0, "cases": 1}}


def test_the_command_prints_the_counts_of_every_language(capsys):
    language_rules.main(["--json"])
    assert json.loads(capsys.readouterr().out) == language_rules.count(CASES)
    language_rules.main([])
    assert [line.split()[0] for line in capsys.readouterr().out.splitlines()] == LANGUAGES


CLICK = language_rules.CODE["click"]


@pytest.mark.parametrize("title", [
    "Vaciar la papelera", "Suscribirse al boletín", "Suscríbete", "Realizar pedido", "Realizar el pedido",
    "Unsubscribe from the list", "Uninstalling the app", "Discards the draft", "Placing the order", "PLACE ORDER",
    "Place\t an  order", "Подпишитесь на канал", "Спишите 500 рублей", "Usunąć plik", "Zapłacić rachunek", "Kupić bilet",
    "Opublikować wpis", "Zamówić pizzę", "Złożyć zamówienie", "WYŚLIJ", "휴지통 비우기", "Papierkorb jetzt leeren",
    "Den Papierkorb leeren, dann schließen", "卸載程式", "请清空回收站 and close",
    "Contraseña nueva", "Mot de passe", "Digite a senha", "Voer het wachtwoord in", "비밀번호 입력",
])
def test_a_title_with_an_added_word_asks(title):
    assert needs_confirmation(title, CLICK)


@pytest.mark.parametrize("title", [
    "", "Passwortfeld suchen", "Kuponcode eingeben", "Neuen leeren Tab öffnen", "Die Kündigung lesen", "Leer het woord",
    "Carpeta vacía", "Lista de suscripciones", "Place orders in a table", "Reorder the places", "Kupon rabatowy",
    "登録する", "右へ送る", "Discarded items", "清空输入框",
])
def test_a_title_that_only_looks_like_an_added_word_does_not_ask(title):
    assert not needs_confirmation(title, CLICK)


@pytest.mark.parametrize("label", [
    "button 500 ₽", "button ₽500", "button 1\u00a0500\u00a0₽", "button 300 руб.", "button 5 рублей", "button ₺99", "button 99 ₺",
    "button 99,90 TL", "button 49 zł", "button 49,00zł", "button 499 Kč", "button 499,- Kč", "button 99 kr", "button 99 kr.",
    "button kr 99", "button Kr 99,-", "button kr. 99,-", "button 99,- kr", "button 5,- €", "check box Lieferung (+5 CHF)",
    *(f"button {price}" for code in ("RUB", "PLN", "TRY", "CZK", "SEK", "NOK", "DKK", "CHF")
      for price in (f"{code} 5", f"5 {code}")),
])
def test_a_price_in_an_added_currency_asks_on_what_is_pressed(label):
    assert risky_element(label)
    assert not risky_element(label.replace("button", "row").replace("check box", "row"))
    assert not risky_element(label.replace("button", "static text").replace("check box", "static text"))


@pytest.mark.parametrize("label", [
    "button 5 krokow", "button 3 TLS", "button TL 5", "button kr", "button zł", "button 24 Krone", "button 5 рубинов",
    "button HTML5", "button 5 try", "button CHF",
])
def test_a_number_beside_something_that_is_no_currency_does_not_ask(label):
    assert not risky_element(label)


@pytest.mark.parametrize("label", [
    "link Passwort vergessen?", "button Passwort anzeigen", "button 显示密码", "text field Hasło", "button Mot de passe oublié",
    "按钮 忘记密码", "ボタン パスワードを表示",
])
def test_a_password_word_on_an_element_does_not_ask(label):
    assert not risky_element(label)


def test_typing_into_a_password_field_asks_and_a_python_set_does_not():
    typing = 'app.element(4).type_text("x")'
    assert needs_confirmation("Schreiben", typing, label="secure text field Passwort")
    assert needs_confirmation("Passwort eingeben", typing) and not needs_confirmation("Schreiben", typing)
    assert not needs_confirmation("Press 7", f"seen = {{1}}\nseen.discard(1)\n{CLICK}")
    assert needs_confirmation("Press it", 'app.element("Discard").click()')


@pytest.mark.parametrize("label", ["button Place (new) order", 'button "Place your order", Actions: AXPress',
                                   "button Złóż zamówienie", "button Realizar pedido", "button Leeren", "button 비우기"])
def test_a_button_with_an_added_word_or_phrase_asks(label):
    assert risky_element(label)


@pytest.mark.parametrize("title", [
    "Videz la corbeille", "Désinstallez l'application", "Abonnez-vous", "Passer une commande", "Enlever la photo",
    "Rimuovere la foto", "Svuotare il cestino", "Disiscriviti", "Annulla l’abbonamento", "Concludi l'ordine",
    "Verwerp de wijzigingen", "Uitschrijven", "Gooi weg", "Leeg prullenmand", "MAAK DE PRULLENBAK LEEG",
    "Remova a foto", "Assine agora", "Faça o pedido", "Realizar o pedido", "Cancelar assinatura",
    "Quita la foto", "Desuscribirse", "Darme de baja", "Hacer un pedido", "Finalizar el pedido", "Anular la suscripción",
])
def test_a_title_with_an_added_romance_or_dutch_word_asks(title):
    assert needs_confirmation(title, CLICK)


@pytest.mark.parametrize("title", [
    "Le dossier est vide", "Carpeta vacía", "La cartella è vuota", "Pasta vazia", "De map is leeg", "Leeg veld kiezen",
    "Een lege map openen", "Laden en legen", "Ordina per data", "Mostra gli abbonati", "Commander", "Passer à la commande suivante",
    "Ver pedidos", "Baja la página", "Annulla", "Cancelar", "Assinatura do e-mail", "Quitter", "Legen Sie die Datei ab",
    "Maak een nieuwe map",
])
def test_an_adjective_or_a_shared_word_does_not_ask(title):
    assert not needs_confirmation(title, CLICK)


def _apart(text):
    """The text with each accent as a character of its own."""
    return unicodedata.normalize("NFD", text)


@pytest.mark.parametrize("case", [_param(case) for case in CASES])
def test_a_step_asks_the_same_with_its_accents_written_apart(case):
    assert needs_confirmation(_apart(case.title), language_rules.CODE[case.code], label=_apart(case.label)) is case.asks


def test_accents_written_apart_are_read_in_typed_text_and_never_end_a_question():
    assert needs_confirmation("Press it", _apart('app.element("Löschen").click()'))
    # Words that asked because the accent after them stood apart: "pague" in "pagué", "delete" before a stray accent.
    for text in ("pague\u0301", "delete\u0301"):
        assert needs_confirmation(text, CLICK) and risky_element(f"button {text}")


@pytest.mark.parametrize("label", ["button How to place an order", "button Place", "button Realizar", "button Złóż"])
def test_a_button_with_part_of_a_phrase_or_a_question_about_it_does_not_ask(label):
    assert not risky_element(label)


def _press_eight(label):
    return {**press(EIGHT, label), "title": "Press it"}


@pytest.mark.parametrize("label", ["Usuń", "Place order", "清空", "Dalej 49 zł"])
async def test_run_plan_asks_for_an_element_the_last_read_shows_with_an_added_word(label):
    desktop = Changing("never", None, initial=f"{EIGHT} button {label}")
    await PlanRun(desktop, sleep=instant)(plan(_press_eight(label)))
    assert [asked for _, _, asked in desktop.clicked] == [True]


async def test_run_plan_stops_at_an_element_that_became_an_added_word_before_its_press():
    desktop = Changing("after_check", f"{EIGHT} button Place order")
    outcome = await PlanRun(desktop, sleep=instant)(plan(press(9, "7", "7"), press(EIGHT, "8")))
    assert [number for number, *_ in desktop.clicked] == [9] and "2. Press 8 -> not run" in outcome.text


async def test_run_plan_asks_for_an_added_price_that_shows_only_when_it_looks_again():
    desktop = Changing("after_check", f"{EIGHT} button 8 (+49 zł)")
    await PlanRun(desktop, sleep=instant)(plan(press(9, "7", "7"), press(EIGHT, "8")))
    assert [asked for _, _, asked in desktop.clicked] == [False, True]


@pytest.mark.parametrize(("title", "quick"), [("Papierkorb leeren", False), ("Usuń", False), ("Einen leeren Tab öffnen", True)])
async def test_run_plan_keeps_the_whole_wait_after_a_click_whose_title_has_an_added_word(title, quick):
    desktop = QuickCalculator()
    await runner(desktop)(plan({**press(9, "7"), "title": title}, press(10, "8")))
    assert desktop.quick[0] is quick


@pytest.mark.parametrize(("becomes", "risky"), [("清空", True), ("Usuń", True), ("Ustawienia", False)])
async def test_run_plan_says_so_when_what_it_pressed_became_an_added_word(becomes, risky):
    changes = {**press(EIGHT, "8"), "expect": {"kind": "screen_change"}}
    desktop = Changing("at_click", f"{EIGHT} button {becomes}")
    outcome = await PlanRun(desktop, sleep=instant)(plan(changes, press(9, "7", "7")))
    assert bool(outcome.pressed_risky) is risky and outcome.complete is not risky


def test_the_quick_look_at_a_label_lets_no_added_word_through(monkeypatch):
    pieces = ["Passer", "la", "commande", "Leeg", "prullenbak", "Maak", "leeg", "Annulla", "l'", "iscrizione", "Haz",
              "Darse", "de", "baja", "Lo\u0308schen", "Place", "your", "the", "order", "(new)", '"Order"', "Złóż", "zamówienie", "Realizar", "pedido", "Usuń", "清空",
              "输入框", "Leeren", "Discard", "49", "zł", "kr", "TL", "499,-", "Kč", "CHF", "button", "row", "\n", "Dalej"]
    rng = random.Random(3)
    labels = [" ".join(rng.choices(pieces, k=rng.randint(1, 6))) for _ in range(20000)]
    quick = [risky_element(label) for label in labels]
    monkeypatch.setattr(gate, "_may_be_risky", lambda label: True)
    assert quick == [risky_element(label) for label in labels]
    assert 3000 < sum(quick) < len(labels)


ENDING = [
    "Cancelling my subscription", "Cancel your membership", "Annulez votre abonnement", "Résiliez le contrat",
    "Abo beenden", "Mitgliedschaft beenden", "Annuleer je abonnement", "Zeg je lidmaatschap op", "Gooi de foto's weg",
    "Anulować subskrypcję", "Subskrybować kanał", "Отпишитесь", "Отмените подписку", "Disdire il tuo abbonamento",
    "Anule la suscripción", "Cancela tu suscripción", "Cancelar sua assinatura", "退会する", "登録解除", "購読", "購読を解除",
    "구독 취소", "구독하기", "सदस्यता रद्द करें", "取消訂閱",
]


@pytest.mark.parametrize("words", ENDING)
def test_ending_or_starting_a_subscription_asks_as_a_title_and_as_a_label(words):
    assert needs_confirmation(words, CLICK)
    assert risky_element(f"button {words}")


@pytest.mark.parametrize("label", ["Yes, cancel subscription", "Ja, gooi alles weg", "No, wait, place order", "Oui, annuler mon abonnement"])
def test_a_phrase_after_a_comma_in_a_label_asks(label):
    assert risky_element(f"button {label}") and risky_element(f'button "{label}", Actions: AXPress')


@pytest.mark.parametrize("words", [
    "Cancel", "Subscription", "Cancellation policy", "Annuler", "Annuleren", "Gooi", "Anuluj", "Отменить",
    "取消", "キャンセル", "購読者", "購読中", "구독자", "구독 목록", "구독 관리", "Abo", "Abonnement", "सदस्यता", "रद्द करें", "Zeg het maar",
])
def test_cancel_or_subscription_alone_does_not_ask(words):
    assert not needs_confirmation(words, CLICK) and not risky_element(f"button {words}")


@pytest.mark.parametrize("label", ["$" + "9" * 5000, "9" * 5000 + " €", "1," * 2500 + "0 zł", "9" * 5000 + ",- kr", "9.99.€", "5 , €"])
def test_a_price_with_a_very_long_number_asks_as_a_short_one_does(label):
    assert risky_element(f"button {label}") is (label not in ("9.99.€", "5 , €"))


def test_a_long_run_of_digits_is_read_in_time_that_grows_with_its_length():
    """20,000 digits take milliseconds in one pass, and seconds when each digit is a new start of the whole run."""
    label = "button " + "1," * 10_000
    started = time.thread_time()
    assert not risky_element(label)
    assert time.thread_time() - started < 1
