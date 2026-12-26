"""A task's model calls on a ChatGPT plan, against a stand-in that takes and refuses what OpenAI's pages say it does."""

import asyncio
import json
import ssl
import sys
from collections.abc import Callable
from functools import reduce

import pytest

pytest.importorskip("openjiuwen")

import httpx  # noqa: E402
from socksio.exceptions import ProtocolError  # noqa: E402
from openjiuwen.core.foundation.llm import (AssistantMessage, BaseMessage, Model, SystemMessage, ToolCall, ToolMessage,  # noqa: E402
                                           UserMessage)

from openskydive_bridge import __main__ as bridge_main  # noqa: E402
from openskydive_bridge import chatgpt_client, model_config  # noqa: E402
from openskydive_bridge.failure import _KNOWN, reason_for  # noqa: E402
from openskydive_bridge.jiuwen_agent import JiuwenAgent  # noqa: E402
from openskydive_bridge.messages import _SENTENCES  # noqa: E402
from openskydive_bridge.plan_access import PlanAccess  # noqa: E402
from openskydive_bridge.plan_steps import TOOL_SCHEMA, InvalidStep, read_plan  # noqa: E402
from openskydive_bridge.protocol import Command, Event  # noqa: E402
from openskydive_bridge.real_agent import RealAgent  # noqa: E402

NOW = 1_790_000_000
PICTURE = "data:image/png;base64,iVBORw0KGgo="
OTHER_PICTURE = "data:image/jpeg;base64,/9j/4AAQ"
TOOLS = [{"type": "function", "function": {"name": "computer_use", "description": "Uses the computer.",
                                           "parameters": {"type": "object", "properties": {"code": {"type": "string"}}}}}]
# OpenAI's list for this route (preview-limitations, read 2026-12-26).
REFUSED_FIELDS = {"background", "conversation", "max_output_tokens", "max_tool_calls", "metadata", "moderation", "multi_agent", "prompt",
                  "prompt_cache_retention", "safety_identifier", "temperature", "top_logprobs", "top_p", "truncation", "user", "previous_response_id"}
ENV = {"OPENSKYDIVE_PROVIDER": "chatgpt", "OPENSKYDIVE_MODEL": "gpt-6.1-terra", "OPENAI_API_KEY": "sk-billed-by-the-call-0001",
       "OPENSKYDIVE_GATEWAY_URL": "https://gateway.example/v1", "OPENSKYDIVE_SERVER_URL": "https://server.example/v1"}
Json = dict[str, object]


