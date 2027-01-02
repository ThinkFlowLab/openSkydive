import io
import json
import logging
import sys
import time
from types import SimpleNamespace

import pytest

from openskydive_bridge.failure import reason_for
from openskydive_bridge.given_password import kept_from_the_log, without_passwords
from openskydive_bridge.mapping import EventMapper
from openskydive_bridge.protocol import Command, Event, StepAnswer, encode_event, encode_reply
from openskydive_bridge.redact import GIVEN, REDACTED, Redactor, scrub_stderr
from openskydive_bridge.session import Session

# Matches no generic pattern: only knowing it as the value of a key variable can catch it.
KEY = "or-v1-3f9c2a7be41d90"
ENV = {"OPENROUTER_API_KEY": KEY}


@pytest.mark.parametrize("variable", [
    "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "DEEPSEEK_API_KEY",
    "OPENSKYDIVE_API_KEY", "DASHSCOPE_API_KEY", "OPENSKYDIVE_LIVE_CHAT_API_KEY",
])
def test_each_providers_key_is_scrubbed_even_without_a_bearer_prefix(variable):
    redactor = Redactor.from_env({variable: KEY})
    assert redactor.scrub(f"request failed: {KEY}") == f"request failed: {REDACTED}"


def test_a_bare_access_token_is_hidden():
    token = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ1c2VyLTEifQ.c2lnbmF0dXJlLW9mLXRoZS10b2tlbg"
    assert Redactor.from_env({}).scrub(f"refused {token}, sorry") == f"refused {REDACTED}, sorry"


class FrameworkError(Exception):
    """Stands for openJiuwen's wrapper, whose own text says nothing useful."""


def chained(message: str) -> Exception:
    try:
        try:
            raise RuntimeError(message)
        except RuntimeError as inner:
            raise FrameworkError("FrameworkError") from inner
    except FrameworkError as outer:
        return outer


def sent(event: Event, redactor: Redactor) -> dict:
    return json.loads(encode_event(event, redactor.scrub))


@pytest.fixture
def scrubbed_stderr(monkeypatch):
    """Starts scrubbing a fresh stderr; called in the test, since output capture swaps stderr before it."""
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    text = io.StringIO()

    def start(redactor: Redactor) -> io.StringIO:
        monkeypatch.setattr(sys, "stderr", text)
        scrub_stderr(redactor)
        return text

    yield start
    root.handlers[:] = handlers
    root.setLevel(level)


def test_a_failure_whose_inner_message_echoes_the_key_is_sent_without_it():
    error = chained(f"Connection to https://openrouter.ai/api/v1 failed for token {KEY}")
    line = sent(Event("failed", {"task": "t1", "reason": reason_for(error), "detail": ""}), Redactor.from_env(ENV))
    assert KEY not in line["reason"]
    assert REDACTED in line["reason"]
    assert line["task"] == "t1"


def test_a_tool_error_that_echoes_the_key_is_sent_without_it():
    redactor = Redactor.from_env(ENV)
    events = EventMapper("t1").map("tool_error", {"name": "run", "error": f"NameError: {KEY}"})
    lines = [sent(event, redactor) for event in events]
    assert lines and all(KEY not in json.dumps(line) for line in lines)


def test_logged_messages_and_tracebacks_leave_out_the_key(scrubbed_stderr):
    stderr = scrubbed_stderr(Redactor.from_env(ENV))
    logging.getLogger("httpx").info("HTTP Request: POST %s", f"https://example.test/v1?token={KEY}")
    logging.getLogger("openjiuwen").error("Model call failed", exc_info=chained(f"rejected {KEY}"))
    text = stderr.getvalue()
    assert KEY not in text
    assert text.count(REDACTED) >= 2
    assert "Model call failed" in text


def test_an_uncaught_error_is_written_without_the_key(scrubbed_stderr):
    stderr = scrubbed_stderr(Redactor.from_env(ENV))
    error = chained(f"rejected {KEY}")
    sys.__excepthook__(type(error), error, error.__traceback__)
    assert "rejected" in stderr.getvalue() and KEY not in stderr.getvalue()


def test_text_printed_past_the_logger_is_written_without_the_key(scrubbed_stderr):
    stderr = scrubbed_stderr(Redactor.from_env(ENV))
    print("retrying with", KEY, file=sys.stderr)
    assert stderr.getvalue() == f"retrying with {REDACTED}\n"


