"""Every sentence of the bridge's own about a failed task says which one it is, for a page in another language."""

import json
from types import SimpleNamespace

import pytest

from openskydive_bridge import agent_choice, chat_wire, live_brain, model_config, protocol
from openskydive_bridge.failure import reason_for
from openskydive_bridge.instant_agent import _error_text
from openskydive_bridge.messages import Message, says
from openskydive_bridge.openjiuwen_shapes import AgentFailed
from openskydive_bridge.real_agent import NOT_INSTALLED
from openskydive_bridge.redact import Redactor
from openskydive_bridge.run import Run
from openskydive_bridge.task_outcome import app_blocker
from openskydive_bridge.textedit_save import TextEditSave

ADDRESS = "https://openrouter.ai/settings/credits"


def with_body(text, message):
    error = RuntimeError(text)
    error.body = {"error": {"message": message}}
    return error


def raised(call, *args):
    with pytest.raises(Exception) as caught:
        call(*args)
    return caught.value


@pytest.mark.parametrize(("error", "code", "values"), [
    (RuntimeError("AgentError"), "failed.agentStopped", {}),
    (RuntimeError("Error code: 402 - Payment Required"), "failed.noCredits", {}),
    (RuntimeError(f"Error code: 402 - more credits: {ADDRESS}"), "failed.noCreditsAt", {"address": ADDRESS}),
    (RuntimeError("Error code: 429 - Rate limit exceeded"), "failed.busy", {}),
    (RuntimeError("maximum context length is 128000 tokens"), "failed.contextFull", {}),
    (RuntimeError("Error code: 404 - No endpoints found for x"), "failed.notAvailable", {}),
    (with_body("Error code: 404 - No endpoints found for x", "Retired."), "failed.notAvailableSaid", {"said": "Retired."}),
    (RuntimeError("404 Not Found for url 'https://a.test/v1/messages'"), "failed.notOffered", {}),
    (with_body("404 Not Found for url 'https://a.test/v1/messages'", "No."), "failed.notOfferedSaid", {"said": "No."}),
    (RuntimeError("HTTP 413 Payload Too Large"), "failed.tooLarge", {}),
    (RuntimeError("a signature of thinking is bound to a different conversation"), "failed.reasoningRefused", {}),
    (RuntimeError("thinking-binding-controls is not permitted"), "failed.thinkingRefused", {}),
])
def test_a_provider_error_the_bridge_knows_has_a_code(error, code, values):
    reason = reason_for(error)
    assert isinstance(reason, Message) and (reason.code, dict(reason.values)) == (code, values)


@pytest.mark.parametrize("text", ["Bad tool name", "The provider said: Paused", "x" * 3000, "模型出错了", "خطأ في النموذج"])
def test_anyone_elses_words_have_none(text):
    assert reason_for(RuntimeError(text)) == text and not isinstance(reason_for(RuntimeError(text)), Message)


@pytest.mark.parametrize(("error", "code"), [
    (lambda: raised(model_config.resolve, "openai", "m", {}), "failed.setKey"),
    (lambda: raised(model_config.resolve, "custom", "m", {}), "failed.noAddress"),
    (lambda: raised(model_config.resolve, "nobody", "m", {}), "failed.unknownProvider"),
    (lambda: raised(model_config.gateway, {model_config.GATEWAY_VARIABLE: "http://a.test"}), "failed.badAddress"),
    (lambda: raised(chat_wire.ChatWire, {model_config.CUSTOM_BASE_VARIABLE: "https://a.test"}), "failed.localOnly"),
    (lambda: raised(chat_wire.ChatWire, {model_config.CUSTOM_BASE_VARIABLE: "http://127.0.0.1:1/v1"}), "failed.localNoModel"),
    (lambda: raised(agent_choice.chosen, {agent_choice.AGENT_VARIABLE: "x"}), "failed.unknownAgent"),
    (lambda: raised(live_brain.chosen, {live_brain.BRAIN_VARIABLE: "x"}), "failed.unknownBrain"),
])
def test_an_error_the_bridge_raises_itself_keeps_its_code_through_a_wrapper(error, code):
    inner = error()
    outer = RuntimeError("AgentError")
    outer.__cause__ = inner
    for each in (inner, outer):
        assert reason_for(each).code == code and reason_for(each) == str(inner)