def sse(*events: Json) -> bytes:
    return "".join(f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n" for event in events).encode()


def call_events(number: int, arguments: str) -> list[Json]:
    item = {"type": "function_call", "id": f"fc_{number}", "call_id": f"call_{number}", "name": "computer_use"}
    return [{"type": "response.output_item.added", "output_index": number, "item": {**item, "arguments": ""}},
            *({"type": "response.function_call_arguments.delta", "item_id": f"fc_{number}", "output_index": number, "delta": part}
              for part in (arguments[:5], arguments[5:])),
            {"type": "response.output_item.done", "output_index": number, "item": {**item, "arguments": arguments}}]


def text_event(text: str) -> Json:
    return {"type": "response.output_text.delta", "delta": text}


DONE: Json = {"type": "response.completed", "response": {"id": "r1", "usage": {"input_tokens": 10, "output_tokens": 2}}}


def answered(*events: Json) -> httpx.Response:
    return httpx.Response(200, content=sse(*events), headers={"content-type": "text/event-stream"})


def refused(status: int, code: str, **more: object) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": "OpenAI's own words", **more}})


def broken_off(event: str, code: str) -> httpx.Response:
    """``event``: "error" has the error in it, or its fields ("error, flat"): OpenAI's own libraries take both."""
    error = {"code": code, "message": "OpenAI's own words"}
    shapes: dict[str, Json] = {"response.failed": {"response": {"error": error}}, "error": {"error": error}, "error, flat": error}
    return answered(text_event("Half"), {"type": event.split(",")[0], **shapes[event]})


class OpenAI:
    """Gives the next answer to each request that this route may take."""

    def __init__(self, *answers: httpx.Response | Exception) -> None:
        self.answers = list(answers)
        self.sent: list[Json] = []
        self.waits: list[Json] = []
        self.tokens: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://api.openai.com/v1/responses"
        body = json.loads(request.content)
        assert not REFUSED_FIELDS & set(body) and body["store"] is False and body["stream"] is True
        assert all(item.get("role") != "system" for item in body["input"])
        self.sent.append(body)
        self.waits.append(request.extensions["timeout"])
        self.tokens.append(request.headers["authorization"].removeprefix("Bearer "))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class App:
    """The app's side of the plan: a token that lasts an hour, with a clock that the test moves."""

    def __init__(self) -> None:
        self.now = NOW
        self.given = 0
        self.problem = ""
        self.access = PlanAccess(self._asked, lambda: self.now)

    def _asked(self, event: Event) -> None:
        self.given += 1
        token = "" if self.problem else f"token-{self.given}"
        self.access.given(Command("model_access", {"id": event.fields["id"], "token": token, "expires_at": self.now + 3600, "problem": self.problem}))


@pytest.fixture
def plan(monkeypatch) -> Callable[..., tuple[Model, OpenAI, App]]:
    monkeypatch.setattr(chatgpt_client, "WAITS_S", (0.0, 0.0))
    monkeypatch.setattr(chatgpt_client, "direct", lambda _: True)

    def build(*answers: httpx.Response | Exception, agent: type[RealAgent] = RealAgent, **env: str) -> tuple[Model, OpenAI, App]:
        openai, app = OpenAI(*answers), App()
        monkeypatch.setattr(httpx, "AsyncHTTPTransport", lambda **_: httpx.MockTransport(openai))
        given = {**ENV, **env}
        return agent(given, plan_access=app.access)._model(model_config.from_env(given)), openai, app

    return build


async def ask(model: Model, messages: list[BaseMessage] | None = None, stream: bool = False) -> AssistantMessage:
    messages = messages or [UserMessage(content="Go")]
    if not stream:
        return await model.invoke(messages, tools=TOOLS)
    return reduce(lambda total, chunk: total + chunk, [chunk async for chunk in model.stream(messages, tools=TOOLS)])


async def failure(model: Model, stream: bool = False) -> str:
    with pytest.raises(Exception) as failed:  # noqa: B017 - openJiuwen's wrapper differs by version
        await ask(model, stream=stream)
    return reason_for(failed.value)


def logged(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.name == chatgpt_client.__name__]


BOTH = pytest.mark.parametrize("stream", [False, True], ids=["invoke", "stream"])


async def test_a_tool_keeps_its_optional_fields_optional(plan):
    """Without a word on it OpenAI makes every field required, and a plan with every field in it is refused."""
    run_plan = {"type": "function", "function": {"name": "run_plan", "description": "Runs steps.", "parameters": TOOL_SCHEMA}}
    model, openai, _ = plan(answered(DONE))
    await model.invoke([UserMessage(content="Go")], tools=[*TOOLS, run_plan])
    sent = openai.sent[0]["tools"]
    assert [tool["strict"] for tool in sent] == [False, False] and sent[1]["parameters"] == TOOL_SCHEMA
    step = {"kind": "key", "title": "Select all", "text": "cmd+a", "expect": {"kind": "none"}}
    assert read_plan({"app": "Notes", "steps": [step]}, "").steps
    with pytest.raises(InvalidStep):
        read_plan({"app": "Notes", "steps": [{"element": 0, "label": "", "at": [0, 0], "direction": "down", "pages": 1, "seconds": 1, **step}]}, "")


@pytest.mark.parametrize("agent", [RealAgent, JiuwenAgent])
async def test_both_agents_ask_openai_with_the_plans_token_and_never_with_a_key(plan, agent):
    model, openai, _ = plan(answered(text_event("Done."), DONE), agent=agent)
    assert (await ask(model)).content == "Done."
    assert openai.tokens == ["token-1"] and openai.sent[0]["model"] == "gpt-6.1-terra"
    assert openai.sent[0]["reasoning"] == {"effort": "low"}
    assert [tool["name"] for tool in openai.sent[0]["tools"]] == ["computer_use"]


async def test_the_reasoning_effort_can_be_chosen_or_left_to_the_model(plan):
    for effort, sent in (("high", {"effort": "high"}), ("default", None)):
        model, openai, _ = plan(answered(DONE), OPENSKYDIVE_REASONING=effort)
        await ask(model)
        assert openai.sent[0].get("reasoning") == sent


def looked(number: int, *content: Json) -> list[BaseMessage]:
    call = ToolCall(id=f"call_{number}", type="function", name="computer_use", arguments='{"code":"1"}')
    return [AssistantMessage(content="", tool_calls=[call]), ToolMessage(content=list(content), tool_call_id=f"call_{number}")]


async def test_the_conversation_reaches_the_model_whole_and_in_order(plan):
    model, openai, _ = plan(answered(DONE))
    two = [ToolCall(id=f"call_{n}", type="function", name="computer_use", arguments="{}") for n in (2, 3)]
    await ask(model, [
        SystemMessage(content="You use the computer."), SystemMessage(content="Be brief."),
        UserMessage(content=[{"type": "text", "text": "Like this"}, {"type": "image_url", "image_url": {"url": PICTURE}}]),
        *looked(1, {"type": "text", "text": "a tree"}, {"type": "image_url", "image_url": {"url": OTHER_PICTURE}}),
        SystemMessage(content="The person paused."),
        AssistantMessage(content="Two more.", tool_calls=two),
        ToolMessage(content=[{"type": "image_url", "image_url": {"url": PICTURE}}], tool_call_id="call_2"),
        ToolMessage(content="plain", tool_call_id="call_3"), UserMessage(content="Go on")])
    sent = openai.sent[0]
    assert sent["instructions"] == "You use the computer.\n\nBe brief."
    text = lambda words: {"type": "input_text", "text": words}  # noqa: E731
    shown = lambda url: {"type": "input_image", "image_url": url}  # noqa: E731
    made = lambda n, arguments: {"type": "function_call", "call_id": f"call_{n}", "name": "computer_use", "arguments": arguments}  # noqa: E731
    gave = lambda n, words: {"type": "function_call_output", "call_id": f"call_{n}", "output": words}  # noqa: E731
    assert sent["input"] == [
        {"role": "user", "content": [text("Like this"), shown(PICTURE)]},
        made(1, '{"code":"1"}'), gave(1, "a tree"), {"role": "user", "content": [shown(OTHER_PICTURE)]},
        {"role": "developer", "content": [text("The person paused.")]},
        {"role": "assistant", "content": [{"type": "output_text", "text": "Two more."}]},
        made(2, "{}"), made(3, "{}"), gave(2, ""), gave(3, "plain"), {"role": "user", "content": [shown(PICTURE)]},
        {"role": "user", "content": [text("Go on")]}]


@BOTH
async def test_function_calls_come_back_whole_also_with_odd_line_ends_in_a_text(plan, stream):
    arguments = json.dumps({"code": "type('a\u2028b')"}, ensure_ascii=False)
    model, _, _ = plan(answered(*call_events(1, arguments), *call_events(2, "{}"), DONE))
    reply = await ask(model, stream=stream)
    assert [(call.id, call.name, call.arguments) for call in reply.tool_calls] == [("call_1", "computer_use", arguments), ("call_2", "computer_use", "{}")]


@pytest.mark.parametrize("cut", [answered(*call_events(1, "{}")), httpx.ReadError("gone"), httpx.ConnectError("no route")], ids=["ended early", "lost", "not reached"])
async def test_a_cut_reply_is_asked_for_again_and_none_of_it_is_used(plan, cut):
    model, openai, _ = plan(cut, answered(*call_events(2, "{}"), DONE))
    reply = await ask(model)
    assert [call.id for call in reply.tool_calls] == ["call_2"] and len(openai.sent) == 2


async def test_a_connection_that_cannot_be_made_is_told_in_plain_words(plan):
    model, openai, _ = plan(*(httpx.ConnectError("[Errno 8] nodename nor servname provided") for _ in range(3)))
    assert (await failure(model)).code == "chatgpt.unreached" and len(openai.sent) == 3
    model, openai, _ = plan(*(ProtocolError("Malformed reply") for _ in range(3)))  # a SOCKS proxy that answers nonsense
    assert (await failure(model)).code == "chatgpt.unreached" and len(openai.sent) == 3


@BOTH
async def test_openai_is_waited_for_once(plan, stream):
    model, openai, _ = plan(httpx.ReadTimeout("360 s"))
    assert (await failure(model, stream)).code == "chatgpt.unavailable" and len(openai.sent) == 1


async def test_a_connection_that_takes_too_long_is_made_again(plan):
    model, openai, _ = plan(httpx.ConnectTimeout("30 s"), answered(DONE))
    await ask(model)
    assert len(openai.sent) == 2


TEMPORARY = [{"code": "server_is_overloaded"}, {"code": "slow_down"}, {"code": "rate_limit_exceeded"}, {"code": "server_error"},
             {"code": "a_new_code", "type": "service_unavailable_error"}, {"code": None, "type": "server_error"}]


@pytest.mark.parametrize("error", TEMPORARY, ids=str)
async def test_a_reply_that_an_overloaded_server_ends_is_asked_for_again(plan, error):
    ended = answered(text_event("Half"), {"type": "response.failed", "response": {"error": {"message": "Our servers are overloaded.", **error}}})
    model, openai, _ = plan(ended, answered(text_event("Whole"), DONE))
    assert (await ask(model)).content == "Whole" and openai.sent[0] == openai.sent[1]
    model, openai, _ = plan(*[ended] * 3)
    assert (await failure(model)).code == "chatgpt.unavailable" and len(openai.sent) == 3


@BOTH
@pytest.mark.parametrize("status", [408, 500, 502, 503, 504, 520, 529])
async def test_a_server_that_fails_before_the_reply_is_asked_again(plan, status, stream):
    model, openai, _ = plan(refused(status, "a_new_code"), httpx.Response(status, text="<html>"), answered(text_event("Whole"), DONE))
    assert (await ask(model, stream=stream)).content == "Whole" and len(openai.sent) == 3


async def test_an_unknown_code_is_not_asked_again_and_is_in_the_log(plan, caplog):
    model, openai, _ = plan(broken_off("error", "a_new_code"))
    assert await failure(model) == "OpenAI's own words" and len(openai.sent) == 1
    assert logged(caplog) == ["OpenAI refused a call on the ChatGPT plan: HTTP 200, code a_new_code"]


@pytest.mark.parametrize("code", ["sk-proj 0001 as a code", "x" * 81, None])
async def test_the_log_has_no_code_that_is_not_shaped_like_one(plan, caplog, code):
    model, _, _ = plan(refused(400, code))
    await failure(model)
    assert logged(caplog) == ["OpenAI refused a call on the ChatGPT plan: HTTP 400, code none"]


async def test_a_reply_that_failed_without_a_reason_says_so(plan):
    model, _, _ = plan(answered({"type": "response.failed", "response": {"error": None}}))
    assert (await failure(model)).code == "chatgpt.unavailable"


async def test_a_late_refusal_of_an_older_token_leaves_the_newer_one(plan):
    first_asked, answer_first = asyncio.Event(), asyncio.Event()

    async def openai(request: httpx.Request) -> httpx.Response:
        if request.headers["authorization"] != "Bearer token-1":
            return answered(DONE)
        first_asked.set()
        await answer_first.wait()
        return refused(401, "subscription_sharing_invalid_user")

    model, _, app = plan()
    model._client._make_responses_transport(timeout=None)._make_client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(openai))
    slow = asyncio.create_task(ask(model))
    await first_asked.wait()
    app.access.refused("token-1")
    await ask(model)
    answer_first.set()
    await slow
    assert app.given == 2


