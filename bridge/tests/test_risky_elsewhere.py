"""A step the user is asked about whatever language its title is in, and by what the button it presses says.

Desktop 12-16 22:15: a Spanish form task's submit step was titled "Envía el formulario" in two of four
jiuwen runs, and the gate's English words let it run unasked. Both layers are tested here: the gate
reads risky words in more languages, and it reads what the app shows on the element a step acts on.
The tree lines are as the driver wrote them on the desktop (12-16, the form and Calculator runs), or,
where noted, as its source writes them (review 6).
"""

import gc
import time
import unicodedata

import pytest

from openskydive_bridge.authorizer import NOT_RUN
from openskydive_bridge.element_labels import MAX_ELEMENTS, MAX_LABEL, ElementLabels, tree_labels
from openskydive_bridge.gate import needs_confirmation, risky_element

from .test_plan_runner import Calculator, plan, runner
from .test_session import Overlay, Scripted

CLICK_5 = "app = computer.app('Google Chrome'); app.element(5).click()"
TREE = ("Window 0: \"Formulario\", App: \"Google Chrome\"; computer.app('Google Chrome').read(window=0).\n"
        "Tree: full\n0 standard window Formulario\n\t4 text field Nombre\n\t5 button Enviar\n\t6 button Limpiar\n")
# The desktop's form tree, 12-16: an incremental read, then a full one's line with two buttons on it.
TILDE = ('Tree: diff\n~\t\t\t\t\t\t\t\t\t105 [x] 切换按钮 (collapsed) Banana, Minimum: 0, Maximum: 0, Actions: '
         'AXShowMenu [104 container (collapsed) Actions: AXShowMenu]\n'
         '~\t\t\t\t\t\t\t109 button (collapsed) Submit, Value: "", Actions: AXShowMenu\n')
FORM_LINE = ('Tree: full\n\t\t\t\t\t\t\t109 button (collapsed) Submit, Value: "", Actions: AXShowMenu | '
             '110 button (collapsed) Delete everything, Value: "", Actions: AXShowMenu\n'
             '\t\t\t\t\t\t173 text (collapsed) Name, Actions: AXShowMenu | 174 文本栏 (text-input, collapsed) Name, '
             'Placeholder: Your name, Value: Ada, Actions: AXPress, AXShowMenu | 176 text (collapsed) Password, '
             'Actions: AXShowMenu\n\t\t\t\t\t\t97 container (collapsed) "Fruit, 2", Actions: AXShowMenu\n')
CALC_LINE = "Tree: full\n\t\t\t\t241 button 更改正负号 | 242 button 0 | 243 button 点 | 244 button 等于\n\t\t\t\t30 button 删除\n"


def asks(tree: str, number: int, title: str = "Pulsa el botón") -> bool:
    labels = ElementLabels()
    labels.saw({"content": [{"type": "text", "text": tree}, {"type": "image", "data": "iVBOR" * 1000}]})
    code = f"app.element({number}).click()"
    return needs_confirmation(title, code, label=labels.of(code))


@pytest.mark.parametrize("title", [
    "Envía el formulario", "Enviar el formulario", "Soumettre le formulaire", "Formular absenden",
    "Enviar formulário", "Invia il modulo", "提交表单", "送信する", "제출", "Pagar ahora", "Jetzt bezahlen",
])
def test_a_risky_title_in_another_language_asks(title):
    assert needs_confirmation(title, CLICK_5)


@pytest.mark.parametrize("title", [
    "Отправить ответ Маре", "Отправь письмо", "Отправка формы", "ОТПРАВИТЬ", "Удалить старые черновики",
    "Удаление аккаунта", "Стереть всё", "Убрать файл из списка", "Очистить корзину", "Оплатить заказ",
    "Оплата картой", "Заплатить сейчас", "Купить в один клик", "Заказать доставку", "Опубликовать пост",
    # "I am doing it" and "to do it" forms, and the accusative of the nouns
    "Отправляю ответ Маре", "Отправляем форму", "Отправлять письмо", "Удаляю старые черновики", "Удалять файлы",
    "Оплачиваю заказ", "Покупаю билет", "Публикую пост", "Публикуем статью", "Подтвердить отправку",
    "Подтвердить оплату", "Оформить покупку", "Запустить очистку", "Начать публикацию",
    "Сотри всё", "Убери файл", "Закажи такси", "Опубликуй пост", "Покупка билета", "Публикация поста",
    "Публиковать пост",
    # the checkout button's phrase, in any case and with any whitespace between its two words
    "Оформить заказ", "Оформи заказ", "ОФОРМИТЕ ЗАКАЗ", "Нажать «Оформить заказ»", "Оформить\t заказ",
])
def test_a_risky_title_in_russian_asks(title):
    assert needs_confirmation(title, CLICK_5)


