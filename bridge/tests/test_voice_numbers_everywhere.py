"""A number that this computer and the cloud heard differently is asked about in every spoken request and change that is not
known to pay, send and delete nothing (the ear's ``grave``; ``test_voice_grave_requests.py``)."""
import asyncio
import re

import pytest

from openskydive_bridge import live_gemini
from openskydive_bridge.live_asr_chat import API_BASE_VARIABLE, CHAT_MODEL_VARIABLE, AsrChatLive
from openskydive_bridge.live_openrouter import OpenRouterRealtime, Words
from openskydive_bridge.voice_numbers import ask_whole, find_hearing_conflict, find_request_conflict, one_form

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
# The same request as a cloud writes it: clock times, prices, versions, percentages, dates. Each starts.
EVERYDAY = [
    ("SET AN ALARM FOR SEVEN", "Set an alarm for 7:00."), ("SET AN ALARM FOR SEVEN A M", "Set an alarm for 7:00 AM."),
    ("WAKE ME UP AT TEN P M", "Wake me up at 10:00 PM."), ("SET AN ALARM FOR SEVEN O CLOCK", "Set an alarm for 7:00."),
    ("SET AN ALARM FOR SEVEN O'CLOCK", "Set an alarm for 7 o'clock."), ("REMIND ME AT HALF PAST TWO", "Remind me at 2:30."),
    ("REMIND ME AT QUARTER TO FIVE", "Remind me at 4:45."), ("MEET AT THREE FIFTEEN", "Meet at 3:15."),
    ("MEET AT SEVEN OH FIVE", "Meet at 7:05."), ("INSTALL VERSION ONE POINT TWO POINT THREE", "Install version 1.2.3."),
    ("OPEN PYTHON THREE POINT TWELVE", "Open Python 3.12."), ("SEND FIVE DOLLARS TO ANNA", "Send $5.00 to Anna."),
    ("WAIT TWO AND A HALF MINUTES", "Wait 2.5 minutes."), ("WAIT ONE AND A HALF HOURS", "Wait 1½ hours."),
    ("SET THE TIMER FOUR FIVE MINUTES", "Set the timer for 5 minutes."), ("ADD ONE TWO THREE", "Add 1 to 3."),
    ("SET IT TO FIVE FIVE MINUTES", "Set it to 5 minutes."), ("BOOK A TABLE FOUR TWO", "Book a table for 2."),
    ("BOOK A TABLE FOR TWO AT EIGHT", "Book a table for two at 8 PM."),
    ("BOOK A TABLE FOR FOUR AT SEVEN", "Book a table for 4 at 7:00."), ("SPLIT IT ONE THIRD", "Split it 1/3."),
    ("TURN IT UP BY TEN PERCENT", "Turn it up by 10%."), ("RESIZE IT TO SIXTEEN BY NINE", "Resize it to 16:9."),
    ("SAVE IT AS AN MP FOUR", "Save it as an MP4."), ("OPEN WINDOWS ELEVEN SETTINGS", "Open Windows 11 settings."),
    ("CALL FIVE FIVE FIVE ONE TWO THREE FOUR", "Call 555-1234."),
    ("MEET ON DECEMBER TWENTY THIRD TWENTY TWENTY SIX", "Meet on December 23, 2026."),
    ("OPEN THE TWENTY TWENTY FIVE REPORT", "Open the 2025 report."),
    ("OPEN THE NINETEEN NINETIES FOLDER", "Open the 1990s folder."),
    ("MAKE THREE COPIES OF PAGE TWO", "Make 3 copies of page 2."),
    ("SELECT ROWS ONE TWO AND THREE", "Select rows 1, 2, and 3."), ("OPEN IT TWENTY FOUR SEVEN", "Open it 24/7."),
    ("ZOOM TO ONE HUNDRED TWENTY FIVE PERCENT", "Zoom to 125%."), ("SHOW THE TOP TEN", "Show the top 10."),
    ("PLAY EPISODE TWENTY TWO SEASON THREE", "Play episode 22, season 3."),
    ("SET IT TO SEVENTY TWO DEGREES", "Set it to 72°."), ("DELETE THE LAST TWO ONES", "Delete the last two ones."),
    ("OPEN THE SECOND ONE", "Open the 2nd one."), ("TWENTY FIRST CENTURY ART", "21st-century art"),
    ("GO TO ONE ONE ONE MAIN STREET", "Go to 111 Main Street."), ("SEND IT AT NOON TWELVE", "Send it at noon, 12:00."),
    ("音量调到百分之五十", "音量调到百分之50。"), ("三点十五提醒我", "3:15提醒我。"), ("三点十五分提醒我", "3点15分提醒我。"), ("下午三点提醒我", "下午3:00提醒我。"),
    ("下午两点半开会", "下午2:30开会。"), ("晚上八点二十开会", "晚上8点20开会。"), ("明天早上七点叫我", "明天早上7点叫我。"), ("打开二零二六年的报告", "打开2026年的报告。"),
    ("十二月二十三号开会", "12月23号开会。"), ("放大到一点五倍", "放大到1.5倍。"), ("打开两个窗口", "打开2个窗口。"), ("分成三分之一", "分成1/3。"), ("等一分钟", "等1分钟。"),
    ("等一会儿再发", "等一会再发。"), ("发给十一个人", "发给11个人。"), ("切到第二个标签", "切到第2个标签。"), ("设一个五分钟的闹钟", "设1个5分钟的闹钟。"),
    ("设五分钟的闹钟", "设一个5分钟的闹钟。"), ("定个十分钟的计时器", "定一个10分钟的计时器。"), ("看一下五月的账单", "看下5月的账单。"), ("打开前三个文件", "打开前3个文件。"),
    ("找一九九八年的照片", "找1998年的照片。"), ("温度二十六度", "温度26℃。"), ("买一二十个", "买一二十个。"), ("放一首五月天的歌", "放1首五月天的歌。"),]
