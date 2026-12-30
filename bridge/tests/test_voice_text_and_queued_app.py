"""Two ways a plain spoken command lost its short way: a transcript with a space between all its Chinese characters
("打 开 计 算 器"), which no app's name or command is found in, and a request that waits for the running task, whose app
to open was forgotten before it began."""

import asyncio

import pytest

from openskydive_bridge import driver_patches, instant, live_voice, open_first
from openskydive_bridge.live_port import LiveEvent

from .test_live_voice import SLOW, App, Steerable, _Answers, _behind_a_guide, _requests, ear

CLOSED = [("计算器", 0, ("Calculator",)), ("记事本", 0, ("Notepad",))]
OPENS = [("打开记事本写上 456", "记事本"), ("Open Notepad and write 456", "Notepad")]


@pytest.fixture
def clock(monkeypatch):
    """The time the hints are kept by, and hints of this test's own."""
    now = [100.0]
    monkeypatch.setattr(open_first, "HINTS", open_first.Hints(clock=lambda: now[0]))
    monkeypatch.setattr(open_first, "offered", lambda env: True)
    return now


def taken(words):
    hint = open_first.HINTS.take(words)
    return None if hint is None else (hint.app, hint.only)


async def _until(true):
    for _ in range(100):
        if true():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("it never came")


async def _says(app, words, kind="request", **more):
    await app.speak(words)
    await app.backend.says(ear(kind, words, **more), LiveEvent("turn_done"))


async def _while_a_task_runs(agent, words, name, only=False):
    app = App(agent)
    await app.voice_on()
    await app.start()
    await _says(app, words, open_app=name, only_open=only)
    assert app.of("voice_queue")[-1].fields == {"text": words, "count": 1} and not app.of("voice_request")
    return app


# --- the words ---------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("pieces, words", [
    (["打 开 计 算 器 , 算 135 * 565 。"], "打开计算器 , 算 135 * 565 。"),
    (["打 开", " 计 算", " 器"], "打开计算器"),
    (["打", "开", "计", "算", "器"], "打开计算器"),
    (["打开计", "算器"], "打开计算器"),  # the space was this app's own, between two pieces
    (["打 开 Edge 浏 览 器"], "打开 Edge 浏览器"),
    # Written as usual, its spaces are left as they are: also those in words to type.
    (["打开记事本 写上 你 好"], "打开记事本 写上 你 好"),
    (["打开记事本 ", "写上你好"], "打开记事本 写上你好"),
    (["密码是 a b 1 2"], "密码是 a b 1 2"),
    (["Open Notepad", " and write", " 4 5 6"], "Open Notepad and write 4 5 6"),
    (["계 산 기 열 어"], "계 산 기 열 어"),
    ([], ""),
])
def test_only_the_spaces_between_all_chinese_characters_go(pieces, words):
    assert live_voice.one_sentence(pieces) == words


TYPED = [
    "打开 Word 写上 iPhone 17 Pro 售价 5,999 元，约 1.5 万 km。",  # Chinese with English, numbers and marks
    "写上：Q3 收入 12 % ，见 https://a.example/x?y=1 （第 2 版）",
    "Write \"Dear  Li Lei, 3 items @ $4.50 — 共 13.5 元\" in Notepad",
    "写 上 A b 1 2 , c - d",  # all apart: only what is between two Chinese characters may go
]
PASSWORDS = ["aB3$ x_9-Z", "Tr0ub4dor&3", "p@ss.w0rd!", "a b 1 2 # 4", "x  y", "Abc#12，。1"]


def _cuts(text):
    """The text in two pieces, cut at every place, and in single characters."""
    return [[text[:at], text[at:]] for at in range(1, len(text))] + [list(text)]


@pytest.mark.parametrize("words", TYPED)
def test_words_to_type_keep_every_space_they_came_with(words):
    kept = words.replace("写 上", "写上")
    assert live_voice.one_sentence([words]) == kept
    assert {live_voice.one_sentence(pieces, cut=True) for pieces in _cuts(words)} == {kept}


@pytest.mark.parametrize("password", PASSWORDS)
@pytest.mark.parametrize("before", ["打开微信，密码是 ", "打 开 微 信 ， 密 码 是 ", "Open WeChat, the password is "])
def test_no_character_of_a_password_changes(password, before):
    words = before + password
    for text in [live_voice.one_sentence([words]), *(live_voice.one_sentence(pieces, cut=True) for pieces in _cuts(words))]:
        assert text.endswith(" " + password)