@pytest.mark.parametrize("direct", [True, False], ids=["excepted", "proxy"])
async def test_one_checked_connection_is_kept_and_takes_the_proxy_unless_the_computer_excepts_openai(plan, monkeypatch, direct):
    model, openai, _ = plan(answered(DONE), answered(DONE))
    made: list[Json] = []
    monkeypatch.setattr(httpx, "AsyncHTTPTransport", lambda **given: made.append(given) or httpx.MockTransport(openai))
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:8080")
    monkeypatch.setattr(chatgpt_client, "direct", lambda address: direct and address == "https://api.openai.com/v1")
    for _ in range(2):
        await ask(model)
    [given] = made
    assert given["proxy"] == (None if direct else "http://proxy.example:8080") and given["limits"].keepalive_expiry == 60
    assert isinstance(given["verify"], ssl.SSLContext) and given["verify"].verify_mode == ssl.CERT_REQUIRED
    assert openai.waits == [{"connect": 30.0, **dict.fromkeys(("read", "write", "pool"), model._client.model_client_config.timeout)}] * 2


async def test_half_an_emoji_in_a_text_does_not_end_the_task(plan):
    model, openai, _ = plan(answered(DONE))
    await ask(model, [SystemMessage(content="Be \ud83d"), UserMessage(content="Go \ud83d")])
    assert len(openai.sent) == 1