@pytest.mark.parametrize(
    "variable", ["OPENROUTER_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENSKYDIVE_API_KEY"]
)
def test_the_key_of_every_provider_is_scrubbed(variable):
    assert Redactor.from_env({variable: KEY}).scrub(f"refused {KEY}.") == f"refused {REDACTED}."


def test_the_key_is_scrubbed_even_when_its_variable_has_spaces_around_it():
    assert Redactor.from_env({"OPENAI_API_KEY": f"  {KEY}\n"}).scrub(KEY) == REDACTED


def test_a_longer_key_that_starts_with_a_shorter_one_is_scrubbed_whole():
    redactor = Redactor.from_env({"OPENAI_API_KEY": KEY, "OPENSKYDIVE_API_KEY": f"{KEY}tail99"})
    assert redactor.scrub(f"bad key {KEY}tail99") == f"bad key {REDACTED}"


def test_a_key_of_exactly_the_minimum_length_is_scrubbed():
    assert Redactor.from_env({"OPENAI_API_KEY": "k3y-8chr"}).scrub("refused k3y-8chr") == f"refused {REDACTED}"


def test_blank_and_very_short_values_leave_text_alone():
    redactor = Redactor.from_env({"OPENAI_API_KEY": "", "ANTHROPIC_API_KEY": "  ", "GEMINI_API_KEY": "x"})
    assert redactor.scrub("Couldn't find Export in Ledger") == "Couldn't find Export in Ledger"


@pytest.mark.parametrize(
    ("text", "secret", "kept"),
    [
        ("Authorization: Bearer abc.DEF-123_xyz.456", "abc.DEF-123_xyz.456", "Authorization: Bearer"),
        ("Incorrect API key provided: sk-proj-AbC123dEf456gHi789", "AbC123dEf456gHi789", "Incorrect API key"),
        ("GET https://example.test/v1beta/models?key=AIzaSyA1b2C3d4E5f6 400", "AIzaSyA1b2C3d4E5f6", "/models?key="),
        ("bad config api_key=zzz9999yyy0000xxx, retrying", "zzz9999yyy0000xxx", ", retrying"),
        ("refresh failed: access_token=ya29.a0AfB_byC1d2E3f4", "ya29.a0AfB_byC1d2E3f4", "access_token="),
        ("client({'api_key': 'k-ant-778899aabbccdd'})", "k-ant-778899aabbccdd", "client({'api_key': '"),
        ('headers {"x-api-key": "k-ant-778899aabbccdd"}', "k-ant-778899aabbccdd", '{"x-api-key": "'),
        ("x-goog-api-key: AIzaSyA1b2C3d4E5f6 was rejected", "AIzaSyA1b2C3d4E5f6", "was rejected"),
        ("GET /v1/models?apikey=AIzaSyA1b2C3d4E5f6g7h8 403", "AIzaSyA1b2C3d4E5f6g7h8", "?apikey="),
        ("ApiKey: AIzaSyA1b2C3d4E5f6g7h8 is not valid", "AIzaSyA1b2C3d4E5f6g7h8", "is not valid"),
        ("proxy http://kai:hunter22@proxy.local:8080 refused", "hunter22", "@proxy.local:8080 refused"),
    ],
)
def test_keys_the_app_does_not_know_are_scrubbed_by_their_shape(text, secret, kept):
    scrubbed = Redactor.from_env({}).scrub(text)
    assert secret not in scrubbed
    assert REDACTED in scrubbed and kept in scrubbed


@pytest.mark.parametrize(
    "text",
    [
        "Click the bearer bonds folder",
        "Open risk-sk-assessment-document-final",
        "press(key=k)",
        "Type api-key: in the search box",
        "Set max_tokens=8192 and monkey=banana_bread_recipe_2026",
        "Saved Q3-revenue.pdf to Desktop",
        "Press shortcut key: Command+Shift+Option+Escape",
        "Search for sk-learn-documentation-tutorials",
        'set "theme_key": "solarized-dark-high-contrast"',
    ],
)
def test_ordinary_titles_and_summaries_are_left_alone(text):
    assert Redactor.from_env({}).scrub(text) == text