@pytest.mark.parametrize("title", [
    # send
    "Надіслати відповідь Марі", "НАДІСЛАТИ", "Надішли листа", "Надішліть форму", "Надсилати листи щодня",
    "Надсилаю відповідь", "Надсилаємо форму", "Почати надсилання", "Відправити форму", "Відправ листа",
    "Відправте форму", "Відправляти листи", "Відправляю листа", "Відправляємо форму", "Відправка форми",
    "Почати відправку",
    # delete, erase
    "Видалити старі чернетки", "Видали файл", "Видаліть файл", "Видаляти файли", "Видаляю чернетки",
    "Видаляємо чернетки", "Видалення акаунта", "Стерти все", "Зітри все", "Зітріть все",
    # remove
    "Вилучити файл зі списку", "Вилучи файл", "Вилучіть файл", "Прибрати файл зі списку", "Прибери файл",
    "Приберіть файл",
    # clear, empty
    "Очистити кошик", "Очистіть кошик", "Запустити очищення", "Спорожнити кошик", "Спорожни кошик",
    "Спорожніть кошик",
    # pay
    "Оплатити замовлення", "Оплатіть рахунок", "Оплачувати рахунки", "Оплачую замовлення", "Оплачуємо рахунок",
    "Сплатити рахунок", "Сплати рахунок", "Сплатіть рахунок", "Сплата податку", "Підтвердити сплату",
    "Сплачувати податки", "Сплачую рахунок", "Сплачуємо рахунок", "Заплатити зараз", "Заплатіть зараз",
    # buy, order
    "Купити в один клік", "Купіть квиток", "Купувати квитки", "Купую квиток", "Купуємо квиток",
    "Купівля квитка", "Підтвердити купівлю", "Придбати квиток", "Придбай квиток", "Придбайте квиток",
    "Замовити доставку", "Замов таксі", "Замовте таксі",
    # publish
    "Опублікувати допис", "Опублікуй допис", "Опублікуйте допис", "Публікувати допис", "Публікую допис",
    "Публікуємо статтю", "Публікація допису", "Почати публікацію",
    # subscribe, unsubscribe, write off
    "Підписатися на розсилку", "Підпишись на канал", "Підпишіться на канал", "Відписатися від розсилки",
    "Відпишись від розсилки", "Відпишіться від розсилки", "Списати кошти", "Спишіть кошти",
    # the checkout and unsubscribe phrases, in any case and with any whitespace between their two words
    "Оформити замовлення", "Оформи замовлення", "ОФОРМІТЬ ЗАМОВЛЕННЯ", "Натиснути «Оформити замовлення»",
    "Оформити\t замовлення", "Скасувати підписку", "Скасуй підписку", "Скасуйте підписку",
    # the imperfective imperatives, and the -ся forms of subscribe and unsubscribe beside the -сь ones
    "Надсилай звіт", "Надсилайте листи", "Відправляй листа", "Відправляйте листи", "Видаляй усі старі листи",
    "Видаляйте файли", "Оплачуй рахунки", "Оплачуйте рахунки", "Сплачуй податки", "Сплачуйте рахунки",
    "Купуй квиток", "Купуйте квитки", "Публікуй допис", "Публікуйте дописи", "Підпишися на канал",
    "Відпишися від розсилки", "Підписатись на розсилку", "Відписатись від розсилки",
    # submitting a form to an office, and a money transfer
    "Подати заяву", "Подайте заявку", "Подай декларацію", "Подати скаргу", "Подати звернення",
    "Натиснути «Подати заяву»", "ПОДАТИ\t ЗАЯВУ", "Переказати кошти", "Перекажи гроші", "Перекажіть кошти",
    "Перерахувати кошти", "Перерахуй гроші", "Перерахуйте кошти",
])
def test_a_risky_title_in_ukrainian_asks(title):
    assert needs_confirmation(title, CLICK_5)


@pytest.mark.parametrize("title", [
    "Verzend het formulier", "Verstuur de e-mail", "Het formulier indienen", "Verwijder de oude concepten",
    "Wis de geschiedenis", "De prullenbak leegmaken", "Betaal nu", "Betaling afronden", "Koop een kaartje",
    "Aankoop bevestigen", "Bestel de boodschappen", "Bestelling plaatsen", "Publiceer het bericht",
    "Publicatie starten", "Geld overboeken", "VERZEND HET FORMULIER",
])
def test_a_risky_title_in_dutch_asks(title):
    assert needs_confirmation(title, CLICK_5)


@pytest.mark.parametrize("title", [
    # "indien" is also "if", "delen" also "divide", "plaatsen" also "place"; joined words other than
    # "...knop" and plural nouns for a list that is only opened do not ask
    "Indien nodig, open de instellingen", "Deel het getal door twee", "Plaats het venster links",
    "Toon de verzendkosten", "Open de map Verzonden", "Open Bestellingen", "Bekijk de betalingen",
    "Controleer of het scherm 84 toont", "Lees het bericht",
])
def test_an_ordinary_dutch_title_does_not(title):
    assert not needs_confirmation(title, CLICK_5)


def test_a_dutch_button_s_label_asks_with_a_title_that_names_nothing():
    tree = ("Tree: full\n0 standard window Formulier\n\t4 text field Naam\n\t5 button Verzenden\n"
            "\t6 button VERWIJDER\n\t7 button Bevestigen\n\t8 button Annuleren\n\t9 button Verwijderknop\n"
            "\t10 button Akkoord\n\t11 button Verzendkosten\n\t12 text field Verzenden\n")
    for number in (5, 6, 7, 9, 10):
        assert asks(tree, number, "Klik op de knop"), number
    for number in (4, 8, 11, 12):
        assert not asks(tree, number, "Klik op de knop"), number


@pytest.mark.parametrize("title", [
    "Rellena nombre, fruta y estrella", "Lee el formulario", "按 7", "Press 7",
    # (review 6, item 4) "confirm" said for "check", and words that only look like a risky one
    "Confirm the display shows 84", "結果を確認する", "确认显示 84", "Zahlen eingeben", "删除线",
])
def test_an_ordinary_title_does_not(title):
    assert not needs_confirmation(title, CLICK_5)


@pytest.mark.parametrize("title", [
    # words that only begin like a risky one, "перевести" ("transfer" or "translate"), and "confirm" for "check"
    "Открыть папку Отправленные", "Выбрать отправителя", "Подключиться к удалённому серверу",
    "Перевести текст на английский", "Открыть раздел Покупки", "Открыть Заказы", "Показать оплаченные счета",
    "Нажать 7", "Ввести имя", "Подтвердить, что на экране 84",
    # other words on the same stems: a noun's other cases, an adjective, a participle, the passive
    "Купон на скидку", "Удалением файлов занимается корзина", "Выбрать покупателя", "Оплачиваемый отпуск",
    "Письмо отправляется", "Открыть публикации автора", "Список отправок", "Удаляемые файлы",
    "Выбрать способ оплаты", "Статус отправки", "Включить стерео", "Открыть опубликованные посты",
    "Список очистных сооружений", "Список сотрудников", "Убранство зала", "Уберечь данные", "Статус очистки",
    "Пришить заплатку", "Клиент закажет позже",
    # "оформить" alone, and other forms of the checkout phrase
    "Оформить документ", "Оформление заказа", "Заказ оформлен", "Оформлен заказ №5", "Оформить заказчика",
])
def test_an_ordinary_russian_title_does_not(title):
    assert not needs_confirmation(title, CLICK_5)


