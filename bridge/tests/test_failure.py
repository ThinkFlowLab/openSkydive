import sys
from types import SimpleNamespace

import pytest

from openskydive_bridge.failure import is_context_full, is_payload_too_large, reason_for

CREDITS = (
    "Error code: 402 - This request requires more credits, or fewer max_tokens. You requested up to 65536 "
    "tokens, but can only afford 926. To increase, visit https://openrouter.ai/settings/credits and add more credits"
)


class FrameworkError(Exception):
    """Stands for openJiuwen's wrapper, whose own text may say nothing useful."""


def wrapped(message: str) -> Exception:
    try:
        try:
            raise RuntimeError(message)
        except RuntimeError as inner:
            raise FrameworkError("FrameworkError") from inner
    except FrameworkError as outer:
        return outer


def test_out_of_credits_says_so_and_where_to_add_them():
    reason = reason_for(wrapped(CREDITS))
    assert "out of credits" in reason
    assert "https://openrouter.ai/settings/credits" in reason


def test_out_of_credits_without_an_address_still_says_so():
    assert "out of credits" in reason_for(RuntimeError("Error code: 402 - Payment Required"))


@pytest.mark.parametrize(
    "message",
    ["Error code: 401 - No auth credentials found", "Error code: 401 - User not found.", "Incorrect API key provided"],
)
def test_a_refused_key_says_where_to_paste_a_new_one(message):
    reason = reason_for(wrapped(message))
    assert "key was refused" in reason
    assert ("Permissions and key" if sys.platform == "darwin" else "Setup and keys") in reason


def test_rate_limits_ask_to_try_again():
    assert "try again" in reason_for(RuntimeError("Error code: 429 - Rate limit exceeded")).lower()


@pytest.mark.parametrize("message", [
    "Client error '413 REQUEST ENTITY TOO LARGE' for url 'https://example.invalid/chat/402'",
    "HTTP 413 Payload Too Large",
    "413 Content Too Large",
    "413 Request Too Large",
    "Error code: 413 - Request exceeds the limit",
])
def test_oversized_request_explains_the_limit_without_showing_the_endpoint(message):
    assert is_payload_too_large(wrapped(message))
    reason = reason_for(wrapped(message))
    assert "request" in reason and "too large" in reason and "413" in reason
    assert "new task" in reason and "https://" not in reason


@pytest.mark.parametrize("message", [
    "Content-Length: 413",
    "Could not open item 413",
    "Image too large",
    "HTTP 4130",
    "Rejected by https://example.invalid/chat?status=413",
    "Client error '400 Bad Request' for url 'https://example.invalid/tasks/413'",
])
def test_a_number_or_size_complaint_alone_does_not_identify_http_413(message):
    assert not is_payload_too_large(wrapped(message))
    assert reason_for(wrapped(message)) == message


@pytest.mark.parametrize("on_response", [True, False])
def test_a_wrapped_status_code_works_even_if_the_message_omits_it(on_response):
    inner = RuntimeError("Request rejected at https://example.invalid/chat")
    if on_response:
        inner.response = SimpleNamespace(status_code=413)
    else:
        inner.status_code = 413
    error = FrameworkError("FrameworkError")
    error.__cause__ = inner
    assert is_payload_too_large(error)
    assert "413" in reason_for(error) and "https://" not in reason_for(error)


def test_a_rate_limit_mentioning_an_earlier_413_does_not_trigger_a_retry():
    error = RuntimeError("HTTP 429. Prior HTTP 413.")
    error.status_code = 429
    assert not is_payload_too_large(error)


def test_an_unknown_model_points_to_settings():
    reason = reason_for(RuntimeError("Error code: 404 - No endpoints found for anthropic/claude-haiku-9"))
    assert "Settings" in reason and "Models" in reason


@pytest.mark.parametrize("address", [
    "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", "https://api.anthropic.com/v1/messages"])
def test_a_model_call_answered_only_not_found_points_to_settings(address):
    """The provider's own words are lost on the way: only the status and the address are left (issue 336)."""
    reason = reason_for(wrapped(f"Client error '404 Not Found' for url '{address}'\nFor more information check: https://x/404"))
    assert "Settings → Models" in reason and "https://" not in reason