@pytest.mark.parametrize("unit", ["a-", "key=", "Bearer ", "sk-", "://u:"])
def test_long_key_like_text_is_scrubbed_in_linear_time(unit):
    text = unit * (200_000 // len(unit))
    started = time.perf_counter()
    Redactor.from_env(ENV).scrub(text)
    assert time.perf_counter() - started < 1.0


def test_a_step_reply_to_the_calling_agent_is_sent_without_the_key():
    text = {"type": "text", "text": f"Traceback: Authorization failed for {KEY}"}
    answer = StepAnswer("s1", "ran", (text,), is_error=True, note=f"retry with {KEY}")
    line = encode_reply(answer, Redactor.from_env(ENV).scrub)
    assert KEY not in line
    assert json.loads(line)["content"][0]["text"] == f"Traceback: Authorization failed for {REDACTED}"


def test_a_step_reply_keeps_the_screenshot_pixels_as_they_were():
    # Pixels are not text: one that happened to contain a key's letters would be corrupted by scrubbing.
    image = {"type": "image", "data": f"iVBOR{KEY}w0KGgo=", "mimeType": "image/png"}
    line = encode_reply(StepAnswer("s1", "ran", (image,)), Redactor.from_env(ENV).scrub)
    assert json.loads(line)["content"] == [image]


def test_a_data_field_outside_an_image_block_is_scrubbed():
    block = {"type": "resource", "data": f"token {KEY}"}
    line = encode_reply(StepAnswer("s1", "ran", (block,)), Redactor.from_env(ENV).scrub)
    assert KEY not in line


def test_a_questions_picture_is_kept_as_it_was_and_its_words_are_scrubbed():
    preview = f"data:image/jpeg;base64,/9j/{KEY}AAA="
    event = Event("confirm", {"task": "t1", "id": "c1", "question": f"Use {KEY}?", "allow": "Allow",
                              "preview": preview, "screen_text": [f"token {KEY}"]})
    sent = json.loads(encode_event(event, Redactor.from_env(ENV).scrub))
    assert sent["preview"] == preview
    assert KEY not in sent["question"] and KEY not in sent["screen_text"][0]
    other = json.loads(encode_event(Event("step", {"task": "t1", "preview": f"x {KEY}"}), Redactor.from_env(ENV).scrub))
    assert KEY not in other["preview"]  # only a confirm's picture is pixels


# --- a question's screen text and target, fitted so the scrub as they are sent cannot break their limits ------------

SHORT_KEY = "ab12cd34"  # 8 characters: "[redacted]" is 10, so the scrub makes a line longer


def test_screen_text_is_scrubbed_then_cut_so_it_keeps_to_8_lines_of_80_once_sent():
    from openskydive_bridge.authorizer import CUT, MORE_TEXT, SCREEN_LINE, SCREEN_LINES, fit_screen_text, valid_screen_text

    redactor = Redactor.from_env({"OPENROUTER_API_KEY": SHORT_KEY})
    exact = "x" * (SCREEN_LINE - len(SHORT_KEY)) + SHORT_KEY  # 80 characters, 82 once scrubbed
    assert len(redactor.scrub(exact)) > SCREEN_LINE
    lines = [exact, "Row 3", f"token={KEY}" + "y" * 80] + [f"Row {n}" for n in range(10)]
    fitted = fit_screen_text(lines, redactor.scrub)
    assert len(fitted) == SCREEN_LINES and fitted[-1] == MORE_TEXT  # lines were left out, and it says so
    assert fitted[0].endswith(CUT) and fitted[0].startswith("x" * 70) and SHORT_KEY not in fitted[0]
    assert fitted[1] == "Row 3"
    event = Event("confirm", {"task": "t1", "id": "c1", "question": "Click?", "allow": "Allow",
                              "preview": "data:image/png;base64,iVBORw0KGgo=", "screen_text": fitted})
    sent = json.loads(encode_event(event, redactor.scrub))
    assert sent["screen_text"] == fitted and valid_screen_text(sent["screen_text"])
    assert all(SHORT_KEY not in line for line in sent["screen_text"])
    # Fewer lines than fit are all kept, with no mark.
    assert fit_screen_text(["a", "b"], redactor.scrub) == ["a", "b"]
    assert fit_screen_text([f"{n}" for n in range(SCREEN_LINES)], redactor.scrub)[-1] == "7"


def test_a_key_past_the_80th_character_is_scrubbed_before_the_line_is_cut():
    from openskydive_bridge.authorizer import fit_screen_text

    key = "sk-proj-" + "A1b2C3d4" * 4  # a key shape the scrub knows, but only whole
    line = "y" * 69 + " " + key
    assert key[:10] in line[:80]  # cut first, the key's start would be shown and no longer look like a key
    fitted = fit_screen_text([line], Redactor(()).scrub)[0]
    assert "sk-proj" not in fitted and fitted.startswith("y" * 69 + " [redac")


def test_the_target_is_scrubbed_then_cut_to_200():
    from openskydive_bridge.authorizer import CUT, TARGET_LIMIT, fit_target, valid_target

    redactor = Redactor.from_env({"OPENROUTER_API_KEY": SHORT_KEY})
    target = "z" * (TARGET_LIMIT - len(SHORT_KEY)) + SHORT_KEY
    fitted = fit_target(target, redactor.scrub)
    assert len(fitted) == TARGET_LIMIT and fitted.endswith(CUT) and valid_target(redactor.scrub(fitted))
    assert fit_target("the lit cell", redactor.scrub) == "the lit cell"


# --- a password that the user gave: hidden in the log alone ---------------------------------------------------------

def _logged(start, line, *texts):
    stderr = start(Redactor(()))
    GIVEN.add(texts)
    logging.getLogger("openskydive").info(line)
    return stderr.getvalue().removeprefix("INFO openskydive: ").removesuffix("\n")


def test_a_short_one_is_hidden_where_it_stands_alone(scrubbed_stderr):
    line = r"in 'in' \nin\n \u7801in window begin in7"
    assert _logged(scrubbed_stderr, line, "in") == line.replace("in ", f"{REDACTED} ", 1).replace(
        "'in'", f"'{REDACTED}'").replace(r"\nin\n", rf"\n{REDACTED}\n").replace("7801in", f"7801{REDACTED}")


def test_one_that_starts_with_another_or_is_in_the_mark_goes_whole(scrubbed_stderr):
    assert _logged(scrubbed_stderr, "Blue-Fox77 Blue-Fox7 dact", "dact", "Blue-Fox7", "Blue-Fox77") == " ".join([REDACTED] * 3)


def test_one_with_letters_of_two_scripts_goes_whole(scrubbed_stderr):
    assert _logged(scrubbed_stderr, "blüe7 abc", *kept_from_the_log("密码是 blüe7，然后 password is abc")) == f"{REDACTED} {REDACTED}"


def test_many_backslashes_take_no_time(scrubbed_stderr):
    began = time.perf_counter()
    _logged(scrubbed_stderr, "\\" * 50_000, "\\a\\\\b", "Blue-Fox7")
    assert time.perf_counter() - began < 5


def test_the_app_still_gets_it(scrubbed_stderr):
    _logged(scrubbed_stderr, "", "Blue-Fox7")
    assert sent(Event("step", {"title": "Blue-Fox7"}), Redactor(()))["title"] == "Blue-Fox7"


# --- the independent review's examples: each line that the log gets, whole ----------------------------------------------

def _arrived(*requests):
    for words in requests:
        Session.arrived(SimpleNamespace(_as_read={}), Command("start", {"task": "t1", "text": words, "mode": "act"}))


def _lines(start, words, *lines):
    stderr = start(Redactor(()))
    _arrived(*([words] if isinstance(words, str) else words))
    for line in lines:
        logging.getLogger("openskydive").info("%s", line)
    return stderr.getvalue().removesuffix("\n").removeprefix("INFO openskydive: ").split("\nINFO openskydive: ")


@pytest.mark.parametrize("words, password, logged", [
    ("密码\n芝麻开门", "芝麻开门", f"密码\n{REDACTED}"),
    ("密碼\n芝麻開門", "芝麻開門", f"密碼\n{REDACTED}"),
    ("password\n芝麻开门", "芝麻开门", f"password\n{REDACTED}"),
    ("密码\n１２３４５６", "１２３４５６", f"密码\n{REDACTED}"),
    ("密码芝麻开门", "芝麻开门", f"密码{REDACTED}"),
    ("密码 蓝天成海9，然后登录", "蓝天成海9", f"密码 {REDACTED}"),
    ("密码 蓝=Moon9", "蓝=Moon9", f"密码 {REDACTED}"),
    ('the password for Chat is "Blue, Moon9"', "Blue, Moon9", f'the password for Chat is "{REDACTED}"'),
    ('password for Chat is "Blue and Moon9", again Blue and Moon9', "Blue and Moon9",
     f'password for Chat is "{REDACTED}", again {REDACTED}'),
    ('password is "Blue9="', 'Blue9="', f'password is "{REDACTED}'),  # the quote goes too, as on main
])
def test_what_the_review_found_is_hidden_in_every_line(scrubbed_stderr, words, password, logged):
    other = '{"a":"b"} go to settings for Chat'
    assert _lines(scrubbed_stderr, words, words, f'type_text("{password}")', json.dumps(words), json.dumps(password), other) == [
        logged, f'type_text("{REDACTED}")', json.dumps(logged), f'"{REDACTED}"', other]


@pytest.mark.parametrize("words", ["set " + " " * 3200 + "x", "密码改成" * 160 + "7", "把" * 3200, "密码" + " " * 3200 + "是"])
def test_a_long_request_is_read_at_once(words):
    began = time.perf_counter()
    _arrived(words)
    assert time.perf_counter() - began < 0.5  # far above what it takes: the commands behind it wait for this one


def test_a_long_line_is_written_at_once_after_a_long_password(scrubbed_stderr):
    stderr = scrubbed_stderr(Redactor(()))
    _arrived("password is " + "a" * 800)
    began = time.perf_counter()
    logging.getLogger("openskydive").info("a" * 100_000)
    assert time.perf_counter() - began < 0.5  # far above what it takes: a look at every character took seconds
    assert REDACTED in stderr.getvalue()


# --- what only the log reads is looked for apart, so it never takes the place of what main hides ---------------------------

@pytest.mark.parametrize("requests", [
    ["密码是 蓝月亮", "密码改成 \\u84dd"],  # the second is six characters: how JSON writes the first of the first
    ['密码是 蓝月亮，口令是 "\\u84dd"'],
    ["密码改成 \\u84dd", "密码是 蓝月亮"],
])
def test_one_that_is_how_another_starts_in_json_leaves_none_of_it(scrubbed_stderr, requests):
    assert _lines(scrubbed_stderr, requests, json.dumps("蓝月亮"), "蓝月亮", r"\u84dd") == [
        f'"{REDACTED}"', REDACTED, REDACTED]


@pytest.mark.parametrize("requests", [
    ["密码是 Fake", "密码改成 Fake-Pw9"],  # the longer one is the log's own
    ["密码是 Fake-Pw9", "密码改成 Fake"],  # the shorter one is
    ["密码是 蓝天", "口令是 蓝天-Pw9"],
])
def test_of_two_that_start_alike_the_longer_goes_whole(scrubbed_stderr, requests):
    long = max((words.split()[-1] for words in requests), key=len)
    assert _lines(scrubbed_stderr, requests, f"<{long}>", json.dumps(long)) == [f"<{REDACTED}>", f'"{REDACTED}"']


def test_one_of_each_that_overlap_are_hidden_as_one(scrubbed_stderr):
    stderr = scrubbed_stderr(Redactor(()))
    GIVEN.add(["ab cd"])
    GIVEN.beside.add(["cd ef"])
    logging.getLogger("openskydive").info("see ab cd ef ab cd.")
    assert stderr.getvalue() == f"INFO openskydive: see {REDACTED} {REDACTED}.\n"


@pytest.mark.parametrize("words, password, logged", [  # "用" counts only right after the name
    ("打开密码管理器并用 Safari 登录", "Safari", "打开密码~ Safari 登录"),
    ("密码 用 Fake-Pw9 登录", "Fake-Pw9", "密码 ~ ~ 登录"),
    ("口令用 Fake-Pw9，打开设置", "Fake-Pw9", "口令用 ~，打开设置"),
])
def test_what_is_used_is_a_password_only_right_after_its_name(scrubbed_stderr, words, password, logged):
    assert _lines(scrubbed_stderr, words, words) == [logged.replace("~", REDACTED)]


def test_marks_alone_are_not_taken_for_a_password(scrubbed_stderr):
    other = '{"a":"b"} = "c"'
    assert _lines(scrubbed_stderr, '把 "口令是" 设为密码', other) == [other]


# --- what main hides stays hidden -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("words, on_main", [
    ("密码\n芝麻开门", ["芝麻开门"]),
    ("password\n芝麻开门", ["芝麻开门"]),
    ("密码\n１２３４５６", ["１２３４５６"]),
    ("密码为１２３４，然后登录", ["１２３４", "１２３４，然后登录"]),
    ("密碼是 舊值5", ["舊值5"]),
    ("登录密码为 é=猫", ["é=猫"]),
    ("密码 蓝天成海9，然后登录", ["蓝天成海9", "蓝天成海9，然后登录"]),
    ("密码 蓝=Moon9", ["Moon9", "蓝=Moon9"]),
    ("密码改成“蓝色 月亮”", ["改成“蓝色"]),
    ("密码是Fake-Pw9然后打开计算器", ["Fake-Pw9", "Fake-Pw9然后打开计算器"]),
    ('the password for Chat is "Blue, Moon9"', ["Blue", "Blue,", "Blue, Moon9"]),
    ('password is "Blue9="', ["Blue9=", 'Blue9="']),
    ("密码是 秋风，密码是 云海", ["秋风", "秋风，密码是"]),
    ("password is Blue9 and password is Red9", ["Blue9", "Red9"]),
    ("打开密码设置页，把字体调大", ["设置页", "设置页，把字体调大"]),
])
def test_the_main_table_has_just_what_main_hides(words, on_main):
    _arrived(words)
    assert kept_from_the_log(words) == GIVEN._texts == set(on_main)


