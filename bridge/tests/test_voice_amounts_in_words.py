"""One amount that this computer's recognizer writes in words and the cloud writes in digits is the same amount."""
import pytest

from openskydive_bridge.live_voice import NUMBERS_EN, NUMBERS_ZH
from openskydive_bridge.voice_numbers import find_hearing_conflict

from .test_live_voice import App, LiveEvent, ear
from .test_local_words import FakeSpotter


@pytest.mark.parametrize("here, cloud", [
    ("PAY FIFTY DOLLARS TO ANNA", "Pay $50 to Anna."), ("TRANSFER TWENTY EUROS TO TOM", "Transfer €20 to Tom."),
    ("SET THE AMOUNT TO SEVENTY FIVE", "Set the amount to 75."),
    ("TRANSFER TWO HUNDRED AND FIFTY DOLLARS", "Transfer $250."),
    ("USE THE CARD ENDING IN FOUR TWO FOUR TWO", "Use the card ending in 4242."),
    ("PAY TWENTY AND THEN THIRTY FIVE", "Pay 20 and then 35."),
    ("转账一万二给李四", "转账12000给李四。"), ("付款两百五", "付款250。"), ("转账三千五百", "转账3500。")])
def test_one_amount_written_two_ways_is_no_conflict(here, cloud):
    assert find_hearing_conflict(here, cloud) is None


@pytest.mark.parametrize("here, cloud", [
    ("PAY FIFTEEN DOLLARS TO ANNA", "Pay $50 to Anna."), ("PAY FIFTY DOLLARS", "Pay $5."), ("PAY ANNA", "Pay Anna $50."),
    ("USE THE CARD ENDING IN FOUR TWO FOUR TWO", "Use the card ending in 4224."),
    ("PAY FOUR TWO", "Pay 42."),  # two digits said apart may be two numbers
    ("转账一万二", "转账10002。"), ("转账一万零二", "转账12000。"), ("付款两百五", "付款205。")])
def test_two_amounts_still_conflict(here, cloud):
    assert find_hearing_conflict(here, cloud) is not None


@pytest.mark.parametrize("here, cloud", [("PAY FIFTY DOLLARS TO ANNA", "Pay $50 to Anna."), ("转账一万二给李四", "转账12000给李四。")])
async def test_the_request_starts(here, cloud):
    app = App(spotter=FakeSpotter(here))
    await app.voice_on()
    await app.speak()
    await app.backend.says(LiveEvent("heard", text=cloud), ear("request", cloud), LiveEvent("turn_done"))
    assert [e.fields["text"] for e in app.of("voice_request")] == [cloud] and not app.of("voice_alert")
    await app.session.close()


@pytest.mark.parametrize("here, cloud, told", [("PAY FIFTEEN DOLLARS TO ANNA", "Pay $50 to Anna.", NUMBERS_EN),
                                               ("转账一万二给李四", "转账10002给李四。", NUMBERS_ZH)])
async def test_a_request_heard_with_two_amounts_does_not(here, cloud, told):
    app = App(spotter=FakeSpotter(here))
    await app.voice_on()
    await app.speak()
    await app.backend.says(LiveEvent("heard", text=cloud), ear("request", cloud), LiveEvent("turn_done"))
    assert not app.of("voice_request") and app.of("voice_alert")[-1].fields["text"] == told
    await app.session.close()