GOOGLE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
RETIRED = ("This model models/gemini-2.5-flash-lite is no longer available to new users. Please update your code to use "
           "models/gemini-3.5-flash-lite for the latest features and improvements.")


def refused(status: str, body: object) -> Exception:
    """An error whose texts have only the status and the address, as the OpenAI SDK leaves Google's: body is a list."""
    error = wrapped(f"Client error '{status}' for url '{GOOGLE_URL}'")
    error.body = body
    return error


def google_body(message: str) -> list[dict[str, dict[str, str]]]:
    return [{"error": {"message": message, "status": "NOT_FOUND"}}]


def test_a_retired_model_is_explained_in_the_providers_words():
    reason = reason_for(refused("404 Not Found", google_body(RETIRED)))
    assert RETIRED in reason and "Settings → Models" in reason and "https://" not in reason


def test_a_key_in_a_long_explanation_is_redacted_before_the_cut():
    key = "sk-or-v1-abcdefgh-ijklmnop-1234567890"
    reason = reason_for(refused("404 Not Found", google_body("x" * 280 + f"\n{key} was refused")))
    assert "sk-or" not in reason and "x" * 280 in reason and "\n" not in reason


def test_a_long_explanation_without_spaces_is_cut():
    reason = reason_for(refused("400 Bad Request", google_body("错" * 5000)))
    assert reason == "错" * 300


@pytest.mark.parametrize("body", [
    google_body("models/zz is not found for API version v1main"),
    {"message": "The model gpt-4x has been deprecated, use gpt-5x"},  # the OpenAI SDK takes it out of "error"
])
def test_every_refusal_of_a_model_has_the_providers_explanation(body):
    error = refused("404 Not Found", body)
    error.args = (f"Error code: 404 - model: {body}",)
    said = body["message"] if isinstance(body, dict) else body[0]["error"]["message"]
    reason = reason_for(error)
    assert reason.startswith("That model isn't available.") and reason.endswith(said)


def test_a_wrong_address_keeps_the_general_advice():
    reason = reason_for(refused("404 Not Found", {"detail": "Not Found"}))
    assert "its address is wrong" in reason and "Settings → Models" in reason


@pytest.mark.parametrize("body", [None, "Not Found", [], [{"error": {"code": 404}}], {"error": {"message": "  "}}])
def test_a_not_found_without_an_explanation_keeps_the_general_reason(body):
    assert reason_for(refused("404 Not Found", body)).endswith("Check both in Settings → Models.")


@pytest.mark.parametrize("said", [
    "max_tokens is too large: this model's context window is 8192", "Tool result 'HTTP 401' is malformed"])
def test_words_in_the_body_do_not_decide_what_failed(said):
    error = refused("400 Bad Request", google_body(said))
    assert reason_for(error) == said and not is_context_full(error)


def test_only_a_refused_model_gets_the_providers_explanation_added():
    error = refused("401 Unauthorized", google_body("Request had invalid credentials."))
    assert reason_for(error) == reason_for(wrapped("401 Unauthorized"))


def test_a_text_that_has_the_explanation_is_kept_whole():
    error = RuntimeError("529 Overloaded (type: overloaded_error)")
    error.body = {"error": {"message": "Overloaded"}}
    assert reason_for(error) == "529 Overloaded (type: overloaded_error)"


def test_a_text_that_has_the_explanation_with_other_spacing_is_kept_whole():
    error = RuntimeError("Bad  tool name. (param: tools[3].name)")
    error.body = {"message": "Bad  tool name."}
    assert reason_for(error) == "Bad  tool name. (param: tools[3].name)"


def test_a_deeply_nested_body_has_no_explanation():
    body: list[object] = []
    for _ in range(5000):
        body = [body]
    assert "its address is wrong" in reason_for(refused("404 Not Found", body))


def test_an_unknown_refusal_is_told_in_the_providers_words():
    said = "Tool names must be unique."
    assert reason_for(refused("400 Bad Request", google_body(said))) == said


def test_a_page_that_was_not_found_is_not_taken_for_a_missing_model():
    text = "Client error '404 Not Found' for url 'https://example.invalid/report'"
    assert reason_for(RuntimeError(text)) == text


def test_anything_else_keeps_the_first_line_of_the_innermost_message():
    assert reason_for(wrapped("Couldn't find Export in Ledger\nTraceback ...")) == "Couldn't find Export in Ledger"


