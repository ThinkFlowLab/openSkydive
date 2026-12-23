"""One amount that this computer's recognizer writes in words and the cloud writes in digits is the same amount, when the
rest of the sentence is the same too."""
import pytest

from openskydive_bridge.live_voice import NUMBERS_EN, NUMBERS_ZH
from openskydive_bridge.voice_numbers import to_compare

from .test_live_voice import App, LiveEvent, ear
from .test_local_words import FakeSpotter

SAME = [
    ("PAY FIFTY DOLLARS TO ANNA", "Pay $50 to Anna."), ("TRANSFER TWENTY EUROS TO TOM", "Transfer €20 to Tom."),
    ("SET THE AMOUNT TO SEVENTY FIVE", "Set the amount to 75."),
    ("TRANSFER TWO HUNDRED AND FIFTY DOLLARS", "Transfer $250."),
    ("USE THE CARD ENDING IN FOUR TWO FOUR TWO", "Use the card ending in 4242."),
    ("PAY TWENTY AND THEN THIRTY FIVE", "Pay 20 and then 35."), ("TRANSFER FIVE THOUSAND AND SIXTY DOLLARS", "Transfer $5,060."),
    ("PAY FIFTY PERCENT OF IT", "Pay 50 percent of it."),
    ("转账一万二给李四", "转账12000给李四。"), ("付款两百五", "付款250。"), ("转账三千五百", "转账3500。"),
    ("转账三万零五百元", "转账3万500元。"), ("转账两千三百元", "转账2千300元。"), ("转账一千五百元", "转账1千500元。"),
    ("转账两百五十元", "转账2百50元。"), ("转账五万元给李四", "转账5万元给李四。"), ("PAY FIFTY DOLLARS PLEASE", "Pay $50, please."),
    ("转账一百十元", "转账110元。"), ("转账一千百元", "转账1100元。"), ("转账一万零二元", "转账10002元。")]
DIFFERENT = [
    # another number
    ("PAY FIFTEEN DOLLARS TO ANNA", "Pay $50 to Anna."), ("PAY FIFTY DOLLARS", "Pay $5."), ("PAY ANNA", "Pay Anna $50."),
    ("USE THE CARD ENDING IN FOUR TWO FOUR TWO", "Use the card ending in 4224."), ("PAY FOUR TWO", "Pay 42."),
    ("PAY TWO THOUSAND THREE THOUSAND DOLLARS", "Pay $5000."), ("PAY TWO HUNDRED THREE HUNDRED DOLLARS", "Pay $20300."),
    ("转账一万二", "转账10002。"), ("转账一万零二", "转账12000。"), ("付款两百五", "付款205。"), ("转账一百十元", "转账200元。"),
    ("转账五十一万元给李四", "转账5万元给李四。"), ("转账三万一千元", "转账3千元。"), ("转账两千一百元", "转账2百元。"), ("转账五千一百元", "转账5百元。"), ("转账三万五千元", "转账3万500元。"),
    ("PAY FIFTY", "Pay .50"), ("PAY FIVE", "Pay .5"), ("PAY ONE FIFTY", "Pay 1:50"), ("PAY FIVE ONE THOUSAND", "Pay 5 thousand"),
    # a word that changes the number, right beside it
    ("PAY FIFTY CENTS TO ANNA", "Pay $50 to Anna."), ("PAY MINUS FIFTY DOLLARS TO ANNA", "Pay $50 to Anna."),
    ("PAY NEGATIVE FIFTY DOLLARS", "Pay $50."), ("PAY FIFTY DOLLARS", "Pay -$50."),
    ("PAY TWO AND A HALF DOLLARS", "Pay $2."),
    ("PAY HALF OF FIFTY DOLLARS", "Pay $50."), ("PAY FIVE GRAND TO ANNA", "Pay $5 to Anna."),
    ("PAY FIVE BILLION DOLLARS", "Pay $5."), ("PAY FIVE DOZEN DOLLARS", "Pay $5."), ("PAY FIVE K TO ANNA", "Pay $5 to Anna."),
    ("PAY FIFTY PERCENT TO ANNA", "Pay $50 to Anna."), ("PAY FIFTY TO ANNA", "Pay 50% to Anna."),
    ("PAY FIFTY DOLLARS", "Pay $50K."), ("PAY FIFTY EUROS TO ANNA", "Pay $50 to Anna."),
    ("PAY THE TWENTY FIRST INVOICE", "Pay the $20 invoice."), ("USE THE CARD ENDING IN DOUBLE FOUR TWO ONE", "Use the card ending in 421."),
    # one that stands further away
    ("PAY HALF THE FIFTY DOLLARS", "Pay the $50."), ("PAY TWICE THE FIFTY DOLLARS", "Pay the $50."),
    ("PAY FIFTY DOLLARS TWICE", "Pay $50."), ("PAY HALF THE FIFTY DOLLARS", "Pay all the $50."),
    # any other word that the two wrote differently is asked about too
    ("PAY FIFTY DOLLARS TO ANA", "Pay $50 to Anna.")]


async def heard(here, cloud):
    app = App(spotter=FakeSpotter(here))
    await app.voice_on()
    await app.speak()
    await app.backend.says(LiveEvent("heard", text=cloud), ear("request", cloud), LiveEvent("turn_done"))
    await app.session.close()
    return [e.fields["text"] for e in app.of("voice_request")], [e.fields["text"] for e in app.of("voice_alert")]


@pytest.mark.parametrize("here, cloud", SAME)
async def test_a_request_with_one_amount_written_two_ways_starts(here, cloud):
    assert await heard(here, cloud) == ([cloud], [])


@pytest.mark.parametrize("here, cloud", DIFFERENT)
async def test_a_request_whose_amount_may_differ_is_asked_again(here, cloud):
    assert await heard(here, cloud) == ([], [NUMBERS_ZH if "\u3400" <= here[0] <= "\u9fff" else NUMBERS_EN])


@pytest.mark.parametrize("words, digits", [
    ("two thousand three thousand", "2000 3000"), ("one hundred two hundred", "100 200"), ("twelve hundred", "1200"),
    ("two million three hundred thousand five", "2300005"), ("two thousand five hundred thousand", "2000 500000"),
    ("one hundred hundred", "100 100"), ("twenty nine", "29"), ("twenty zero", "20 0"), ("twenty ten", "20 10"),
    ("twenty one", "21"), ("nineteen five", "19 5"), ("zero five", "0 5"), ("a hundred", "100"), ("a thousand", "1000"), ("two thousand twenty twenty thousand", "2020 20000"),
    ("five hundred twenty thousand", "520000"), ("two thousand three thousand and four hundred", "2000 3400")])
def test_two_numbers_said_in_a_row_are_not_added_up(words, digits):
    assert to_compare(words) == digits