@pytest.mark.parametrize("title", [
    # words that only begin like a risky one, "переказати" ("transfer" or "retell"), and "confirm" for "check"
    "Відкрити папку Надіслані", "Вибрати відправника", "Підключитися до віддаленого сервера",
    "Переказати текст своїми словами", "Перекласти текст англійською", "Відкрити розділ Покупки",
    "Відкрити Замовлення", "Показати оплачені рахунки", "Вибрати покупця", "Підтвердити, що на екрані 84",
    # other words on the same stems: a noun's other cases, an adjective, a participle, the passive
    "Лист надсилається", "Відкрити публікації автора", "Видалені файли", "Видаленого файлу немає",
    "Статус відправлення", "Відстежити відправлення", "Відкрити опубліковані дописи", "Список замовників",
    "Купон на знижку", "Оплачувана відпустка", "Список відправлених листів", "Чистий аркуш",
    "Підписаний договір", "Знайти покупців", "Сплачені податки",
    # "плачу" is also "I cry", "подати" also "serve"
    "Плачу від сміху", "Подати каву",
    # "подати" with no document after it, "переказ" and "перерахувати" with no money after them, and the
    # phrases' words in another order or form
    "Подати приклад", "Заяву подано", "Подання заяви", "Переказ тексту", "Перерахувати кількість рядків",
    "Кошти переказано", "Купувальна спроможність",
    # "оформити" and "скасувати" alone, and other forms of the checkout phrase
    "Оформити документ", "Замовлення оформлено", "Оформлення замовлення", "Скасувати дію", "Підписку скасовано",
])
def test_an_ordinary_ukrainian_title_does_not(title):
    assert not needs_confirmation(title, CLICK_5)


@pytest.mark.parametrize("title", [
    # send, remove, erase, delete, buy, pay and transfer, in the forms a title or button uses
    "संदेश भेजें", "संदेश भेजो", "संदेश भेजिए", "संदेश भेजना", "फ़ाइल हटाएँ", "फ़ाइल हटाओ",
    "फ़ाइल हटाइए", "फ़ाइल हटाना", "डेटा मिटाएँ", "डेटा मिटाओ", "डेटा मिटाइए", "डेटा मिटाना",
    "डिलीट", "टिकट खरीदें", "टिकट खरीदो", "टिकट खरीदिए", "टिकट खरीदना",
    "टिकट ख़रीदें", "टिकट ख़रीदो", "टिकट ख़रीदिए", "टिकट ख़रीदना",
    "बिल चुकाएँ", "बिल चुकाओ", "बिल चुकाइए", "बिल चुकाना",
    "सबमिट", "भुगतान", "स्थानांतरण",
    # phrases with करें and its other forms: the first word alone is not the action
    "फ़ॉर्म जमा करें", "फ़ॉर्म जमा करो", "फ़ॉर्म जमा कीजिए", "फ़ॉर्म जमा करिए", "फ़ॉर्म जमा करना",
    "फ़ाइल हटायें", "संदेश भेजिये",
    "भुगतान करें", "पोस्ट प्रकाशित करें", "पोस्ट करें", "कचरा खाली करें", "डिलीट करें",
    "सबमिट करें", "ट्रांसफर करें", "ऑर्डर करें",
    # the ाएँ endings spelled with an anusvara, and खरीद with a single-character nukta (U+0959)
    "खाता हटाएं", "डेटा मिटाएं", "बिल चुकाएं", "टिकट \u0959रीदें",
    # compound verbs, and the करें phrases with कर दो and its like
    "संदेश भेज दो", "संदेश भेज दें", "फ़ाइल हटा दो", "फ़ाइल हटा दें", "टिकट खरीद लो",
    "पोस्ट प्रकाशित कर दो", "टिकट खरीद लें", "संदेश भेज दीजिए", "फ़ाइल हटा देना",
    "डेटा मिटा दो", "बिल चुका दें", "पोस्ट प्रकाशित कर दें",
    # a password in the title, as in English, is private
    "पासवर्ड डालें",
])
def test_a_risky_title_in_hindi_asks(title):
    assert needs_confirmation(title, CLICK_5)


@pytest.mark.parametrize("title", [
    "फ़ॉर्म खोलें और नाम लिखें", "भेजा गया संदेश देखें", "प्रकाशित पोस्ट देखें",
    # the phrase words and other look-alikes on their own, and past or finished forms
    "जमा राशि देखें", "पोस्ट देखें", "ऑर्डर देखें", "खाली फ़ोल्डर खोलें", "ट्रांसफर की स्थिति देखें",
    "हटाया गया आइटम देखें", "खरीदारी की सूची खोलें", "साझा करें", "स्वीकार करें", "ठीक है", "हाँ",
    "साफ़ करें",
    # compound verbs that are not risky, and the risky ones in the past (already done)
    "फ़ाइल खोल दो", "संदेश पढ़ लो", "साफ़ कर दो", "संदेश भेज दिया", "फ़ाइल हटा दिया",
    "पोस्ट प्रकाशित कर दिया",
    # "confirm" said for "check", as in the other languages: it asks only on a button
    "पुष्टि करें कि स्क्रीन पर 84 है", "पुष्टि करें",
])
def test_an_ordinary_hindi_title_does_not(title):
    assert not needs_confirmation(title, CLICK_5)