def test_words_chosen_with_a_space_between_all_characters_lose_them():
    """The price: nothing tells them from a transcriber's. With any two characters together they stay."""
    assert live_voice.one_sentence(["写 上 一 字 一 空"]) == "写上一字一空"
    assert live_voice.one_sentence(["写上 一 字 一 空"]) == "写上 一 字 一 空"


@pytest.mark.parametrize("words", ["打开计算器算 12 * 7", "Open Calculator and work out 12 * 7", "打开 Edge 浏览器，密码是 Abc#12 x"])
async def test_a_request_cut_anywhere_is_put_together_as_it_was(clock, words):
    for pieces in _cuts(words):
        app = App()
        await app.voice_on()
        await app.speak()
        app.backend.transcript_in_pieces = True  # as Gemini
        for piece in pieces:
            await app.backend.says(LiveEvent("heard", text=piece))
        await app.backend.says(ear("request", words), LiveEvent("turn_done"))
        assert [event.fields["text"] for event in app.of("voice_request")] == [words], pieces
        await app.session.close()


@pytest.mark.parametrize("said, command", [
    ("向 下 滚 动", "向下滚动"), ("放 大", "放大"), ("打 开 新 标 签 页 。", "打开新标签页"),
    ("scroll down", "scroll down"), ("zoom in", "zoom in"),
])
async def test_a_command_heard_with_spaces_is_the_command(clock, said, command):
    app = App()
    await app.voice_on()
    await _says(app, said)
    (request,) = _requests(app)
    assert instant.match(request).command == instant.match(command).command
    await app.session.close()


async def test_an_app_heard_with_spaces_is_found_and_opened(clock):
    app = App()
    await app.voice_on()
    await _says(app, "打 开 计 算 器", open_app="计算器", only_open=True)
    (request,) = _requests(app)
    assert taken(request) == ("计算器", True)
    assert open_first.open_or_why("计算器", request, [], CLOSED) == ("计算器", "chosen")
    assert open_first.typed(request).app == "计算器"
    await app.session.close()


@pytest.mark.parametrize("said", ["别 打 开 计 算 器", "别打开计算器", "算 了", "算了", "Don't open Calculator", "never mind"])
async def test_words_that_ask_for_no_app_open_none(clock, said):
    """The ear names no app for them, and the words alone are no command to open one."""
    app = App()
    await app.voice_on()
    await _says(app, said)
    for request in [said, *_requests(app)]:
        assert taken(request) is None and open_first.typed(request) is None and instant.match(request) is None
    await app.session.close()


# --- the app of a request that waits -----------------------------------------------------------------------------------
@pytest.mark.parametrize("words, name", OPENS)
@pytest.mark.parametrize("only", [True, False])
async def test_a_request_that_waited_20_s_still_has_its_app(clock, words, name, only):
    agent = _Answers()
    app = await _while_a_task_runs(agent, words, name, only)
    clock[0] += 20
    agent.finish.set()
    await _until(lambda: app.of("voice_request"))
    assert _requests(app) == [words] and taken(words) == (name, only)
    await app.session.close()


@pytest.mark.parametrize("words, only", [("打开下载文件夹", True), ("Show me what I downloaded", False)])
async def test_a_request_that_waited_still_has_its_place(clock, monkeypatch, words, only):
    monkeypatch.setattr(driver_patches, "offers_places", lambda: True)
    agent = _Answers()
    app = App(agent)
    await app.voice_on()
    await app.start()
    await _says(app, words, open_place="downloads", only_open=only)
    assert not app.of("voice_request")
    clock[0] += 20
    agent.finish.set()
    await _until(lambda: app.of("voice_request"))
    assert _requests(app) == [words] and taken(words) == ("place:downloads", only)
    await app.session.close()


async def test_an_app_waits_with_its_own_request_only(clock):
    agent = _Answers()
    app = await _while_a_task_runs(agent, "打开计算器", "计算器", True)
    await _says(app, "打开记事本写上 456", open_app="记事本", only_open=False)
    agent.finish.set()
    await _until(lambda: app.of("voice_request"))
    assert _requests(app) == ["打开计算器"]
    assert open_first.HINTS.take("打开记事本写上 456") is None  # not begun: its app is not given out yet
    await app.session.close()


