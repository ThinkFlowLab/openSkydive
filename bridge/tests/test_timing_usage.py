"""The run log's model calls: which model answered, its tokens and the generation id, and no words."""

import json
from types import SimpleNamespace

import pytest

pytest.importorskip("openjiuwen")

from openjiuwen.core.foundation.llm.schema.message import AssistantMessage, UsageMetadata  # noqa: E402

from openskydive_bridge.jiuwen_rails import TimingRail  # noqa: E402
from openskydive_bridge.run_log import RunLog  # noqa: E402


async def test_a_model_call_logs_its_model_tokens_and_generation_but_no_words(tmp_path):
    log = RunLog.start(tmp_path)
    rail = TimingRail(lambda: log)
    reply = AssistantMessage(
        content="The secret reply text", reasoning_content="secret thoughts",
        usage_metadata=UsageMetadata(input_tokens=18209, output_tokens=179, reasoning_tokens=120, cache_tokens=18000),
        response_id="gen-123", response_model="qwen/qwen4-35b-a3b",
        provider_metadata={"provider": "Alibaba"})
    ctx = SimpleNamespace(inputs=SimpleNamespace(response=reply))
    await rail.before_invoke(ctx)
    await rail.before_model_call(ctx)
    await rail.after_model_call(ctx)
    text = log.path.read_text()
    ended = [json.loads(line) for line in text.splitlines()][-1]
    assert ended["event"] == "model_call_ended" and ended["n"] == 1 and "ms" in ended
    assert ended["model"] == "qwen/qwen4-35b-a3b" and ended["generation"] == "gen-123"
    assert ended["provider"] == "Alibaba"
    assert (ended["prompt_tokens"], ended["completion_tokens"]) == (18209, 179)
    assert (ended["reasoning_tokens"], ended["cached_tokens"]) == (120, 18000)
    assert "secret" not in text


async def test_a_model_call_with_no_usage_logs_its_time_only(tmp_path):
    log = RunLog.start(tmp_path)
    rail = TimingRail(lambda: log)
    ctx = SimpleNamespace(inputs=SimpleNamespace(response=None))
    await rail.before_model_call(ctx)
    await rail.after_model_call(ctx)
    ended = json.loads(log.path.read_text().splitlines()[-1])
    assert set(ended) == {"event", "t_ms", "n", "ms"}