def test_the_bridge_gives_its_agent_the_apps_token(monkeypatch):
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    app = App()
    agent = bridge_main._agent(bridge_main._arguments([]), None, app.access)
    assert agent._plan_access is app.access
    without = bridge_main._agent(bridge_main._arguments([]), None, None)
    with pytest.raises(AssertionError, match="token"):
        without._model(model_config.from_env(ENV))


def test_another_provider_works_when_openjiuwen_moves_what_only_the_plan_uses(monkeypatch):
    monkeypatch.delitem(sys.modules, "openskydive_bridge.chatgpt_client")
    monkeypatch.delattr("openjiuwen.core.foundation.llm.utils.responses_transport.OpenAIAccountResponsesTransport")
    env = {**ENV, "OPENSKYDIVE_PROVIDER": "openai"}
    assert RealAgent(env)._model(model_config.from_env(env)) is not None


async def test_a_reply_that_is_cut_each_time_fails_after_three_tries(plan):
    model, openai, _ = plan(*(answered(text_event("Half")) for _ in range(3)))
    assert (await failure(model)).code == "chatgpt.brokeOff" and len(openai.sent) == 3


@pytest.mark.parametrize("cut", [answered(text_event("Half")), broken_off("error", "subscription_sharing_invalid_user"),
                                 broken_off("error", "subscription_sharing_usage_unavailable")], ids=["lost", "token refused", "not there"])