# The same request too, but the comparison for payments and long numbers asks again.
ASKED_AS_A_PAYMENT = [
    ("WRITE FIVE THOUSAND WORDS", "Write 5 thousand words."), ("音量调到百分之五十", "音量调到50%。"), ("缩放到百分之一百二十", "缩放到120%。"),
    ("亮度调低百分之十", "亮度调低10%。"), ("晚上八点二十开会", "晚上8:20开会。"), ("温度二十六度五", "温度26.5度。"),]
OTHER_NUMBER = [
    ("SEND FIFTEEN DOLLARS TO ANNA", "Send $50 to Anna."), ("SET THE VOLUME TO THIRTY", "Set the volume to 13."),
    ("WAKE ME AT SEVEN", "Wake me at 11."), ("MAKE TWO COPIES OF PAGE FIVE", "Make 5 copies of page 2."),
    ("DELETE THE LAST FIFTEEN MAILS", "Delete the last 50 mails."), ("DELETE FIFTEEN", "Delete it 50."),
    ("SEND FORTY", "Send 14."), ("音量调到百分之十四", "音量调到40%。"), ("音量调到百分之五十", "音量调到15%。"), ("放大到一点五倍", "放大到15倍。"),
    ("删除四个文件", "删除十个文件。"), ("删除最后四十封", "删除最后14封。"), ("SET IT TO TWENTY FIVE", "Set it to 20."),
    ("SET IT TO ONE FIVE", "Set it to 50."),]
# Another number that is a part of a time, a decimal or a percentage: not compared outside a payment.
NOT_COMPARED = [
    ("SET IT TO FIFTEEN PERCENT", "Set it to 50%."), ("WAKE ME AT SEVEN FIFTEEN", "Wake me at 7:50."),
    ("三点十五提醒我", "3:50提醒我。"), ("SET IT TO ONE POINT FIVE", "Set it to 15."), ("WAKE ME AT SEVEN", "Wake me at 7:30."),]
# Said the same way, or a sign that no recognizer hears: these start though the values differ.
SAID_ALIKE = {frozenset(pair) for pair in (("21", "21st"), ("52", "5^2"), ("1 50", "150"), ("4242", "42 42"),
                                            ("50", "50 50"), ("100", "100 100"))}
NUMBERS = [(value, spelling) for value, spelling in SPELLINGS if re.fullmatch(r"[\d ]+", " ".join(one_form(spelling)))]


@pytest.mark.parametrize("here, cloud", [*EVERYDAY, *NOT_COMPARED])
def test_an_everyday_request_is_not_asked_again(here, cloud):
    assert find_request_conflict(here, cloud) is None


@pytest.mark.parametrize("here, cloud", ASKED_AS_A_PAYMENT)
def test_the_comparison_for_payments_still_asks(here, cloud):
    found = find_hearing_conflict(here, cloud)
    assert found is not None and find_request_conflict(here, cloud) == found


@pytest.mark.parametrize("here, cloud", OTHER_NUMBER)
def test_another_whole_number_is_asked_about(here, cloud):
    assert find_request_conflict(here, cloud) is not None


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


@pytest.mark.parametrize("here, cloud", ASKED)
async def test_a_request_with_another_number_is_asked_again(here, cloud):
    assert (await heard(here, cloud))[:2] == ([], [ask_whole(cloud, cloud > "\u3400")])


@pytest.mark.parametrize("here, cloud", ASKED)
async def test_a_change_with_another_number_is_asked_again_and_the_task_waits(here, cloud):
    assert await heard(here, cloud, "change", running=True) == ([], [ask_whole(cloud, cloud > "\u3400")], True)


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
    assert ([e.fields["text"] for e in app.of("voice_alert")] == [ask_whole(CLOUD, False)]) is not starts
    await app.session.close()


async def test_with_local_asr_and_chat_another_number_is_asked_again():
    reply = _chat_response(calls=[_intent("request", "Set the volume to 13.")])
    app = App(spotter=FakeSpotter("SET THE VOLUME TO THIRTY"), backend=lambda: AsrChatLive(
        {API_BASE_VARIABLE: "http://127.0.0.1:8000/v1", CHAT_MODEL_VARIABLE: "local-vlm"}, asr_factory=lambda: ScriptedAsr(["Set the volume to 13."]),
        transport=_mock_transport([reply], [])))
    await app.voice_on()
    await spoken(app)
    async with asyncio.timeout(2):
        while not app.of("voice_alert"):
            await asyncio.sleep(0.01)
    assert not app.of("voice_request") and app.of("voice_alert")[-1].fields["text"].endswith("Is that right?")
    await app.session.close()
