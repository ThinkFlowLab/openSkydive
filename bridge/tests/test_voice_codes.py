"""Why cloud voice is off or not connected: each reason in English, and which one it is for a page in another language."""

import json

import pytest

from openskydive_bridge import protocol, voice_check, voice_refusal
from openskydive_bridge.live_port import ServerError
from openskydive_bridge.messages import Message, says
from openskydive_bridge.redact import Redactor
from openskydive_bridge.protocol import parse_command
from openskydive_bridge.session import device_failure

from .test_live_voice import App


@pytest.mark.parametrize(("provider", "error", "proxy", "code"), [
    ("gemini", OSError(), False, "unreached"), ("gemini", OSError(), True, "unreachedProxy"),
    ("qwen", OSError(), False, "unreachedRegion"), ("qwen", OSError(), True, "unreachedRegionProxy"),
    ("openai", TimeoutError(), False, "late"), ("qwen", TimeoutError(), True, "lateProxy"),
    ("openai", ServerError({"code": "invalid_api_key"}), False, "badKey"),
    ("qwen", ServerError({"code": "AccessDenied"}), False, "noAccess"),
    ("gemini", ServerError({"code": "402"}), False, "noCredit"), ("openrouter", ServerError({"code": "402"}), False, "openrouterNoCredit"),
    ("openai", ServerError({"code": "429"}), False, "limited"), ("openai", ServerError({"code": "odd_code"}), False, "refusedCode"),
    ("openai", ServerError({"code": "words of an account"}), False, "refused"),
])
def test_every_failed_connection_says_which_it_is(monkeypatch, provider, error, proxy, code):
    monkeypatch.setattr(voice_check, "getproxies", lambda: {"https": "http://p"} if proxy else {})
    said = voice_check.why(provider, error)
    assert said.code == f"voiceLink.{code}" and Message(said.code, **said.values) == said


def test_a_reason_said_in_chinese_keeps_the_code_of_the_english_one():
    for (provider, kind), reason in voice_refusal._WHY.items():
        told = voice_refusal.in_chinese(voice_refusal.why(provider, kind))
        assert told != reason and told.code == reason.code


def test_a_reason_within_the_failed_connection_goes_with_its_own_code():
    why = voice_check.why("qwen", ServerError({"code": "Arrearage"}))
    line = json.loads(protocol.encode_event(protocol.Event("live_voice", {"reason": Message("voiceLink.failed", why=why)}), Redactor([]).scrub))
    assert line["reason"] == f"Voice connection failed. {why}"
    assert line["say"]["reason"]["values"]["why"] == {"code": "voiceLink.qwenNoCredit", "values": {}}


@pytest.mark.parametrize(("platform", "reason", "denied", "code", "values"), [
    ("darwin", None, None, "noMicrophone", {}), ("win32", "x", True, "noMicrophoneWindows", {}), ("darwin", "  ", False, "noMicrophone", {}),
    ("darwin", " The device\nwent away. ", False, "deviceFailed", {"why": "The device went away"}),
])
def test_a_device_that_stopped_says_why(monkeypatch, platform, reason, denied, code, values):
    monkeypatch.setattr("openskydive_bridge.session.PLATFORM", platform)
    said = device_failure(reason, denied)
    assert says({"reason": said}) == {"reason": {"code": f"voiceOff.{code}", "values": values}}


async def test_another_provider_waits_until_voice_is_off():
    app = App()
    await app.voice_on()
    assert app.live.on
    assert app.live.select_provider(app.live.provider) == ""
    assert app.live.select_provider("openai").code == "voiceOff.switchFirst"
    await app.session.close()


def test_a_device_that_stopped_says_why_in_the_apps_sentence_with_its_code():
    stopped = {"dir": "command", "type": "voice_device_failed", "reason": "The speaker did not start:\nno device was found.",
               "say": {"reason": {"code": "core.device.notFound", "values": {"what": {"text": "The speaker did not start", "say": {"code": "core.device.speakerStart", "values": {}}}}}}}
    command = parse_command(json.dumps(stopped))
    said = device_failure(command.said("reason"), None)
    assert said == "Cloud voice stopped: The speaker did not start: no device was found. Check audio devices, then turn Cloud voice on again."
    assert says({"reason": said})["reason"]["values"] == {"why": stopped["say"]["reason"]}
