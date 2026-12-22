"""The provider's prompt cache is warmed again before a likely task once it may have expired (prompt_cache.py): the
request's own head (its system message and tools, as last sent) goes once more with "." and one output token, so the
task's first call reads that head from the cache instead of reading it anew."""

import asyncio
import json

import pytest

pytest.importorskip("openjiuwen")
import httpx2  # noqa: E402
import openai  # noqa: E402
from openjiuwen.core.foundation.llm import SystemMessage, UserMessage  # noqa: E402

from openskydive_bridge.model_config import from_env  # noqa: E402
from openskydive_bridge.prompt_cache import PRIME_AFTER_S, CacheKeeper  # noqa: E402
from openskydive_bridge.real_agent import RealAgent  # noqa: E402

TOOLS = [{"type": "function", "function": {"name": "computer_use", "description": "Run code.",
                                           "parameters": {"type": "object", "properties": {"code": {"type": "string"}}}}}]


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def model_and_requests(keeper, fails=False):
    sent = []

    def handle(request):
        sent.append(json.loads(request.content))
        if fails and len(sent) > 1:
            return httpx2.Response(500, json={"error": {"message": "down"}})
        return httpx2.Response(200, json={"id": "r", "object": "chat.completion", "created": 0, "model": "m", "choices": [
            {"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}]})

    env = {"OPENROUTER_API_KEY": "k", "OPENSKYDIVE_MODEL": "anthropic/claude-haiku-5.5"}
    settings = from_env(env)
    model = RealAgent(env)._model(settings)
    client = openai.AsyncOpenAI(api_key="test", base_url=settings.api_base, max_retries=0,
                                http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handle)))
    model._client._create_async_openai_client = lambda timeout: client
    keeper.install(model)
    return model, sent


async def task_call(model):
    await model.invoke([SystemMessage(content="You operate apps."), UserMessage(content="Open Notes")], tools=TOOLS)


async def test_the_head_last_sent_goes_again_once_the_cache_may_have_expired():
    clock = Clock()
    keeper = CacheKeeper(clock=clock)
    model, sent = model_and_requests(keeper)
    await task_call(model)
    assert keeper.prime() is None  # just sent: the cache is warm
    clock.now += PRIME_AFTER_S + 1
    await keeper.prime()
    first, primed = sent
    assert primed["messages"][0] == first["messages"][0] and primed["tools"] == first["tools"]  # the same head
    (asked,) = primed["messages"][1:]
    assert asked["role"] == "user" and [part["text"] for part in asked["content"]] == ["."]
    assert primed["max_tokens"] == 1
    assert "Open Notes" not in json.dumps(primed)  # nothing of a task: only the head every task starts with
    assert keeper.prime() is None  # warm again


async def test_nothing_is_sent_before_a_first_call_and_a_failed_warming_is_only_logged():
    clock = Clock()
    keeper = CacheKeeper(clock=clock)
    model, sent = model_and_requests(keeper, fails=True)
    assert keeper.prime() is None and sent == []  # no head to send yet
    await task_call(model)
    clock.now += PRIME_AFTER_S + 1
    await keeper.prime()  # the provider fails: no error comes out
    assert len(sent) == 2


async def test_one_warming_at_a_time():
    clock = Clock()
    keeper = CacheKeeper(clock=clock)
    model, sent = model_and_requests(keeper)
    await task_call(model)
    clock.now += PRIME_AFTER_S + 1
    one, two = keeper.prime(), keeper.prime()
    assert two is None
    await one
    assert len(sent) == 2


async def test_the_agent_warms_only_between_tasks():
    class Keeper:
        def __init__(self):
            self.asked = 0

        def prime(self):
            self.asked += 1

    agent = RealAgent({})
    agent._cache = Keeper()
    agent.prime()
    agent._runs = 1  # a task runs: its calls keep the cache warm
    agent.prime()
    assert agent._cache.asked == 1


async def test_only_task_requests_are_remembered():
    """A compaction call has another system message and no tools: warming it would warm the wrong head."""
    clock = Clock()
    keeper = CacheKeeper(clock=clock)
    model, sent = model_and_requests(keeper)
    await task_call(model)
    await model.invoke([SystemMessage(content="Summarise."), UserMessage(content="history")])
    clock.now += PRIME_AFTER_S + 1
    await keeper.prime()
    assert sent[-1]["messages"][0] == sent[0]["messages"][0]


def test_the_cache_is_warmed_only_where_requests_carry_cache_marks():
    from openskydive_bridge.real_agent import warms_cache

    assert warms_cache(from_env({"OPENROUTER_API_KEY": "k", "OPENSKYDIVE_MODEL": "anthropic/claude-haiku-5.5"}))
    assert not warms_cache(from_env({"OPENROUTER_API_KEY": "k", "OPENSKYDIVE_MODEL": "openai/gpt-5.5"}))
    assert warms_cache(from_env({"ANTHROPIC_API_KEY": "k", "OPENSKYDIVE_PROVIDER": "anthropic",
                                 "OPENSKYDIVE_MODEL": "claude-haiku-5-5"}))
    assert not warms_cache(from_env({"OPENSKYDIVE_PROVIDER": "ollama", "OPENSKYDIVE_MODEL": "qwen3-vl"}))
