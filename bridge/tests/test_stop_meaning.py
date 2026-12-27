"""What the model that runs tasks is asked about a stop, and what counts as its answer."""
import json

import pytest

from openskydive_bridge import doctor, stop_meaning
from openskydive_bridge.stop_meaning import END, OTHER, UNSURE

KEY = "test-key-not-real"
OPENROUTER = {"OPENROUTER_API_KEY": KEY}
ANTHROPIC = {"OPENSKYDIVE_PROVIDER": "anthropic", "OPENSKYDIVE_MODEL": "claude-haiku-5-5", "ANTHROPIC_API_KEY": KEY}


def chat(text):
    return json.dumps({"choices": [{"message": {"content": text}}]}).encode()


@pytest.mark.parametrize("words, listed, meant", [
    ("把计算器关掉。", "CLOSE: 把计算器关掉", OTHER),
    ("Close the calculator.", "CLOSE: close the calculator.", OTHER),
    ("别做了", "ASSISTANT: 别做了", END),
    ("把计算器关了，然后别做了", "CLOSE: 把计算器关了\nASSISTANT: 然后别做了", END),
    ("把计算器关了，然后别做了", "CLOSE: 把计算器关了", UNSURE),  # it left a part out
    ("关掉音乐其他的都取消", "CLOSE: 关掉音乐\nCLOSE: 其他的都取消", UNSURE),
    ("把它关掉", "UNCLEAR: 把它关掉", UNSURE),
    ("把计算器关掉", "It is a request to close an app.", UNSURE),
    ("把计算器关掉", "", UNSURE),
    ("把计算器关掉", None, UNSURE)])
def test_only_one_part_that_is_the_whole_sentence_is_for_something_else(words, listed, meant):
    assert stop_meaning.verdict(chat(listed), words) == meant


@pytest.mark.parametrize("env, answer", [
    (OPENROUTER, chat("CLOSE: 把计算器关掉")),
    (ANTHROPIC, json.dumps({"content": [{"type": "thinking", "thinking": "x"}, {"type": "text", "text": "CLOSE: 把计算器关掉"}]}).encode())])
async def test_the_sentence_alone_goes_to_the_model_that_runs_tasks(monkeypatch, env, answer):
    sent = []
    monkeypatch.setattr(doctor, "send_request", lambda request, timeout: sent.append(request) or answer)
    assert await stop_meaning.asks(env)("把计算器关掉") == OTHER
    body = json.loads(sent[0].data)
    said = [message for message in body["messages"] if message["role"] == "user"]
    assert [json.loads(message["content"]) for message in said] == [{"sentence": "把计算器关掉"}]
    assert KEY not in sent[0].full_url and KEY not in sent[0].data.decode()


@pytest.mark.parametrize("env", [{}, {**OPENROUTER, "OPENSKYDIVE_PROVIDER": "no such"}])
async def test_a_model_that_cannot_be_asked_is_unsure(monkeypatch, env):
    monkeypatch.setattr(doctor, "send_request", lambda *_: pytest.fail("asked"))
    assert await stop_meaning.asks(env)("把计算器关掉") == UNSURE


async def test_a_failure_is_unsure_and_the_log_has_neither_the_words_nor_the_key(monkeypatch, caplog):
    def fails(*_):
        raise OSError(f"{KEY} 把计算器关掉")

    monkeypatch.setattr(doctor, "send_request", fails)
    assert await stop_meaning.asks(OPENROUTER)("把计算器关掉") == UNSURE
    assert KEY not in caplog.text and "计算器" not in caplog.text and "OSError" in caplog.text