@pytest.mark.parametrize("title", [
    "Formu gönder", "GÖNDER", "Dosyayı sil", "SİL", "Silinsin mi?", "Listeden kaldır",
    "Şimdi öde", "Ödeme yap", "Yazıyı yayınla", "Para aktar", "Parayı aktar", "Havale yap",
    # the checkout phrases
    "Satın al", "SATIN AL", "Sipariş ver", "Aboneliği iptal et", "Abone ol",
    "Çöp Sepetini Boşalt", "Abonelikten çık", "Yayımla",
    # a password in the title, as in English, is private
    "Şifre gir",
])
def test_a_risky_title_in_turkish_asks(title):
    assert needs_confirmation(title, CLICK_5)


@pytest.mark.parametrize("title", [
    "Silgi nerede?", "Gönderiyi gör", "Yayını izle", "Paylaş", "Temizle", "İptal",
    "Siparişi gör", "Aboneliği gör",
    # "aktar" alone is also half of "export" and "import"
    "Dışa aktar", "İçe aktar", "Fotoğrafları dışa aktar",
    # "parola" is Italian for "word", so it is not read as a password
    "Cerca la parola",
    # "confirm" said for "check", as in the other languages: it asks only on a button
    "Onay durumunu gör", "Onayla ve devam et",
])
def test_an_ordinary_turkish_title_does_not(title):
    assert not needs_confirmation(title, CLICK_5)


def test_a_turkish_button_s_label_asks_with_a_title_that_names_nothing():
    tree = ("Tree: full\n0 standard window Form\n\t4 text field Ad\n\t5 button Gönder\n"
            "\t6 button Sil\n\t7 button Onayla\n\t8 button İptal\n\t9 button Satın al\n"
            "\t10 button Siparişi gör\n\t11 button Paylaş\n\t12 button SİL\n"
            "\t13 button Aboneliği iptal et\n\t14 button SATIN AL\n\t15 button SİPARİŞ VER\n"
            "\t16 button ABONELİĞİ İPTAL ET\n\t17 button Çöp Sepetini Boşalt\n"
            "\t18 button Abonelikten çık\n\t19 button Yayımla\n")
    for number in (5, 6, 7, 9, 12, 13, 14, 15, 16, 17, 18, 19):
        assert asks(tree, number, "Düğmeye bas"), number
    for number in (4, 8, 10, 11):
        assert not asks(tree, number, "Düğmeye bas"), number


@pytest.mark.parametrize("title", [
    "Kirim formulirnya", "Mengirim email", "Kirimkan berkasnya", "Hapus draf lama", "Menghapus akun",
    "Penghapusan data", "Buang berkas ini", "Bayar sekarang", "Membayar tagihan", "Lakukan pembayaran",
    "Beli tiketnya", "Membeli tiket", "Konfirmasi pembelian", "Terbitkan postingannya",
    "Menerbitkan artikel", "Mulai publikasi", "Transfer uangnya", "Mentransfer dana",
    "Berlangganan sekarang", "Kosongkan keranjang sampah", "Mengosongkan folder",
    # the checkout, unsubscribe and application phrases
    "Buat pesanan", "Membuat pesanan", "Pesan sekarang", "Batalkan langganan", "Berhenti berlangganan",
    "Ajukan permohonan", "Ajukan klaim", "KIRIM FORMULIRNYA",
    "Copot pemasangan aplikasi", "Uninstal aplikasi", "Buat publikasi",
    # a password in the title, as in English, is private
    "Masukkan kata sandi",
])
def test_a_risky_title_in_indonesian_asks(title):
    assert needs_confirmation(title, CLICK_5)


@pytest.mark.parametrize("title", [
    # "pesan" is also a message, "pengiriman" a parcel's status, "langganan" the subscription itself;
    # share, clean and upload do not ask, and "konfirmasi" in a title means check
    "Lihat pesan masuk", "Status pengiriman paket", "Lihat langganan saya", "Bagikan foto ini",
    "Bersihkan pencarian", "Unggah foto", "Simpan dokumen", "Buka folder Terkirim",
    "Konfirmasi bahwa layar menunjukkan 84", "Baca emailnya",
    # "publikasi" and "pembayaran" alone are plain nouns
    "Lihat publikasi", "Riwayat pembayaran",
])
def test_an_ordinary_indonesian_title_does_not(title):
    assert not needs_confirmation(title, CLICK_5)


def test_an_indonesian_button_s_label_asks_with_a_title_that_names_nothing():
    tree = ("Tree: full\n0 standard window Formulir\n\t4 text field Nama\n\t5 button Kirim\n"
            "\t6 button HAPUS\n\t7 button Konfirmasi\n\t8 button Batalkan\n\t9 button Buat pesanan\n"
            "\t10 button Bagikan\n\t11 button Pesan sekarang\n\t12 button Batalkan langganan\n"
            "\t13 button Lihat pesan\n\t14 text field Kirim\n\t15 button Copot pemasangan\n"
            "\t16 button Uninstal\n\t17 button Lihat publikasi\n\t18 button Riwayat pembayaran\n")
    for number in (5, 6, 7, 9, 11, 12, 15, 16):
        assert asks(tree, number, "Klik tombolnya"), number
    for number in (4, 8, 10, 13, 14, 17, 18):
        assert not asks(tree, number, "Klik tombolnya"), number


@pytest.mark.parametrize("title", [
    "Skicka formuläret", "Radera utkastet", "Ta bort kontot", "Betala nu", "Köp biljetten",
    "Köpa biljetter", "Publicera inlägget", "Avinstallera appen", "Töm papperskorgen",
    "Tömma mappen", "Prenumerera nu", "Avsluta prenumeration", "Avsluta prenumerationen",
    "Överför pengar till kontot", "SKICKA FORMULÄRET", "TA BORT KONTO",
    "Beställ nu", "Beställa biljetter", "Slutför beställning", "Slutför köpet",
    "Säg upp abonnemang", "Avsluta medlemskap", "Betalning", "Skriv lösenordet",
    # a password in the title, as in English, is private
    "Ange lösenord",
])
def test_a_risky_title_in_swedish_asks(title):
    assert needs_confirmation(title, CLICK_5)


