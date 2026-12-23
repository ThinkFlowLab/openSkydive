"""A number that this computer and the cloud heard differently is asked about in every spoken request and change."""
import asyncio
import re

import pytest

from openskydive_bridge import live_gemini
from openskydive_bridge.live_asr_chat import API_BASE_VARIABLE, AsrChatLive
from openskydive_bridge.live_openrouter import OpenRouterRealtime, Words
from openskydive_bridge.live_voice import NUMBERS_EN, NUMBERS_ZH
from openskydive_bridge.voice_numbers import find_request_conflict, one_form

from . import test_live_openai_realtime as realtime_socket
from .test_live_asr_chat import ScriptedAsr, _chat_response, _intent, _mock_transport
from .test_live_voice import SLOW, App, LiveEvent, Steerable, ear
from .test_local_words import FakeSpotter, spoken
from .test_number_forms import SPELLINGS
from .test_voice_hold_word_sentences import VOICES, realtime_answers

ASKED = [
    ("PAY ANNA NOW", "Pay Anna $50 now."),  # a payment: every number must agree
    ("SEND FIFTEEN DOLLARS TO ANNA", "Send $50 to Anna."), ("SET THE VOLUME TO THIRTY", "Set the volume to 13."),
    ("SEND IT AT FIVE", "Send it at 9."), ("SEND FIFTEEN DOLLARS FOUR ANNA", "Send $50 for Anna."),
    ("SEND ONE FIFTY TO ANNA", "Send $50 to Anna."), ("SEND FIFTY TO ANNA", "Send 1 50 to Anna."),
    ("REMIND ME ON THE TWENTY FIRST", "Remind me on the 22nd."), ("音量调到十四", "音量调到四十。"),
    ("打开第三个文件", "打开第4个文件。")]
STARTS = [
    ("SEND FIFTY DOLLARS TO ANNA", "Send $50 to Anna."), ("SEND IT FOUR ANNA", "Send it for Anna."),
    ("SEND IT FOUR FIFTY", "Send it for 50."), ("GO TWO THE THIRD PAGE", "Go to the 3rd page."), ("ZOOM TWO FIVE", "Zoom to 5."),
    ("OPEN FILE TO", "Open file 2."), ("SEND FILES TO ANNA", "Send 2 files to Anna."), ("REMIND ME ON THE TWENTY FIRST", "Remind me on the 21st."), ("OPEN THE THIRTY NINTH FILE", "Open the 39th file."),
   
    ("MEET AT TWO THIRTY", "Meet at 2:30."), ("PLAN TWENTY TWENTY SIX", "Plan 2026."),
    ("OPEN ROOM ONE OH FIVE", "Open room 105."), ("TICK ROSE ONE SIX", "Tick rows 1-6."),
    ("OPEN PAGE ONE FIFTY", "Open page 150."), ("ZOOM TO TWO POINT FIVE", "Zoom to 2.5."), ("SET IT TO FIFTY PERCENT", "Set it to 50%."),
    ("OPEN THE SETTINGS", "Open the settings."), ("打开一个文件", "打开1个文件。"), ("看以下设置", "看一下设置。"),
    ("打开设置", "打开设置。"), ("", "Send $50 to Anna."), ("", "Send 1 50 to Anna.")]
# Said the same way, or a sign that no recognizer hears: these start though the values differ.
SAID_ALIKE = {frozenset(pair) for pair in (("21", "21st"), ("52", "5^2"), ("1 50", "150"), ("4242", "42 42"))}
NUMBERS = [(value, spelling) for value, spelling in SPELLINGS if re.fullmatch(r"[\d ]+", " ".join(one_form(spelling)))]


@pytest.mark.parametrize("here, cloud, at, counts", [
    ("SEND FIFTEEN DOLLARS", "Send $50.", 0, (1, 1)), ("SEND TWO FILES AT NINE", "Send 2 files at 5.", 1, (2, 2)),
    ("SEND ONE FIFTY", "Send $50.", 0, (2, 1)), ("SEND FIFTY ONE", "Send 51 2.", 1, (1, 2)), ("SEND TEN FIFTY", "Send 10", 1, (2, 1))])
def test_the_log_says_which_number_differs_and_how_many_there_are(here, cloud, at, counts):
    assert find_request_conflict(here, cloud) == ("digits", at, counts)


@pytest.mark.parametrize("value, spelling", NUMBERS)
def test_another_number_in_the_same_place_is_a_conflict(value, spelling):
    here = f"SET IT TO {spelling.upper()} FOR NOW"
    others = [other for name, other in NUMBERS if name != value and {name, value} not in SAID_ALIKE]
    assert [other for other in others if find_request_conflict(here, f"Set it to {other} for now.") is None] == []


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
    reply = _chat_response(calls=[_intent("request", "Set the volume to 13.")])
    app = App(spotter=FakeSpotter("SET THE VOLUME TO THIRTY"), backend=lambda: AsrChatLive(
        {API_BASE_VARIABLE: "http://127.0.0.1:8000/v1"}, asr_factory=lambda: ScriptedAsr(["Set the volume to 13."]),
        transport=_mock_transport([reply], [])))
    await app.voice_on()
    await spoken(app)
    async with asyncio.timeout(2):
        while not app.of("voice_alert"):
            await asyncio.sleep(0.01)
    assert not app.of("voice_request") and app.of("voice_alert")[-1].fields["text"] == NUMBERS_EN
    await app.session.close()
