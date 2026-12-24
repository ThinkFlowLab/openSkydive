"""How the output limit is asked for (model_config.output_request), in the agent's requests and in the setup check's."""

import json

import pytest

from openskydive_bridge.doctor import _request
from openskydive_bridge.model_config import MAX_OUTPUT_TOKENS, from_env, output_request


def env_for(provider: str, model: str) -> dict[str, str]:
    return {"OPENSKYDIVE_PROVIDER": provider, "OPENSKYDIVE_MODEL": model,
            "OPENAI_API_KEY": "k", "OPENROUTER_API_KEY": "k", "ANTHROPIC_API_KEY": "k"}


@pytest.mark.parametrize("model", ["gpt-6.1-terra", "gpt-6-luna", "gpt-5.4", "gpt-5.10-mini", "gpt-6-2026-09-01", " GPT-6.1-Terra "])
def test_openai_models_that_call_tools_in_chat_only_without_reasoning_are_asked_for_none(model):
    assert output_request(from_env(env_for("openai", model)), 500) == {
        "max_completion_tokens": 500, "reasoning_effort": "none"}


@pytest.mark.parametrize("model", ["gpt-4.1-mini", "gpt-5.3", "gpt-5-2025-08-07", "o4-mini", "my-gpt-6"])
def test_other_openai_models_get_the_limit_alone(model):
    assert output_request(from_env(env_for("openai", model)), 500) == {"max_completion_tokens": 500}


@pytest.mark.parametrize(("provider", "model"), [
    ("openrouter", "openai/gpt-6.1-terra"), ("anthropic", "claude-haiku-5-5"), ("ollama", "gpt-6.1-terra")])
def test_other_providers_keep_their_own_field(provider, model):
    assert output_request(from_env(env_for(provider, model)), 500) == {"max_tokens": 500}


async def test_the_agent_sends_openai_a_request_with_tools_it_accepts():
    pytest.importorskip("openjiuwen")
    import httpx2
    import openai
    from openjiuwen.core.foundation.llm import UserMessage

    from openskydive_bridge.real_agent import RealAgent

    sent = []

    def handle(request):
        sent.append(json.loads(request.content))
        return httpx2.Response(200, json={"id": "r", "object": "chat.completion", "created": 0, "model": "m", "choices": [
            {"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}]})

    env = env_for("openai", "gpt-6.1-terra")
    model = RealAgent(env)._model(from_env(env))
    client = openai.AsyncOpenAI(api_key="test", base_url="https://api.openai.com/v1", max_retries=0,
                                http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handle)))
    model._client._create_async_openai_client = lambda timeout: client
    tool = {"type": "function", "function": {"name": "click", "description": "Click", "parameters": {"type": "object"}}}
    await model.invoke([UserMessage(content="hi")], tools=[tool])
    [body] = sent
    assert body["max_completion_tokens"] == MAX_OUTPUT_TOKENS and body["reasoning_effort"] == "none"
    assert body["tools"][0]["function"]["name"] == "click" and "max_tokens" not in body


def test_the_setup_check_asks_openai_the_same_way():
    env = env_for("openai", "gpt-6.1-terra")
    data = _request(from_env(env), env).data
    assert isinstance(data, bytes)
    body = json.loads(data)
    assert body["max_completion_tokens"] <= 32 and body["reasoning_effort"] == "none" and "max_tokens" not in body