def test_a_word_of_the_screen_does_not_let_a_later_password_show_its_end(scrubbed_stderr):
    line = "设置页面蓝月亮"
    assert _lines(scrubbed_stderr, ["打开密码设置页", "密码 页面蓝", "密码 蓝月亮"], line, json.dumps(line)) == [
        f"{REDACTED}面{REDACTED}", f'"{REDACTED}\\u9762{REDACTED}"']


# --- what is in the main table is not looked for again beside it -------------------------------------------------------------

def test_a_value_that_main_holds_is_not_held_beside_it_too(scrubbed_stderr):
    stderr = scrubbed_stderr(Redactor(()))
    _arrived("密码 " + "a" * 800, "密码是 " + "a" * 399 + "b")
    assert not GIVEN.beside._texts
    began = time.perf_counter()
    logging.getLogger("openskydive").info("a" * 100_000)
    assert time.perf_counter() - began < 0.5  # far above what it takes: looking for the second one again took most of a second
    assert REDACTED in stderr.getvalue()


@pytest.mark.parametrize("requests", [
    ["密码改成 Fake-Pw9", "密码是 Fake-Pw9"],  # only the log's first, then main's too: it stays in both
    ["密码是 Fake-Pw9", "密码改成 Fake-Pw9"],  # main's first: not held again
])
def test_said_both_ways_in_either_order_it_is_hidden(scrubbed_stderr, requests):
    assert _lines(scrubbed_stderr, requests, "<Fake-Pw9>", json.dumps("Fake-Pw9")) == [f"<{REDACTED}>", f'"{REDACTED}"']
    assert ("Fake-Pw9" in GIVEN.beside._texts) == (requests[0] == "密码改成 Fake-Pw9")


