"""A number that this computer and the cloud heard differently is asked about in a request or change about money or an
account, and nowhere else."""
import asyncio

import pytest

from openskydive_bridge import live_gemini
from openskydive_bridge.live_asr_chat import API_BASE_VARIABLE, AsrChatLive
from openskydive_bridge.live_openrouter import OpenRouterRealtime, Words
from openskydive_bridge.live_voice import NUMBERS_EN, NUMBERS_ZH
from openskydive_bridge.voice_numbers import find_hearing_conflict

from . import test_live_openai_realtime as realtime_socket
from .test_live_asr_chat import ScriptedAsr, _chat_response, _intent, _mock_transport
from .test_live_voice import SLOW, App, LiveEvent, Steerable, ear
from .test_local_words import FakeSpotter, spoken
from .test_voice_hold_word_sentences import VOICES, realtime_answers

# Money and accounts: another number here is asked about.
ASKED = [
    ("PAY ANNA NOW", "Pay Anna $50 now."), ("SEND FIFTEEN DOLLARS TO ANNA", "Send $50 to Anna."),
    ("SEND FIFTEEN DOLLARS TO ANNA", "Send 50 dollars to Anna."), ("SEND ONE FIFTY TO ANNA", "Send $50 to Anna."),
    ("转账二百八", "转账283。"), ("付十五元", "付50元。"), ("卡号四二四二", "卡号4224。")]
# Everything else goes by the cloud's words: this computer's small recognizer leaves out syllables or takes one for another.
STARTS = [
    ("计算一五七乘二八", "计算157×283。"), ("先等等计算一五七乘二八", "先等等，计算157×283。"),
    ("换一个计算一五七乘六九", "换一个，计算157×692。"), ("算一下四百三十亿乘以二百五十四", "算一下431乘以254。"),
    ("计算七十三点七十", "计算73减70。"), ("SET THE VOLUME TO THIRTY", "Set the volume to 13."), ("音量调到十四", "音量调到四十。"),
    ("SET AN ALARM FOR SEVEN", "Set an alarm for 7:00."), ("WRITE FIVE THOUSAND WORDS", "Write 5 thousand words."),
    ("音量调到百分之五十", "音量调到50%。"), ("晚上八点二十开会", "晚上8:20开会。"), ("OPEN FILE TO", "Open file 2."),
    ("打开单元二", "打开3单元。"), ("搜索元旦二百八", "搜索元旦283。"),
    ("SEND FIFTY DOLLARS TO ANNA", "Send $50 to Anna."), ("转账二百八十三", "转账283。"), ("", "Send $50 to Anna.")]


@pytest.mark.parametrize("here, cloud", ASKED)
def test_another_number_is_a_conflict_only_about_money_or_an_account(here, cloud):
    assert find_hearing_conflict(here, cloud) is not None


@pytest.mark.parametrize("here, cloud", STARTS)
def test_other_sentences_have_no_conflict_but_in_a_change_to_a_payment(here, cloud):
    assert find_hearing_conflict(here, cloud) is None


def test_a_bare_number_that_changes_a_payment_is_compared():
    assert find_hearing_conflict("改成二百八", "改成283。") is None
    assert find_hearing_conflict("改成二百八", "改成283。", money=True) is not None


async def heard(here, cloud, kind="request", running=False):
    app = App(Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW), spotter=FakeSpotter(here))
    await app.voice_on()
    if running:
        await app.start()
    await app.speak()
    await app.backend.says(LiveEvent("heard", text=cloud), ear(kind, cloud), LiveEvent("turn_done"))
    passed_on = [e.fields["text"] for e in app.of("voice_steer" if running else "voice_request")]
    paused = app.session._arbiter.paused
    await app.session.close()
    return passed_on, [e.fields["text"] for e in app.of("voice_alert")], paused


def message(cloud):
    return NUMBERS_ZH if "\u3400" <= cloud[0] <= "\u9fff" else NUMBERS_EN


@pytest.mark.parametrize("here, cloud", ASKED)
async def test_a_request_with_another_number_is_asked_again(here, cloud):
    assert (await heard(here, cloud))[:2] == ([], [message(cloud)])


@pytest.mark.parametrize("here, cloud", ASKED)
async def test_a_change_with_another_number_is_asked_again_and_the_task_waits(here, cloud):
    assert await heard(here, cloud, "change", running=True) == ([], [message(cloud)], True)


@pytest.mark.parametrize("here, cloud", STARTS)
async def test_the_same_number_or_a_misheard_word_starts(here, cloud):
    assert (await heard(here, cloud))[:2] == ([cloud], [])


@pytest.mark.parametrize("task, passed", [("打开计算器", ["改成283"]), ("转账157给李四", [])])
async def test_a_number_that_changes_a_payment_under_way_is_asked_about(task, passed):
    app = App(Steerable([("Reading", "app.read()")] * 30, step_delay=SLOW), spotter=FakeSpotter("改成二百八"))
    await app.voice_on()
    await app.send("start", task="t1", text=task, mode="act")
    await app.speak()
    await app.backend.says(LiveEvent("heard", text="改成283"), ear("change", "改成283"), LiveEvent("turn_done"))
    assert [e.fields["text"] for e in app.of("voice_steer")] == passed
    await app.session.close()


# --- through the voices themselves, each with a socket that sends nothing ---------------------------------------------
async def _written_down(_key, _pcm, **_more):
    return Words(CLOUD, 0.0)


HERE, CLOUD = "SEND FIFTEEN DOLLARS TO ANNA", "Send $50 to Anna."
EVERY_VOICE = {**VOICES, "openrouter": (lambda: OpenRouterOffline({"OPENROUTER_API_KEY": "k"}, write_down=_written_down),
                                        realtime_answers)}


class OpenRouterOffline(OpenRouterRealtime):
    async def open(self, instructions, tools, on_event):
        self._instructions, self._tools = instructions, tools
        self.emit = self._on_event = on_event
        self.ws = realtime_socket.Sink()


@pytest.mark.parametrize("voice", EVERY_VOICE)
@pytest.mark.parametrize("here, starts", [(HERE, False), ("SEND FIFTY DOLLARS TO ANNA", True)])
async def test_each_voice_asks_again_for_another_number(voice, here, starts, monkeypatch):
    monkeypatch.setattr(live_gemini, "WORDS_SETTLE_S", 0.0)
    factory, answers = EVERY_VOICE[voice]
    app = App(spotter=FakeSpotter(here), backend=factory)
    await app.voice_on()
    await spoken(app)
    await answers(app.backend, "request", CLOUD)
    await asyncio.sleep(0.05)
    assert [e.fields["text"] for e in app.of("voice_request")] == ([CLOUD] if starts else [])
    assert ([e.fields["text"] for e in app.of("voice_alert")] == [NUMBERS_EN]) is not starts
    await app.session.close()


async def test_with_local_asr_and_chat_another_number_is_asked_again():
    reply = _chat_response(calls=[_intent("request", "Pay 13 dollars.")])
    app = App(spotter=FakeSpotter("PAY THIRTY DOLLARS"), backend=lambda: AsrChatLive(
        {API_BASE_VARIABLE: "http://127.0.0.1:8000/v1"}, asr_factory=lambda: ScriptedAsr(["Pay 13 dollars."]),
        transport=_mock_transport([reply], [])))
    await app.voice_on()
    await spoken(app)
    async with asyncio.timeout(2):
        while not app.of("voice_alert"):
            await asyncio.sleep(0.01)
    assert not app.of("voice_request") and app.of("voice_alert")[-1].fields["text"].startswith("I heard 13.")  # one cloud hearing
    await app.session.close()