async def test_a_stream_that_was_shown_in_part_is_not_asked_for_again(plan, cut):
    model, openai, _ = plan(cut)
    assert (await failure(model, stream=True)).code.startswith("chatgpt.") and len(openai.sent) == 1


@BOTH
async def test_a_call_is_made_three_times_at_most_whatever_fails_each_time(plan, stream):
    """The driver makes a stream again whose connection was lost, with tries of its own (install_stream_retry)."""
    busy, lost = refused(503, "a_new_code"), httpx.ConnectError("no route")
    for failures, told in (((busy, busy, lost), "chatgpt.unreached"), ((lost, lost, lost), "chatgpt.unreached"), ((lost, busy, busy), "chatgpt.unavailable")):
        model, openai, _ = plan(*failures)
        assert ((await failure(model, stream)).code, len(openai.sent)) == (told, 3)


@BOTH
async def test_a_refused_token_is_replaced_once(plan, stream):
    unknown = lambda: refused(401, "subscription_sharing_invalid_user")  # noqa: E731
    model, openai, app = plan(unknown(), answered(text_event("Done."), DONE), unknown(), unknown())
    assert (await ask(model, stream=stream)).content == "Done." and openai.tokens == ["token-1", "token-2"]
    assert (await failure(model, stream)).code == "chatgpt.notAccepted" and app.given == 3


