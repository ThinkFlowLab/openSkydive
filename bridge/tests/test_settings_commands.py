"""A whole request changes one setting of the computer, or it goes to the model."""

import threading
from unittest.mock import Mock

import pytest

from openskydive_bridge import session as session_mod
from openskydive_bridge.commands.settings import requested
from openskydive_bridge.protocol import Command
from openskydive_bridge.scope import EveryApp, OneApp
from tests.test_local_answers import Told, _wait_for


@pytest.mark.parametrize("words, key", (
    ("use my headphones", "headphones"), ("use headphones", "headphones"), ("switch to the headphones", "headphones"),
    ("change the sound output to my earbuds", "headphones"),
    ("turn on do not disturb", "dnd_on"), ("Turn Do Not Disturb on", "dnd_on"), ("enable do not disturb", "dnd_on"), ("do not disturb on", "dnd_on"),
    ("打开勿扰模式", "dnd_on"), ("开启免打扰", "dnd_on"), ("开启免打扰模式", "dnd_on"), ("启用请勿打扰", "dnd_on"),
    ("turn off do not disturb", "dnd_off"), ("turn do not disturb off", "dnd_off"), ("disable do not disturb", "dnd_off"), ("do not disturb off", "dnd_off"),
    ("关闭勿扰模式", "dnd_off"), ("关掉免打扰", "dnd_off"), ("退出请勿打扰模式", "dnd_off"),
    ("put the computer to sleep", "sleep"), ("Put my laptop to sleep", "sleep"), ("make my pc sleep", "sleep"), ("make the mac go to sleep", "sleep"),
    ("让电脑睡眠", "sleep"), ("让电脑进入睡眠状态", "sleep"), ("把电脑设为睡眠", "sleep"),
    ("turn wifi off", "wifi_off"), ("Turn off my Wi-Fi", "wifi_off"), ("disable wi-fi", "wifi_off"), ("wifi off", "wifi_off"), ("关闭WiFi", "wifi_off"), ("关掉无线网络", "wifi_off"), ("把wifi关掉", "wifi_off"),
    ("turn the wifi back on", "wifi_on"), ("switch on wifi", "wifi_on"), ("打开Wi-Fi", "wifi_on"), ("开启无线网", "wifi_on"), ("把无线网络打开", "wifi_on"),
    ("turn bluetooth off", "bluetooth_off"), ("disable Bluetooth", "bluetooth_off"), ("关闭蓝牙", "bluetooth_off"), ("把蓝牙关掉", "bluetooth_off"),
    ("turn on bluetooth", "bluetooth_on"), ("bluetooth on", "bluetooth_on"), ("打开蓝牙", "bluetooth_on"),
    ("使用耳机", "headphones"), ("切换到耳机", "headphones"), ("把声音切换到耳机", "headphones"),
    ("use the speakers", "speakers"), ("switch audio to the speakers", "speakers"), ("使用扬声器", "speakers"), ("用音箱", "speakers"),
))
def test_what_each_sentence_changes(words, key):
    assert requested(words.casefold()).key == key


