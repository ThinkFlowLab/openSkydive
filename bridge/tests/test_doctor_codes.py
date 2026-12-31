"""The setup check, Test connection and the speech models say which sentence they print, beside the words the command line shows."""

import json
from urllib.request import Request

import pytest

from openskydive_bridge import doctor, voice_check, voice_models
from openskydive_bridge.doctor import Ping, probe
from openskydive_bridge.messages import Message
from openskydive_bridge.redact import Redactor

from .test_doctor import OPENROUTER, READY, runtime


def nobody(request: Request, timeout: float) -> bytes:
    raise AssertionError("nothing is sent")


def printed(result: doctor.Probe, capsys: pytest.CaptureFixture[str], secret: str = "sk-secret") -> dict:
    doctor.report(result, Redactor([secret]))
    return json.loads(capsys.readouterr().out)


def test_each_sentence_of_the_bridge_is_printed_as_before_with_its_code_beside_it(capsys: pytest.CaptureFixture[str]) -> None:
    refused = Message("failed.keyRefused")
    result = doctor.Probe(runtime="ImportError: x", model=Message("failed.setKey", variable="V", provider="P"), ping=Ping(ok=False, reason=refused),
                          local_model={"agent": True, "reason": Message("failed.localNoModel", variable="V"), "stream": None},
                          packages=Message("setup.mayNotPause", names="libXss.so.1"))
    line = printed(result, capsys)
    assert line == {
        "runtime": "ImportError: x", "model": "Set V to use the P provider.",
        "ping": {"ok": False, "reason": str(refused), "say": {"reason": {"code": "failed.keyRefused", "values": {}}}},
        "local_model": {"agent": True, "reason": str(result.local_model["reason"]), "stream": None,
                        "say": {"reason": {"code": "failed.localNoModel", "values": {"variable": "V"}}}},
        "packages": "openSkydive may not pause when you use the mouse or keyboard: libXss.so.1 not found",
        "say": {"model": {"code": "failed.setKey", "values": {"variable": "V", "provider": "P"}},
                "packages": {"code": "setup.mayNotPause", "values": {"names": "libXss.so.1"}}},
    }


def test_a_sentence_with_a_key_in_it_is_printed_without_its_code(capsys: pytest.CaptureFixture[str]) -> None:
    line = printed(doctor.Probe(None, Message("failed.setKey", variable="sk-secret", provider="P"), None), capsys, "sk-secret")
    assert "sk-secret" not in json.dumps(line) and "say" not in line


def test_an_error_of_the_bridges_own_keeps_its_code() -> None:
    assert probe(False, {**OPENROUTER, "OPENSKYDIVE_PROVIDER": "nope"}, READY, nobody).model.code == "failed.unknownProvider"
    unusable = probe(False, OPENROUTER, runtime("no helper"), nobody).runtime
    assert (unusable, unusable.code) == ("The agent's native helper is not usable: no helper", "setup.helperUnusable")


@pytest.mark.parametrize(("answer", "said"), [
    (b"<html>proxy login</html>", "https://openrouter.ai/api/v1 did not send a chat answer: <html>proxy login</html>"),
    (b"line one\nline two", "https://openrouter.ai/api/v1 did not send a chat answer: line one"), (b"", "https://openrouter.ai/api/v1 did not send a chat answer:"),
])
def test_a_ping_that_got_no_chat_answer_says_so_in_one_line_with_its_code(answer: bytes, said: str) -> None:
    reason = probe(True, OPENROUTER, READY, lambda request, timeout: answer).ping.reason
    assert (reason, reason.code) == (said, "setup.noChatAnswer")


def test_a_ping_that_reached_nobody_says_so_with_its_code_and_the_systems_words() -> None:
    def unreached(request: Request, timeout: float) -> bytes:
        raise OSError("Connection refused")

    reason = probe(True, OPENROUTER, READY, unreached).ping.reason
    assert (reason, reason.code) == ("Couldn't reach https://openrouter.ai/api/v1: Connection refused", "setup.unreached")
    assert reason.values["why"] == "Connection refused"


def test_a_connection_that_failed_and_the_speech_models_say_which_sentence_it_is(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    async def refused(provider: str, env: object) -> str:
        return Message("voiceLink.badKey", provider="OpenAI")

    monkeypatch.setattr(voice_check, "problem", refused)
    voice_check.main(["openai"])
    line = json.loads(capsys.readouterr().out)
    assert line == {"problem": "OpenAI refused the key. Paste a new one, or check that it may use this voice.",
                    "say": {"problem": {"code": "voiceLink.badKey", "values": {"provider": "OpenAI"}}}}
    monkeypatch.setenv("OPENSKYDIVE_VOICE_MODEL", "/nowhere")
    voice_models.main([], lambda url: pytest.fail("nothing is fetched"))
    line = json.loads(capsys.readouterr().out)
    assert line["problem"] == "OPENSKYDIVE_VOICE_MODEL is set, but there is no speech model at its path."
    assert line["say"] == {"problem": {"code": "setup.noVoiceModel", "values": {"variable": "OPENSKYDIVE_VOICE_MODEL"}}}
    assert voice_models.main(["--download"], lambda url: pytest.fail("nothing is fetched")) == 1
    line = json.loads(capsys.readouterr().out)
    assert (line["error"], line["say"]["error"]["code"]) == ("OPENSKYDIVE_VOICE_MODEL is set, but there is no speech model at its path.", "setup.noVoiceModel")