@pytest.mark.parametrize("request_words", ["给微信里的小王输入草稿，不要发送", "Type a draft to Mara in WeChat, do not send"])
def test_what_an_app_shows_is_told_in_english_with_its_code_whatever_the_request_is_in(request_words):
    seen = {"content": [{"type": "text", "text": 'App: "WeChat"\nTree: full\n1 textbox Message, Value: '}]}
    reason = app_blocker(request_words, seen)
    assert reason == "The WeChat message box is empty. Check the recipient and draft." and reason.code == "failed.wechatEmpty"


@pytest.mark.parametrize(("state", "code"), [
    ({"blocked": True}, "failed.saveDenied"), ({"sheet": True}, "failed.savePlace"),
    ({"sheet": True, "verified": True}, "failed.saveText"),
])
def test_a_save_that_could_not_be_checked_says_which(state, code):
    save = TextEditSave("/tmp/a.txt", {"/tmp/a.txt"}, "write “x” to /tmp/a.txt")
    for name, value in state.items():
        setattr(save, name, value)
    assert save.failure().code == code


@pytest.mark.parametrize(("acted", "code"), [(False, "after.nothingChanged"), (True, "after.mayHaveChanged")])
def test_a_failed_run_says_what_it_left_behind(acted, code):
    sent = []
    run = Run("t1", sent.append)
    if acted:
        run.heard("tool_call", {"arguments": {"code": "app.click(1, 2)", "title": "Click"}})
    run.failed(RuntimeError("Model refused"))
    assert says(sent[-1].fields) == {"detail": {"code": code, "values": {}}}


def test_a_key_in_the_providers_words_takes_the_code_with_it():
    secret = "sk-secret-0123456789"
    reason = Message("failed.notAvailableSaid", said=secret)
    line = protocol.encode_event(protocol.Event("failed", {"task": "t", "reason": reason, "detail": ""}), Redactor([secret]).scrub)
    assert secret not in line and "say" not in json.loads(line)


def test_a_tool_that_says_nothing_has_a_code_and_one_that_does_keeps_its_words():
    sent = []
    Run("t1", sent.append).heard("tool_error", {})
    Run("t2", sent.append).heard("tool_error", {"error": "The driver went away"})
    assert [says(event.fields)["detail"]["code"] for event in sent] == ["after.mayHaveChanged"] * 2
    assert [says(event.fields).get("reason", SimpleNamespace(get=lambda _: None)).get("code") for event in sent] == ["failed.toolStopped", None]


def test_the_bridges_own_sentence_is_told_and_not_what_a_library_said_below_it():
    try:
        try:
            raise ImportError("No module named 'computer_use_mcp'")
        except ImportError as below:
            raise AgentFailed(NOT_INSTALLED) from below
    except AgentFailed as error:
        assert reason_for(error) == "The computer-use agent is not installed" and reason_for(error).code == "failed.notInstalled"


async def test_a_local_server_that_is_not_there_is_told_with_what_to_do():
    wire = chat_wire.ChatWire({model_config.CUSTOM_BASE_VARIABLE: "http://127.0.0.1:9/v1", model_config.MODEL_VARIABLE: "m"})
    await wire.open("", ())
    with pytest.raises(chat_wire.ModelNotRunning) as gone:
        await wire._ask()
    reason = reason_for(gone.value)
    assert reason.code == "failed.localNotRunning" and dict(reason.values) == {"place": "127.0.0.1:9", "variable": model_config.CUSTOM_BASE_VARIABLE}


@pytest.mark.parametrize(("content", "text", "code"), [((), "The instant desktop action failed.", "failed.instantFailed"),
                                                       (({"text": "Error: gone\nnow"},), "Error: gone now", None)])
def test_a_shortcut_that_failed_says_what_the_driver_said_or_that_it_failed(content, text, code):
    said = _error_text(content)
    assert said == text and getattr(said, "code", None) == code
