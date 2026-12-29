"""The run log's model calls: which model answered, its tokens and the generation id, and no words."""

import json
from types import SimpleNamespace

import pytest

pytest.importorskip("openjiuwen")

from openjiuwen.core.foundation.llm.schema.message import AssistantMessage, UsageMetadata  # noqa: E402

from openskydive_bridge.authorizer import SHORTCUT_REFUSED  # noqa: E402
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
    text = log.path.read_text(encoding="utf-8")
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
    ended = json.loads(log.path.read_text(encoding="utf-8").splitlines()[-1])
    assert set(ended) == {"event", "t_ms", "n", "ms"}


@pytest.mark.parametrize("said, kind", (
    ("ComputerUseError: [application]: Application selector has no unique match: 秘密文档", "app_name"),
    ("Not run: this code uses what computer_use code may not use here. line 1: `from computer_use import ...` is not "
     "allowed: secret", "import_computer_use"),
    ("Not run: this code uses what computer_use code may not use here. line 1: `import secretlib` is not allowed: x",
     "import_other"),
    ("NameError: name 'secret' is not defined", "python"),
    ("ComputerUseError: this backend does not provide a metadata-only visible window catalogue", "unsupported"),
    ("Not run: this code names an element number, and no read of its app", "stale_number"),
    ("Not run: the user chose Skip. Do something else, or finish.", "not_run"),
    ("ComputerUseError: key [Window 0 / secret]: this window cannot receive the shortcut as one unit. The shortcut was not sent. "
     "Use its menu or button.\nEffect: none", "shortcut_not_sent"),
    ("ComputerUseError: key [Window 0 / secret]: this window cannot receive Ctrl, Alt, Shift or Win now, so the shortcut was not sent; "
     "try again", "shortcut_not_sent"),
    ("ComputerUseError: key [Window 0 / secret]: real keys go only to a browser or a Windows app that is in front; the key was not sent",
     "shortcut_not_sent"),
    (SHORTCUT_REFUSED, "shortcut_not_sent"),
    ("ComputerUseError: insert [Window 0 / secret]: the document shows no change before its caret", "driver"),
    ("ComputerUseError: insert [Window 0 / secret]: the control changed\nThe shortcut was not sent.", "driver"),
    ("something secret", "other")))
async def test_a_failed_tool_call_logs_the_kind_of_its_error_and_none_of_its_words(tmp_path, said, kind):
    log = RunLog.start(tmp_path)
    rail = TimingRail(lambda: log)
    result = SimpleNamespace(success=False, data={"content": said}, error=said)
    ctx = SimpleNamespace(inputs=SimpleNamespace(tool_name="computer_use", tool_result=result, tool_msg=None), extra={})
    await rail.before_tool_call(ctx)
    await rail.after_tool_call(ctx)
    text = log.path.read_text(encoding="utf-8")
    assert json.loads(text.splitlines()[-1])["error"] == kind
    assert "secret" not in text and "秘密" not in text


async def test_a_tool_call_that_went_well_logs_no_error(tmp_path):
    log = RunLog.start(tmp_path)
    rail = TimingRail(lambda: log)
    result = SimpleNamespace(success=True, data={"content": "a window that says NameError: x"}, error=None)
    ctx = SimpleNamespace(inputs=SimpleNamespace(tool_name="computer_use", tool_result=result, tool_msg=None), extra={})
    await rail.before_tool_call(ctx)
    await rail.after_tool_call(ctx)
    assert "error" not in json.loads(log.path.read_text(encoding="utf-8").splitlines()[-1])