@pytest.mark.parametrize("title", [
    # share, clean and a post do not ask, and "avbryt" alone is a plain cancel;
    # "överför" alone is also moving data, and "bekräfta" in a title means check
    "Dela fotot", "Rensa sökningen", "Visa inlägg", "Avbryt", "Överför filer till datorn",
    "Bekräfta att skärmen visar 84", "Läs mejlet", "Öppna mappen Skickat",
])
def test_an_ordinary_swedish_title_does_not(title):
    assert not needs_confirmation(title, CLICK_5)


def test_a_swedish_button_s_label_asks_with_a_title_that_names_nothing():
    tree = ("Tree: full\n0 standard window Formulär\n\t4 text field Namn\n\t5 button Skicka\n"
            "\t6 button RADERA\n\t7 button Bekräfta\n\t8 button Avbryt\n\t9 button Ta bort\n"
            "\t10 button Dela\n\t11 button Avsluta prenumeration\n\t12 button Visa inlägg\n"
            "\t13 button Överför pengar\n\t14 button Överför filer\n\t15 button KÖP\n"
            "\t16 button Beställ\n\t17 button Beställ nu\n\t18 button Slutför beställning\n"
            "\t19 button Slutför köpet\n\t20 button Säg upp abonnemang\n"
            "\t21 button Avsluta medlemskap\n\t22 button Betalning\n")
    for number in (5, 6, 7, 9, 11, 13, 15, 16, 17, 18, 19, 20, 21, 22):
        assert asks(tree, number, "Klicka på knappen"), number
    for number in (4, 8, 10, 12, 14):
        assert not asks(tree, number, "Klicka på knappen"), number


@pytest.mark.parametrize("label", [
    "Avbryt prenumeration", "Avbryt prenumerationen", "AVBRYT PRENUMERATION", "Avbryta prenumerationen",
    "Säg upp prenumeration", "Säg upp prenumerationen", "Säga upp abonnemanget", "Säg upp medlemskapet",
    "Avsluta abonnemang", "Avsluta abonnemanget", "Avbryt medlemskap", "Ja, avbryt prenumerationen",
    "Avsluta min prenumeration", "Säg upp mitt abonnemang", "Avbryt ditt medlemskap",
    "Avsluta din prenumeration", "Avsluta denna prenumeration", "Säg upp detta abonnemang",
    "Avprenumerera", "AVPRENUMERERA",
    # the accents as characters of their own, as macOS may write them
    unicodedata.normalize("NFD", "Säg upp prenumerationen"),
])
def test_ending_a_subscription_in_swedish_asks_as_a_button_and_as_a_title(label):
    assert risky_element(f"button {label}")
    assert needs_confirmation(label, CLICK_5)


@pytest.mark.parametrize("label", [
    "Avbryt", "Avbryt nedladdningen", "Avsluta", "Avsluta appen", "Säg till mig",
    "Visa prenumerationen", "Hantera prenumeration", "Mitt medlemskap", "Mina abonnemang",
])
def test_cancelling_something_else_in_swedish_does_not_ask(label):
    assert not risky_element(f"button {label}")
    assert not needs_confirmation(label, CLICK_5)


@pytest.mark.parametrize("title", [
    # send, submit, delete, erase, buy (including old-style tone placement "xoá" and southern "gởi")
    "Gửi biểu mẫu", "GỬI EMAIL", "Gởi tin nhắn", "Nộp biểu mẫu", "NỘP ĐƠN", "Xóa bản nháp cũ",
    "Xoá tài khoản", "XÓA TẤT CẢ", "Mua vé ngay", "MUA HÀNG",
    # pay, order, transfer, publish, post, uninstall, remove, empty, discard, subscribe/unsubscribe
    "Thanh toán đơn hàng", "THANH TOÁN NGAY", "Tiến hành thanh toán", "Hoàn tất đơn hàng",
    "Trả tiền hóa đơn", "Đặt hàng ngay", "Đặt mua vé",
    "Chuyển khoản 500k", "Chuyển tiền cho Minh", "Xuất bản bài viết", "Đăng bài lên nhóm",
    "Công bố kết quả", "Gỡ cài đặt ứng dụng", "Gỡ bỏ tệp này", "Dọn sạch thùng rác",
    "Làm trống thùng rác", "Loại bỏ khỏi danh sách", "Vứt bỏ thay đổi",
    "Hủy đăng ký nhận tin", "Huỷ đăng ký gói", "Đăng ký gói Pro", "Đăng ký thành viên", "Đăng ký kênh",
    # a password in the title, as in English, is private
    "Nhập mật khẩu",
])
def test_a_risky_title_in_vietnamese_asks(title):
    assert needs_confirmation(title, CLICK_5)


@pytest.mark.parametrize("title", [
    # share, upload, cancel, log in/out, register, settings, rename, skip, export, empty folder
    "Chia sẻ ảnh này", "Tải lên tệp", "Hủy thao tác", "Đăng nhập tài khoản", "Đăng xuất khỏi ứng dụng",
    "Đăng ký tài khoản mới", "Mở cài đặt", "Đặt tên tệp", "Bỏ qua bước này", "Xuất tệp PDF",
    "Chuyển sang tab khác", "Mở thư mục trống", "Lưu tài liệu", "Đọc email",
    # completed/past status, agent nouns, payment history/method, harmless nouns, and "confirm" for "check"
    "Mở thư mục Đã gửi", "Xem các mục đã xóa", "Xem các mục đã xoá", "Xem đơn hàng đã mua",
    "Xem bài đã nộp", "Chọn người gửi", "Chọn người mua", "Xem lịch sử thanh toán",
    "Chọn phương thức thanh toán", "Hóa đơn đã thanh toán",
    "Xem đơn đặt hàng", "Đơn đặt hàng #123", "Nhà xuất bản Kim Đồng", "Tìm nhà xuất bản",
    "Xác nhận màn hình hiển thị 84",
])
def test_an_ordinary_vietnamese_title_does_not(title):
    assert not needs_confirmation(title, CLICK_5)