def test_a_value_beside_takes_as_long_as_the_same_one_in_the_main_table():
    value, line = "a" * 399 + "b", "a" * 20_000

    def taken(texts_of):
        GIVEN.clear()
        texts_of.add([value])
        times = []
        for _ in range(3):
            began = time.perf_counter()
            assert GIVEN.scrub(line) == line
            times.append(time.perf_counter() - began)
        return min(times)

    assert taken(GIVEN.beside) < 3 * taken(GIVEN) + 0.05


@pytest.mark.parametrize("unreadable", ["口令是 Test\ud800", "密码是 Test\ud800"])  # half of a pair, read by the log alone and by main
def test_half_a_pair_does_not_keep_the_next_text_from_being_hidden(scrubbed_stderr, unreadable):
    stderr = scrubbed_stderr(Redactor(()))
    Session.arrived(SimpleNamespace(_as_read={}), Command("follow_up", {"task": "t1", "text": unreadable,
                                                                         "previous_request": "密码是 Moon9"}))
    _arrived("密码是 Fake-Pw9")
    logging.getLogger("openskydive").info("Moon9 Fake-Pw9")
    assert stderr.getvalue() == f"INFO openskydive: {REDACTED} {REDACTED}\n"


# --- more ways to say it ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("words, logged", [  # main leaves the password in each; a verb main takes for it stays hidden
    ("密码改成 Fake-Pw9", "密码~ ~"),
    ("密码设成“Fake Pw 9”，然后打开计算器", "密码~”，然后打开计算器"),
    ("密码换成 Fake Pw 9 然后打开计算器", "密码~ ~ 然后打开计算器"),
    ("密码是 Fake Pw 9，再打开记事本", "密码是 ~，再打开记事本"),
    ("密码用 Fake-Pw9 登录", "密码~ ~ 登录"),
    ("密码帮我改成Fake!P,w9。再打开记事本", "密码~"),
    ("密码改成 芝麻开门，然后打开记事本", "密码~ ~，然后打开记事本"),
    ("密 码是 Fake-Pw9，打开设置", "密 码是 ~，打开设置"),
    ("口令是 Fake-Pw9，打开设置", "口令是 ~，打开设置"),
    ("验证码是 739104，点确定", "验证码是 ~，点确定"),
    ("验证码 739104 填进去", "验证码 ~ 填进去"),
    ("把 Fake-Pw9 设为密码，然后打开设置", "把 ~ 设为密码，然后打开设置"),
    ("把“Fake Pw 9”改成新密码", "把“~”改成新密码"),
    ("change the password to Fake-Pw9 and open Notes", "change the password ~ ~ and open Notes"),
    ("set the password as 'Fake Pw 9', then open Notes", "set the password ~ '~', then open Notes"),
    ("password: Fake Pw 9, then open Notes", "password: ~ then open Notes"),
    ("the passcode is 739104, then press OK", "the passcode is ~ then press OK"),
    ("password to Chat is “Fake Pw 9”", "password to Chat is “~”"),
])
def test_a_password_said_another_way_is_not_logged(scrubbed_stderr, words, logged):
    assert _lines(scrubbed_stderr, words, words) == [logged.replace("~", REDACTED)]


