"""What OpenAI is asked (model_config.for_provider), in the agent's requests and in the setup check's."""

import json
from types import SimpleNamespace

import pytest

from openskydive_bridge.doctor import _request
from openskydive_bridge.model_config import MAX_OUTPUT_TOKENS, for_provider, from_env

BODY = {"model": "m", "max_tokens": 500}


def env_for(provider: str, model: str) -> dict[str, str]:
    return {"OPENSKYDIVE_PROVIDER": provider, "OPENSKYDIVE_MODEL": model,
            "OPENAI_API_KEY": "k", "OPENROUTER_API_KEY": "k", "ANTHROPIC_API_KEY": "k"}


@pytest.mark.parametrize("model", ["gpt-6.1-terra", "gpt-6-luna", "gpt-5.4", "gpt-5.10-mini", "gpt-6-2026-09-01",
                                   " GPT-6.1-Terra ", "ft:gpt-6.1-terra:my-org::abc", "ft:gpt-5.4:my-org"])
def test_openai_models_that_call_tools_in_chat_only_without_reasoning_are_asked_for_none(model):
    assert for_provider(from_env(env_for("openai", model)), BODY) == {
        "model": "m", "max_completion_tokens": 500, "reasoning_effort": "none"}


@pytest.mark.parametrize("model", ["gpt-4.1-mini", "gpt-5.3", "gpt-5-2025-08-07", "o4-mini", "my-gpt-6",
                                   "ft:gpt-4.1-mini:my-org::abc"])
def test_other_openai_models_get_the_limit_alone(model):
    assert for_provider(from_env(env_for("openai", model)), BODY) == {"model": "m", "max_completion_tokens": 500}


def test_a_request_without_a_limit_gets_none():
    assert for_provider(from_env(env_for("openai", "gpt-4.1-mini")), {"model": "m"}) == {"model": "m"}


@pytest.mark.parametrize(("provider", "model"), [
    ("openrouter", "openai/gpt-6.1-terra"), ("anthropic", "claude-haiku-5-5"), ("ollama", "gpt-6.1-terra")])
def test_other_providers_are_sent_the_request_as_it_is(provider, model):
    assert for_provider(from_env(env_for(provider, model)), BODY) == BODY


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize(("per_call", "limit"), [({}, MAX_OUTPUT_TOKENS), ({"max_tokens": 70}, 70)])
async def test_the_agent_sends_openai_a_request_with_tools_it_accepts(stream, per_call, limit):
    pytest.importorskip("openjiuwen")
    import httpx2
    import openai
    from openjiuwen.core.foundation.llm import UserMessage

    from openskydive_bridge.real_agent import RealAgent

    sent = []

    def handle(request):
        sent.append(json.loads(request.content))
        choice = {"index": 0, "finish_reason": "stop"}
        reply = {"id": "r", "created": 0, "model": "m"}
        said = {"role": "assistant", "content": "ok"}
        if stream:
            chunk = {**reply, "object": "chat.completion.chunk", "choices": [{**choice, "delta": said}]}
            return httpx2.Response(200, text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n",
                                   headers={"content-type": "text/event-stream"})
        return httpx2.Response(200, json={**reply, "object": "chat.completion", "choices": [{**choice, "message": said}]})

    env = env_for("openai", "gpt-6.1-terra")
    model = RealAgent(env)._model(from_env(env))
    client = openai.AsyncOpenAI(api_key="test", base_url="https://api.openai.com/v1", max_retries=0,
                                http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handle)))
    model._client._create_async_openai_client = lambda timeout: client
    tool = {"type": "function", "function": {"name": "click", "description": "Click", "parameters": {"type": "object"}}}
    asked = dict(messages=[UserMessage(content="hi")], tools=[tool], **per_call)
    if stream:
        assert [chunk async for chunk in model.stream(**asked)]
    else:
        await model.invoke(**asked)
    [body] = sent
    assert body["max_completion_tokens"] == limit and body["reasoning_effort"] == "none"
    assert body["tools"][0]["function"]["name"] == "click" and "max_tokens" not in body


@pytest.mark.parametrize("model", ["gpt-6.1-terra", "gpt-4.1-mini"])
def test_openjiuwen_still_refuses_an_openai_reply_cut_off_at_the_limit(model):
    pytest.importorskip("openjiuwen")
    from openjiuwen.core.foundation.llm import AssistantMessage
    from openjiuwen.core.single_agent.agents.react_agent import ReActAgent

    from openskydive_bridge.real_agent import RealAgent

    env = env_for("openai", model)
    config = SimpleNamespace(model_config_obj=RealAgent(env)._model(from_env(env)).model_config)
    limited = ReActAgent._has_configured_output_limit(SimpleNamespace(_config=config))
    cut = AssistantMessage(content="The total is", finish_reason="length")
    with pytest.raises(Exception, match="output limit"):
        ReActAgent._raise_for_model_response_error(cut, configured_output_limit=limited)


def test_the_setup_check_asks_openai_the_same_way():
    env = env_for("openai", "gpt-6.1-terra")
    data = _request(from_env(env), env).data
    assert isinstance(data, bytes)
    body = json.loads(data)
    assert body["max_completion_tokens"] <= 32 and body["reasoning_effort"] == "none" and "max_tokens" not in body