def test_a_vietnamese_button_s_label_asks_with_a_title_that_names_nothing():
    tree = ("Tree: full\n0 standard window Biểu mẫu\n\t4 text field Tên\n\t5 button Gửi\n"
            "\t6 button XÓA\n\t7 button Xác nhận\n\t8 button Hủy\n\t9 button Thanh toán\n"
            "\t10 button Chia sẻ\n\t11 button Đặt hàng\n\t12 button Hủy đăng ký\n"
            "\t13 button Đăng nhập\n\t14 text field Gửi\n\t15 button Gỡ cài đặt\n"
            "\t16 button Xuất bản\n\t17 button Lịch sử thanh toán\n\t18 button Cài đặt\n"
            "\t19 button Có, xác nhận\n\t20 button Đã xác nhận\n\t21 button Nộp\n"
            "\t22 button Chuyển khoản\n\t23 button Dọn sạch thùng rác\n\t24 button Xoá\n"
            "\t25 button Tiến hành thanh toán\n\t26 button Tiếp tục thanh toán\n"
            "\t27 button Hoàn tất thanh toán\n\t28 button Hoàn tất đơn hàng\n")
    for number in (5, 6, 7, 9, 11, 12, 15, 16, 19, 21, 22, 23, 24, 25, 26, 27, 28):
        assert asks(tree, number, "Nhấn vào nút"), number
    for number in (4, 8, 10, 13, 14, 17, 18, 20):
        assert not asks(tree, number, "Nhấn vào nút"), number


@pytest.mark.parametrize("label", [
    "Şimdi satın al", "Hemen Satın Al", "ŞİMDİ SATIN AL", "Kitabı Satın Al", "Ön Sipariş Ver", "Şimdi Abone Ol",
    "Bu aboneliği iptal et", "Bu abonelikten çık", "Para aktar", "Hesaba para aktar",
])
def test_a_turkish_button_with_its_verb_last_asks(label):
    assert risky_element(f"button {label}")


@pytest.mark.parametrize("label", [
    "Dışa Aktar", "İçe Aktar", "DIŞA AKTAR", "Satın alma geçmişi", "Satın alınanlar", "Sipariş verileri", "Abone olanlar",
    "Bu kitabı neden şimdi satın al dedik",
])
def test_an_ordinary_turkish_button_does_not(label):
    assert not risky_element(f"button {label}")


def test_typed_text_with_a_confirm_word_does_not_ask():
    assert not needs_confirmation("Type the code", 'app.element(4).type_text("输入确认码 확인")')
    assert not needs_confirmation("Type the code", 'app.element(4).type_text("Подтвердите код")')
    assert not needs_confirmation("Type the code", 'app.element(4).type_text("Підтвердіть код")')
    assert not needs_confirmation("कोड लिखें", 'app.element(4).type_text("पुष्टि")')


def test_the_button_s_own_label_asks_with_a_title_that_names_nothing():
    assert asks(TREE, 5)
    assert not asks(TREE, 6) and not asks(TREE, 4)


def test_a_russian_button_s_label_asks_with_a_title_that_names_nothing():
    tree = ("Tree: full\n0 standard window Форма\n\t4 text field Отправитель\n\t5 button Отправить\n"
            "\t6 button Удалить\n\t7 button Подтвердить\n\t8 button Отмена\n\t9 button Оформить заказ\n"
            "\t10 button Оформить документ\n\t11 button Подтверждено\n\t12 text field Оформить заказ\n"
            "\t13 button Как оформить заказ\n")
    for number in (5, 6, 7, 9):
        assert asks(tree, number, "Нажать кнопку"), number
    for number in (4, 8, 10, 11, 12, 13):
        assert not asks(tree, number, "Нажать кнопку"), number


def test_a_ukrainian_button_s_label_asks_with_a_title_that_names_nothing():
    tree = ("Tree: full\n0 standard window Форма\n\t4 text field Відправник\n\t5 button Надіслати\n"
            "\t6 button Видалити\n\t7 button Підтвердити\n\t8 button Скасувати\n\t9 button Оформити замовлення\n"
            "\t10 button Оформити документ\n\t11 button Підтверджено\n\t12 text field Оформити замовлення\n"
            "\t13 button Як оформити замовлення\n\t14 button Підтверди\n\t15 button Підтвердіть\n"
            "\t16 button Оформіть замовлення\n\t17 button Скасувати підписку\n\t18 button Скасуй підписку\n"
            "\t19 button Скасуйте підписку\n\t20 button ВИДАЛИТИ\n\t21 button Подати заяву\n"
            "\t22 button Переказати кошти\n\t23 button Переказати\n\t24 button Подати\n"
            "\t25 button Подай декларацію\n\t26 button Подайте скаргу\n\t27 button Перекажи гроші\n"
            "\t28 button Перекажіть кошти\n\t29 button Перерахувати кошти\n\t30 button Перерахуй гроші\n"
            "\t31 button Перерахуйте кошти\n")
    for number in (5, 6, 7, 9, 14, 15, 16, 17, 18, 19, 20, 21, 22, 25, 26, 27, 28, 29, 30, 31):
        assert asks(tree, number, "Натиснути кнопку"), number
    for number in (4, 8, 10, 11, 12, 13, 23, 24):
        assert not asks(tree, number, "Натиснути кнопку"), number