async def test_a_token_that_ends_during_a_task_is_replaced_before_the_next_call(plan):
    model, openai, app = plan(*(answered(DONE) for _ in range(3)))
    for _ in range(3):
        await ask(model)
        app.now += 50 * 60
    assert openai.tokens == ["token-1", "token-1", "token-2"]


async def test_without_a_sign_in_no_request_is_made_and_the_apps_reason_is_told(plan):
    model, openai, app = plan()
    app.problem = "You are not signed in to ChatGPT."
    assert await failure(model) == app.problem and openai.sent == []


REFUSALS = [
    (429, "subscription_sharing_usage_limit_exceeded", "limit", 1), (403, "subscription_sharing_user_not_eligible", "notEligible", 1),
    (403, "chatpass_v2_scope_not_authorized", "planOff", 1), (403, "chatpass_v2_invalid_authorization_context", "planOff", 1),
    (400, "subscription_sharing_unsupported_capability", "unsupported", 1), (403, "subscription_sharing_route_not_supported", "unsupported", 1),
    (503, "subscription_sharing_usage_unavailable", "unavailable", 3), (503, "subscription_sharing_user_unavailable", "unavailable", 3),
    (429, "rate_limit_exceeded", "unavailable", 3),
]


@BOTH
@pytest.mark.parametrize(("status", "code", "told", "tries"), REFUSALS, ids=[f"{each[0]}-{each[1]}" for each in REFUSALS])
async def test_each_refusal_has_its_sentence_and_no_other_way_of_paying(plan, status, code, told, tries, stream):
    model, openai, _ = plan(*(refused(status, code, param="tools") for _ in range(tries)))
    reason = await failure(model, stream)
    assert (reason.code, len(openai.sent)) == (f"chatgpt.{told}", tries)
    assert "OpenAI's own words" not in reason and set(openai.tokens) == {"token-1"}


@BOTH
@pytest.mark.parametrize("event", ["response.failed", "error", "error, flat"])
async def test_a_limit_reached_in_the_middle_of_a_reply_is_told_as_one(plan, event, stream):
    model, openai, _ = plan(broken_off(event, "subscription_sharing_usage_limit_exceeded"))
    assert (await failure(model, stream)).code == "chatgpt.limit" and len(openai.sent) == 1


async def test_an_unsupported_request_names_the_field_or_else_the_code(plan):
    code = "subscription_sharing_unsupported_capability"
    for more, what in (({"param": "tools"}, "(tools)"), ({}, f"({code})")):
        model, _, _ = plan(refused(400, code, **more))
        assert what in await failure(model)


async def test_a_refusal_without_a_code_names_the_country_and_the_workspace(plan):
    model, _, _ = plan(httpx.Response(403, json={"detail": "no"}))
    assert (await failure(model)).code == "chatgpt.notAllowed"


async def test_any_other_error_keeps_openais_words_for_what_follows_from_them(plan):
    model, _, _ = plan(refused(400, "context_length_exceeded", message="Your input exceeds the context window of this model."))
    assert (await failure(model)).code == "failed.contextFull"
    model, _, _ = plan(refused(404, "model_not_found", message="The model gpt-9 does not exist."))
    assert (await failure(model)).code.startswith("failed.notAvailable")


async def test_a_request_that_is_too_large_is_sent_again_with_smaller_pictures(plan):
    from .test_screenshot_budget import picture

    model, openai, _ = plan(httpx.Response(413, text="too large"), answered(DONE))
    await ask(model, [UserMessage(content="Go"), *looked(1, picture((640, 360)))])
    first, second = (len(json.dumps(sent)) for sent in openai.sent)
    assert second < first


async def test_a_reply_cut_at_its_length_says_so(plan):
    model, _, _ = plan(answered(text_event("Half"), {"type": "response.incomplete", "response": {"incomplete_details": {"reason": "max_output_tokens"}}}))
    assert (await ask(model)).finish_reason == "length"


def test_no_sentence_about_the_plan_is_taken_for_one_about_a_key():
    sentences = _SENTENCES["chatgpt"].values()
    assert not [text for text in sentences for pattern, _ in _KNOWN if pattern.search(text)]