@pytest.mark.parametrize("words", (
    "do not disturb", "do not disturb me", "is do not disturb on", "turn on do not disturb for an hour", "turn on do not disturb in Slack", "turn on focus",
    "don't turn on do not disturb", "勿扰", "请勿打扰", "不要打开勿扰模式", "打开勿扰模式一小时", "勿扰模式开了吗", "打开专注模式",
    "go to sleep", "sleep", "put the screen to sleep", "put it to sleep", "put the computer to sleep in 10 minutes", "put the computer to sleep and lock it",
    "don't put the computer to sleep", "hibernate", "让电脑休眠", "睡眠", "电脑睡眠", "电脑进入睡眠", "不要让电脑睡眠", "十分钟后让电脑睡眠",
    "is the wifi on", "is wifi on?", "wifi", "wifi password", "connect to the wifi", "disconnect the wifi", "turn the internet off", "turn off wifi for an hour", "turn off wifi and bluetooth",
    "don't turn off wifi", "restart the wifi", "open wifi settings", "turn on wifi on my phone", "wifi 开了吗", "断开wifi", "不要关闭wifi", "打开wifi设置", "关闭网络",
    "is bluetooth on", "turn off bluetooth on my phone", "connect my bluetooth headphones", "蓝牙开了吗", "打开蓝牙设置", "连接蓝牙耳机",
    "headphones", "use my headphones and play music", "use my airpods", "connect my headphones", "don't use my headphones", "switch to speaker view",
    "play the audio through my headphones", "play sound through my headphones", "use my headset", "switch to the headset", "用耳麦",
    "switch to speaker", "use the laptop speakers", "耳机", "不要使用耳机", "使用耳机播放音乐", "连接耳机",
))
def test_what_is_for_the_model(words):
    assert requested(words) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("words, key, said", (
    ("Use my headphones.", "headphones", "The sound output is set to the headphones."), ("请使用耳机", "headphones", "声音输出已设为耳机。"),
    ("turn on do not disturb", "dnd_on", "Do Not Disturb is on."), ("打开勿扰模式", "dnd_on", "勿扰模式已打开。"),
    ("turn off do not disturb", "dnd_off", "Do Not Disturb is off."), ("关闭勿扰模式", "dnd_off", "勿扰模式已关闭。"),
    ("turn wifi on", "wifi_on", "Wi-Fi is on."), ("打开wifi", "wifi_on", "Wi-Fi 已打开。"), ("turn bluetooth on", "bluetooth_on", "Bluetooth is on."), ("打开蓝牙", "bluetooth_on", "蓝牙已打开。"),
    ("use the speakers", "speakers", "The sound output is set to the speakers."), ("切换到扬声器", "speakers", "声音输出已设为扬声器。")))
async def test_a_change_needs_no_model_and_no_question(words, key, said):
    told, change = Told(), Mock(side_effect=lambda allowed: allowed())
    told.session.use_settings({key: Mock(side_effect=lambda asked: change if asked == key else None)})
    await told.says(words)
    assert (told.said, told.planner.queries, told.desktop.calls) == ([said], [], [])
    change.assert_called_once()
    assert not {"confirm", "task_model"} & set(told.kinds)


@pytest.mark.asyncio
@pytest.mark.parametrize("why", ("background", "scope", "all", "off", "private", "unsure", "other", "none"))
async def test_what_may_not_or_cannot_be_changed_goes_to_the_model_once(why):
    told = Told(scope=OneApp("Notes") if why == "scope" else EveryApp(), confirm_all=why == "all", instant=why != "off")
    told.session._private = why == "private"
    resolve = Mock(return_value=None)
    told.session.use_settings({} if why == "none" else {"speakers" if why == "other" else "headphones": resolve})
    try:
        await told.session.handle(Command("start", {"task": "t", "text": "use my headphones", "mode": "act", "background": why == "background"}))
        await _wait_for(told._events, "done", "failed")
    finally:
        await told.session.close()
    assert [query.count("use my headphones") for query in told.planner.queries] == [1]
    assert resolve.call_count == (why == "unsure")


@pytest.mark.asyncio
async def test_a_computer_that_does_not_answer_leaves_it_to_the_model(monkeypatch):
    monkeypatch.setattr(session_mod, "SETTING_READ_TIMEOUT_S", 0.05)
    told, goes = Told(), threading.Event()
    told.session.use_settings({"headphones": lambda key: goes.wait(2)})
    await told.says("use my headphones")
    goes.set()
    assert len(told.planner.queries) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mode, said", (("dry", "Dry run: Use the headphones for sound (nothing clicked or pressed)."), ("guide", "Use the headphones for sound")))
async def test_a_preview_reads_and_changes_nothing(mode, said):
    told, resolve = Told(mode=mode), Mock()
    told.session.use_settings({"headphones": resolve})
    await told.says("use my headphones")
    assert told.said == [said] and not told.planner.queries
    resolve.assert_not_called()