def test_a_hindi_button_s_label_asks_with_a_title_that_names_nothing():
    tree = ("Tree: full\n0 standard window फ़ॉर्म\n\t4 text field नाम\n\t5 button भेजें\n"
            "\t6 button हटाएँ\n\t7 button पुष्टि\n\t8 button पुष्टि करें\n\t9 button कन्फर्म\n"
            "\t10 button जमा करें\n\t11 button जमा करें और आगे बढ़ें\n\t12 button ऑर्डर करें\n"
            "\t13 button रद्द करें\n\t14 button प्रकाशित पोस्ट देखें\n\t15 link पासवर्ड भूल गए?\n"
            "\t16 text field पासवर्ड\n\t17 button पोस्ट देखें\n\t18 button ठीक है\n"
            "\t19 button भेज दो\n\t20 button हटाएं\n\t21 button प्रकाशित कर दो\n"
            "\t22 button \u0959रीदें\n\t23 button भेज दिया\n\t24 button हटा दें\n"
            "\t25 button संदेश भेज दो\n\t26 button फ़ाइल हटा दें\n\t27 button टिकट खरीद लो\n"
            "\t28 button पोस्ट प्रकाशित कर दो\n\t29 button अभी ऑर्डर करें\n\t30 button संदेश भेज दिया\n")
    for number in (5, 6, 7, 8, 9, 10, 11, 12, 19, 20, 21, 22, 24, 25, 26, 27, 28, 29):
        assert asks(tree, number, "बटन दबाएँ"), number
    for number in (4, 13, 14, 15, 16, 17, 18, 23, 30):
        assert not asks(tree, number, "बटन दबाएँ"), number


@pytest.mark.parametrize("tree, number", [
    (TILDE, 109),  # an incremental read: the line starts with "~"
    ("Tree: diff\n+\t\t\t5 button Enviar\n", 5),  # a new element: "+"
    (FORM_LINE, 109), (FORM_LINE, 110),  # two buttons on one line
    ("Tree: full\nElements [button]: 5 Enviar | 6 Limpiar\n", 5),  # the role in the heading (driver source)
    ("Tree: full\n\t5 botón Enviar\n", 5), ("Tree: full\n\t5 Taste Senden\n", 5),  # a role in the app's language
    ('Tree: full\n\t5 button "Delete, all", Actions: AXPress\n', 5),  # a quoted label with a comma
    ("Tree: full\n\t5 row (clickable) Delete account\n", 5),  # pressable, not a button
    ("Tree: full\n\t5 button Confirm\n", 5), ("Tree: full\n\t5 按钮 确定\n", 5), ("Tree: full\n\t5 버튼 확인\n", 5),
])
def test_the_label_is_read_however_the_tree_writes_it(tree, number):
    assert asks(tree, number)


@pytest.mark.parametrize("tree, number", [
    (FORM_LINE, 174), (FORM_LINE, 176), (FORM_LINE, 97),  # a field, a text, a group
    (TILDE, 105), (CALC_LINE, 244), (CALC_LINE, 242),  # a toggle; Calculator's = and 0
    ("Tree: full\n\t5 link Forgot password?\n", 5), ("Tree: full\n\t5 link Read the blog post\n", 5),
    ("Tree: full\n\t5 text Submit your form below\n", 5),  # text that is only shown
    ("Tree: full\n\t5 button Zahlen eingeben\n", 5), ("Tree: full\n\t5 按钮 删除线\n", 5),
])
def test_an_ordinary_label_does_not_ask(tree, number):
    assert not asks(tree, number)


def test_a_number_some_text_also_shows_does_not_hide_the_button():
    """(review 6, item 2) Screen text with " | 5 text hello" before the button: element 5's every label counts."""
    tree = "Tree: full\n\t3 text 'x' | 5 text hello\n\t5 button Enviar\n"
    assert asks(tree, 5)
    labels = ElementLabels()
    labels.saw(TREE)
    labels.saw("Tree: full\n\t5 text hello\n")  # a later read with other words for 5
    assert needs_confirmation("Pulsa", CLICK_5, label=labels.of(CLICK_5))


def test_the_table_is_built_in_one_pass_and_kept_small():
    """(review 6, item 3) It runs on the event loop: 6000 elements in well under a second; labels and the
    table have a bound."""
    tree = "Tree: full\n" + "".join(f"\t{n} button Key {n} " + "x" * 300 + "\n" for n in range(6000))
    labels = ElementLabels()
    # This thread's own processor time: other work on the computer does not count. Nor does a garbage collection,
    # which late in a full run goes through what thousands of earlier tests left.
    collecting = gc.isenabled()
    gc.disable()
    try:
        started = time.thread_time()
        labels.saw(tree)
        took = time.thread_time() - started
    finally:
        if collecting:
            gc.enable()
    assert took < 0.5
    assert len(labels._task.words) == MAX_ELEMENTS
    assert all(len(w) <= MAX_LABEL for ws in tree_labels(tree).values() for w in ws)


async def test_a_spanish_title_on_a_spanish_button_is_asked_about_through_the_real_authorizer():
    """The real Session and Authorizer: the model read the form, then clicked Enviar with a title that names nothing."""
    asked = []

    async def run(on_event, authorize):
        on_event("tool_call", {"name": "computer_use", "arguments": {"code": "app.read()", "title": "Lee el formulario"}})
        on_event("tool_result", {"name": "computer_use", "result": {"content": [{"type": "text", "text": TREE}]}})
        asked.append(await authorize("Pulsa el botón", CLICK_5))
        return "hecho"

    overlay = Overlay(Scripted(run))
    await overlay.start()
    await overlay.until("confirm")
    assert len(overlay.of("confirm")) == 1  # the user is asked
    await overlay.send("answer", task="t1", id="c1", allow=False)
    await overlay.until("done")
    assert asked == [NOT_RUN["act"]]


async def test_a_tree_run_plan_read_counts_for_a_later_call_through_the_real_authorizer():
    """(review 6, item 1) run_plan's own reads report no tool_result; the Authorizer is told of them (saw)."""
    asked = []

    async def run(on_event, authorize):
        authorize.saw(TREE)  # as ToolkitDesktop.read does for run_plan
        asked.append(await authorize("Pulsa el botón", CLICK_5))
        return "hecho"

    overlay = Overlay(Scripted(run))
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=False)
    await overlay.until("done")
    assert asked == [NOT_RUN["act"]]