@pytest.mark.parametrize("words, password", [
    ("密码改成 Fake-Pw9 打开设置", "Fake-Pw9"),
    ("密码是 Fake Pw 9 打开设置", "Fake Pw 9"),
    ("密码改成“蓝色 月亮”", "蓝色 月亮"),
])
def test_it_is_hidden_where_it_stands_without_the_words_around_it(scrubbed_stderr, words, password):
    assert _lines(scrubbed_stderr, words, f'type_text("{password}")', json.dumps(password)) == [
        f'type_text("{REDACTED}")', f'"{REDACTED}"']


@pytest.mark.parametrize("words, logged", [  # as on main, which takes a word of the screen for a password here
    ("打开密码设置页", "打开密码~"), ("打开密码设置页面", "打开密码~"), ("打开密码设置", "打开密码~"), ("打开密码管理器", "打开密码~"),
    ("打开密码框", "打开密码~"), ("忘记密码了", "忘记密码~"), ("密码忘记了", "密码~"),
])
def test_words_of_the_screen_are_logged_as_on_main(scrubbed_stderr, words, logged):
    assert _lines(scrubbed_stderr, words, words) == [logged.replace("~", REDACTED)]


@pytest.mark.parametrize("words", [
    "password: Fake-Pw9", "password = Fake-Pw9", "password is Fake-Pw9", "密码是：", "验证码页面 5 秒后刷新",
])
def test_the_words_that_lead_to_it_are_not_hidden_in_other_lines(scrubbed_stderr, words):
    line = "step 5: it is done = as before：秒"
    assert _lines(scrubbed_stderr, words, line) == [line]


@pytest.mark.parametrize("words, told", [  # what main tells a model of these: only the log reads them another way
    ("密码改成 Fake-Pw9", "密码[hidden] Fake-Pw9"),
    ("把 Fake-Pw9 设为密码", "把 Fake-Pw9 设为密码"),
    ("打开密码设置页", "打开密码[hidden]"),
    ("the passcode is 739104", "the passcode is 739104"),
])
def test_what_a_model_is_told_is_as_before(words, told):
    assert without_passwords(words) == told