async def test_the_app_of_a_started_request_is_kept_no_longer_than_before(clock):
    agent = _Answers()
    app = await _while_a_task_runs(agent, *OPENS[0])
    agent.finish.set()
    await _until(lambda: app.of("voice_request"))
    clock[0] += open_first.Hints.TTL_S + 1
    assert taken(OPENS[0][0]) is None  # the same words typed later are another task
    await app.session.close()


@pytest.mark.parametrize("words, name, said", [(*OPENS[0], "算了"), (*OPENS[0], "那个不要了"), (*OPENS[1], "never mind")])
async def test_a_request_taken_back_takes_its_app_along(clock, words, name, said):
    app = await _while_a_task_runs(Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW), words, name)
    await _says(app, said, kind="cancel_queued")
    assert app.of("voice_queue")[-1].fields["count"] == 0 and taken(words) is None
    await _says(app, words)  # said again, and the ear names no app this time
    assert [type(w) for w in app.live._queued] == [str]
    await app.session.close()


async def test_the_cancel_button_takes_the_app_along(clock):
    words, name = OPENS[0]
    agent = _Answers()
    app = await _while_a_task_runs(agent, words, name)
    await app.send("voice_queue_cancel")
    agent.finish.set()
    await _until(lambda: app.of("done"))
    assert not app.of("voice_request") and taken(words) is None
    await app.session.close()


@pytest.mark.parametrize("words, name, then, other", [
    (*OPENS[0], "打开计算器", "计算器"), (*OPENS[1], "Open Calculator", "Calculator")])
async def test_another_request_instead_has_its_own_app(clock, words, name, then, other):
    agent = _Answers()
    app = await _while_a_task_runs(agent, words, name)
    await _says(app, "算了", kind="cancel_queued")
    await _says(app, then, open_app=other, only_open=True)
    agent.finish.set()
    await _until(lambda: app.of("voice_request"))
    assert _requests(app) == [then]
    assert words not in open_first.HINTS._by_words and taken(then) == (other, True)
    await app.session.close()


async def _over_the_next_sentence(words, name):
    """A request whose reply comes while the user already says more: it waits for the end of that."""
    app = App()
    await app.voice_on()
    await app.speak(words)
    await app.live.speech_start()
    await app.live.audio(b"\0" * 3200)
    await app.backend.says(ear("request", words, open_app=name, only_open=True), LiveEvent("turn_done"))
    assert app.live._deferred and not app.of("voice_request")
    return app


async def test_a_request_that_waits_for_the_next_sentence_keeps_its_app(clock):
    app = await _over_the_next_sentence("打开计算器", "计算器")
    clock[0] += 20
    await app.backend.says(LiveEvent("heard", text="嗯"))
    await app.live.speech_end()
    await app.backend.says(ear("ack", "嗯"), LiveEvent("turn_done"))
    assert _requests(app) == ["打开计算器"] and taken("打开计算器") == ("计算器", True)
    await app.session.close()


async def test_a_stop_after_it_leaves_no_app(clock):
    app = await _over_the_next_sentence("打开计算器", "计算器")
    await app.backend.says(LiveEvent("heard", text="停"))
    await app.live.speech_end()
    await app.backend.says(ear("stop", "停"), LiveEvent("turn_done"))
    assert not app.of("voice_request") and taken("打开计算器") is None
    await app.session.close()


async def test_a_request_given_back_for_a_guide_keeps_its_app(clock):
    app = await _behind_a_guide()
    await app.send("voice_queue_cancel")
    app.live._started_words = live_voice._Opening(app.live._started_words)
    app.live._started_words.opens = ("备忘录", False, None)  # as the ear named it
    app.live._started_at = app.live._clock()
    await app.send("voice_queue_wait", on=True)
    clock[0] += 20
    await app.send("voice_queue_wait", on=False)
    assert taken(_requests(app)[-1]) == ("备忘录", False)
    await app.session.close()


async def test_nothing_is_kept_with_the_switch_off(clock, monkeypatch):
    monkeypatch.setattr(open_first, "offered", lambda env: False)
    app = await _while_a_task_runs(Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW), *OPENS[0])
    assert [type(w) for w in app.live._queued] == [str]
    await app.session.close()


def test_a_sentence_is_kept_as_one_text():
    turn = live_voice._Turn(1)
    for piece in ("打 开", " 计 算 器"):
        turn.hear(piece)
    assert turn.heard == ["打开计算器"]