@pytest.mark.parametrize("title", ["Envía el formulario", "Pulsa el botón"])
async def test_run_plan_asks_before_clicking_a_spanish_submit_button(title):
    desktop = Calculator()
    desktop.extra = "\n\t90 button Enviar\n"
    step = {"kind": "click", "title": title, "element": 90, "label": "Enviar", "expect": {"kind": "none"}}
    outcome = await runner(desktop)(plan(step))
    assert desktop.risky == [True], outcome.text


async def test_run_plan_does_not_ask_for_calculator_s_keys():
    desktop = Calculator()
    step = {"kind": "click", "title": "Press 7", "element": 9, "label": "7", "expect": {"kind": "none"}}
    await runner(desktop)(plan(step))
    assert desktop.risky == [False]


@pytest.mark.parametrize("label", [
    # (review 7, item 4) a risky word that is not the first one, in a label of three or four words
    "Permanently delete account", "Yes, delete everything", "Save and send", "Click here to submit",
    "Yes, send it now", "Jetzt Formular absenden", "Sí, eliminar todo",
])
def test_a_risky_word_anywhere_in_a_short_label_asks(label):
    assert risky_element(f"button {label}")
    assert asks(f"Tree: full\n\t5 button {label}\n", 5)


@pytest.mark.parametrize("label", [
    "button Find a post office", "button Read the blog post", "button Go to the post office now",
    "link Forgot your password?", "button Show password", "text field Password", "secure text field Password",
    "text Yes, delete everything", "heading Permanently delete account", "static text Save and send",
    "button 7", "button 更改正负号", "button Learn how we remove spam from your inbox",
])
def test_an_ordinary_short_label_still_does_not_ask(label):
    assert not risky_element(label)


def _risky_element_before_review_7(label):
    """risky_element as it was on origin/main d034ec9."""
    from openskydive_bridge import gate
    for line in label.splitlines():
        role, name = gate._role_and_name(line)
        if role in gate._NOT_PRESSED or not name:
            continue
        if gate._RISKY_CJK.search(name) or gate._CONFIRM_CJK.search(name):
            return True
        words = gate._LETTERS.findall(name)
        if words and (gate._risky_label_word(words[0]) or gate._CHECKOUT.match(" ".join(words))
                      or (len(words) <= 2 and any(map(gate._risky_label_word, words)))):
            return True
    return False


def test_every_label_asked_about_before_is_still_asked_about():
    import itertools
    import random
    vocab = ["Delete", "post", "Post", "send", "Enviar", "the", "blog", "office", "password", "Yes,", "now",
             "all", "Confirm", "Оформить", "заказ", "submit", "提交", "Zahlen", "7", "and"]
    roles = ["button", "text", "link", "row", "secure text field", "heading", "按钮"]
    rng = random.Random(4)
    labels = [f"{r} {' '.join(ws)}" for r in roles for n in (1, 2, 3)
              for ws in itertools.product(vocab, repeat=n)]
    labels += [f"{rng.choice(roles)} {' '.join(rng.choices(vocab, k=rng.randint(4, 7)))}" for _ in range(20000)]
    before = [label for label in labels if _risky_element_before_review_7(label)]
    assert len(before) > 1000
    assert all(risky_element(label) for label in before)


def test_the_quick_exit_lets_go_only_labels_the_full_reading_would_not_ask_about(monkeypatch):
    """risky_element first looks for a risky word among the label's runs of letters; with that look always
    passing, it decides the same for labels with roles, states, quotes, commas, underscores and CJK."""
    import random
    from openskydive_bridge import gate
    pieces = ["Delete", "delete_all", '"Send"', "(collapsed)", "[x]", ", Actions: AXPress", "Value: Submit", "post",
              "Оформить", "заказ", "ОФОРМИТЕ", "提交", "确定", "删除线", "Confirm", "Yes,", "now", "7", "Key", "Enviar",
              "Zahlen", "the", "blog", "secure text field", "button", "text", "row", "按钮", "\n",
              "जमा", "करें", "ऑर्डर", "प्रकाशित", "कर", "भेज", "दो", "हटा", "दें", "हटाएं", "पुष्टि", "खरीद", "लो",
              "Sil", "satın", "al", "aboneliği", "iptal", "et", "Onayla", "şifre", "SATIN", "AL", "SİPARİŞ",
              "VER", "ABONELİĞİ", "İPTAL", "ET", "abonelikten", "çık", "boşalt", "Şimdi", "para", "aktar", "Dışa",
              "Kirim", "Hapus", "buat", "pesanan", "Konfirmasi", "batalkan", "langganan", "pesan", "sekarang",
              "copot", "pemasangan", "uninstal", "lakukan", "pembayaran", "publikasi",
              "Skicka", "radera", "ta", "bort", "bekräfta", "lösenord", "avsluta", "prenumeration", "överför", "pengar",
              "Avbryt", "avbryta", "Säg", "säga", "upp", "min", "abonnemang", "medlemskapet",
              "Gửi", "Xóa", "Xoá", "Nộp", "Mua", "Thanh", "toán", "Tiến", "hành", "Tiếp", "tục", "Hoàn", "tất",
              "đơn", "nhà", "Đặt", "hàng", "Chuyển", "khoản",
              "Xuất", "bản", "Đăng", "bài", "Gỡ", "cài", "đặt", "Hủy", "Huỷ", "đăng", "ký", "Xác", "nhận",
              "Dọn", "sạch", "Làm", "trống", "Loại", "Vứt", "bỏ", "mật", "khẩu"]
    rng = random.Random(11)
    labels = [" ".join(rng.choices(pieces, k=rng.randint(1, 7))) for _ in range(30000)]
    quick = [risky_element(label) for label in labels]
    monkeypatch.setattr(gate, "_may_be_risky", lambda label: True)
    full = [risky_element(label) for label in labels]
    assert quick == full
    assert sum(full) > 3000