@pytest.mark.asyncio
async def test_a_change_that_the_computer_did_not_take_is_a_failure():
    told = Told()
    told.session.use_settings({"headphones": lambda key: lambda allowed: False})
    await told.says("use my headphones")
    assert told.kinds[-1] == "failed" and "Use the headphones for sound" in told.said[0] and not told.planner.queries


@pytest.mark.asyncio
async def test_a_change_that_nothing_confirms_is_told_as_unsure():
    told = Told()
    told.session.use_settings({"headphones": lambda key: Mock(side_effect=TimeoutError("sent, not confirmed"))})
    await told.says("use my headphones")
    assert told.said == ["This command may or may not have run: Use the headphones for sound."] and not told.planner.queries


@pytest.mark.asyncio
async def test_right_after_the_models_turn_it_is_for_the_model():
    told = Told()
    told.session.use_settings({"headphones": lambda key: pytest.fail("changed the sound output")})
    await told.says("which speakers do I have?", "use my headphones")
    assert len(told.planner.queries) == 2


async def asked(told: Told, words: str) -> dict[str, object]:
    await told.session.handle(Command("start", {"task": "t", "text": words, "mode": "act"}))
    return (await _wait_for(told._events, "confirm", "done", "failed")).fields


ASKED = {"sleep": (("put the computer to sleep", "Put the computer to sleep?", "The computer was asked to sleep.", "Skipped: Put the computer to sleep."),
                   ("让电脑进入睡眠", "让电脑进入睡眠?", "已请求电脑进入睡眠。", "Skipped: 让电脑进入睡眠.")),
         "wifi_off": (("turn wifi off", "Turn Wi-Fi off, even though Cloud voice and the model stop working without another network connection?",
                       "Wi-Fi is off.", "Skipped: Turn Wi-Fi off."),
                      ("关闭wifi", "关闭 Wi-Fi，没有其他网络连接时云端语音和模型会停止工作，要继续吗?", "Wi-Fi 已关闭。", "Skipped: 关闭 Wi-Fi.")),
         "bluetooth_off": (("turn bluetooth off", "Turn Bluetooth off, even though a Bluetooth keyboard, mouse or headset disconnects?",
                            "Bluetooth is off.", "Skipped: Turn Bluetooth off."),
                           ("关闭蓝牙", "关闭蓝牙，蓝牙键盘、鼠标和耳机会断开连接，要继续吗?", "蓝牙已关闭。", "Skipped: 关闭蓝牙."))}


@pytest.mark.asyncio
@pytest.mark.parametrize("key, words, question, said, skipped", [(key, *one) for key, all_ in ASKED.items() for one in all_])
@pytest.mark.parametrize("answer", ("yes", "no", "pause", "private", "stop"))
async def test_what_cuts_off_or_stops_work_is_asked_first(key, words, question, said, skipped, answer):
    told, change = Told(), Mock(side_effect=lambda allowed: allowed())
    told.session.use_settings({key: lambda _: change})
    try:
        asked_for = await asked(told, words)
        assert question == asked_for["question"] and not change.called
        match answer:
            case "private":
                await told.session.handle(Command("private_mode", {"on": True}))
                await told.session.handle(Command("private_mode", {"on": False}))
            case "stop" | "pause":
                await told.session.handle(Command(answer, {"task": "t"}))
                if answer == "pause":
                    await told.session.handle(Command("resume", {"task": "t"}))
        await told.session.handle(Command("answer", {"id": asked_for["id"], "allow": answer != "no"}))
        ended = await _wait_for(told._events, "done", "failed", "stopped", "incomplete")
        assert change.call_count == (answer == "yes") and not told.planner.queries
        if answer in ("yes", "no"):
            assert ended.type == "done" and ended.fields["summary"] == (said if answer == "yes" else skipped)
    finally:
        await told.session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ("dry", "guide"))
@pytest.mark.parametrize("key", ASKED)
async def test_a_preview_of_it_asks_nothing(mode, key):
    told = Told(mode=mode)
    told.session.use_settings({key: lambda _: pytest.fail("read the system")})
    await told.says(ASKED[key][0][0])
    assert "confirm" not in told.kinds and not told.planner.queries and told.kinds[-1] == "done"