def test_an_empty_error_has_a_plain_reason():
    assert reason_for(RuntimeError("")) == "The agent stopped unexpectedly"


@pytest.mark.parametrize("message", [
    "Error code: 400 - {'type': 'error', 'error': {'type': 'invalid_request_error', 'message': "
    "'thinking.block_binding: Extra inputs are not permitted'}}",
    "Error code: 400 - {'type': 'error', 'error': {'type': 'invalid_request_error', 'message': "
    "'Unexpected value(s) `thinking-binding-controls-2026-08-01` for the `anthropic-beta` header.'}}",
])
def test_a_withdrawn_thinking_beta_names_the_setting_instead_of_a_raw_400(message):
    reason = reason_for(wrapped(message))
    assert "thinking-binding-controls-2026-08-01" in reason and "update" in reason


def test_thinking_refused_for_an_unrecognised_model_name_says_to_use_the_full_name():
    message = ("400 messages.13.content.0: Invalid `signature` in `thinking` block. The block is bound to a different "
               "conversation. Remove the block, or set `thinking.block_binding.prefix_mismatch_behavior` to "
               "\"drop_block\".")
    reason = reason_for(wrapped(message))
    assert "full name" in reason and "claude-sonnet-5-5" in reason



@pytest.mark.parametrize("message", [
    "Error code: 400 - {'error': {'message': \"This model's maximum context length is 128000 tokens. However, your "
    "messages resulted in 131072 tokens.\", 'code': 'context_length_exceeded'}}",
    "prompt is too long: 210000 tokens > 200000 maximum",
    "Input is too long for requested model.",
])
def test_a_conversation_longer_than_the_model_window_says_so_and_what_to_do(message):
    """(review of #160, F3) The person used to see "Client error '400 Bad Request' for url ..." and nothing else."""
    reason = reason_for(wrapped(message))
    assert reason.startswith("The task's conversation grew longer than the model can read at once.")
    assert "Settings → Models" in reason


def test_a_plain_bad_request_is_not_taken_for_a_full_context():
    assert reason_for(wrapped("Client error '400 Bad Request' for url 'https://openrouter.ai/api/v1/chat'")) == (
        "Client error '400 Bad Request' for url 'https://openrouter.ai/api/v1/chat'")


@pytest.mark.parametrize(("message", "full"), [
    ("prompt is too long: 210000 tokens > 200000 maximum", True),
    ("Range of input length should be [1, 1000000]", True),
    ("This endpoint's maximum context length is 131072 tokens. However, you requested about 140,429 tokens", True),
    ("The input token count (1200000) exceeds the maximum number of tokens allowed (1048576).", True),
    ("the request exceeds the available context size, try increasing it", True),
    ("Prompt exceeds max length", True),
    ("Your request exceeded model token limit: 131072", True),
    ("This model's maximum prompt length is 131072 but the request contains 537812 tokens.", True),
    ("prompt is too long (request_id: 5f0c1b2e-77aa-4c1d-a429-0011223344ff)", True),
    ("tools.0.function.name exceeds max length 64", False),
    ("max_tokens 9000 exceeds the maximum number of tokens allowed for output (8192)", False),
    ("Input is too long for requested model.", True),
    ("messages.3.content.0.tool_use.input exceeds maximum length", False),
    ("tools.0.input_schema: input.name exceeds max length 64", False),
    ("Invalid parameter: context_size must be a multiple of 256", False),
    ("Too many tokens, please wait before trying again.", False),
    ("Too many tokens per day, please wait before trying again.", False),
    # Waiting helps with these, and a shorter conversation does not.
    ("Error code: 429 - This request would exceed your rate limit of 50,000 input tokens per minute", False),
    ("Error code: 429 - rate limit: too many tokens this minute", False),
    ("HTTP 413 Payload Too Large: prompt is too long", False),
    ("Client error '400 Bad Request' for url 'https://openrouter.ai/api/v1/chat'", False),
])
def test_only_a_conversation_past_the_model_window_counts_as_full(message, full):
    assert is_context_full(wrapped(message)) is full


@pytest.mark.parametrize("message", ["server error, request id 8d2e-a402-11", "server error, request id req_ab401"])
def test_a_request_id_that_ends_like_a_status_code_is_not_taken_for_one(message):
    assert reason_for(wrapped(message)) == message
