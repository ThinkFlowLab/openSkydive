"""MiniCpmSession (MiniCPM-o 5.5 on this computer as the brain), against a stand-in server (``fake_minicpm``)."""

import asyncio
import base64
import io
import json
import struct

import pytest

pytest.importorskip("websockets", reason="the live extra has it")

from openskydive_bridge import live_brain, minicpm_session
from openskydive_bridge.chat_wire import ConnectionClosedByModel, ModelNotRunning, ModelRefused
from openskydive_bridge.minicpm_session import URL_VARIABLE, MiniCpmSession
from openskydive_bridge.model_config import ConfigError

from .fake_minicpm import Second, loudness, minicpm
from .test_live_brain import SYSTEM, TOOLS, png, result

CLICK = {"name": "click", "description": "Click.", "parameters": {"type": "object"}}
LOUD = struct.pack("<h", 16384) * 16000  # one second at half of full scale


async def until(ready, most=3.0):
    async with asyncio.timeout(most):
        while not ready():
            await asyncio.sleep(0.005)


async def opened(server, tools=(CLICK,)):
    session = MiniCpmSession({URL_VARIABLE: server.url})
    await session.open("You click.", tools)
    return session


def outdated(name, args):
    return minicpm_session.OUTDATED.format(call=f"{name} {json.dumps(args)}")


async def test_a_task_is_told_and_its_action_comes_back():
    async with minicpm(Second(), Second(calls=[("t1", "click", {"element": 12})], tokens=900)) as server:
        session = await opened(server)
        await session.text("Open Mail")
        await session.picture(png(40, 30))
        reply = await session.reply(3)
        await session.close()
    assert reply.calls == [{"id": "t1", "name": "click", "args": {"element": 12}}]
    assert (reply.input_tokens, reply.usd) == (900, 0.0)
    assert server.setup["fc_duplex"] is True and server.setup["generate_audio"] is False
    assert server.setup["system"]["segments"] == [{"kind": "text", "text": "You click."}]
    assert server.setup["system"]["tools"] == [{"type": "function", "function": CLICK}]
    assert [(n, m["type"], m["content"]) for n, m in server.told if m["type"] != "session.close"] == [
        (0, "input.standalone_event", "Open Mail")]
    assert server.units[0]["video_frames"] == [png(40, 30)]
    assert loudness(server.units[0]) == 0


async def test_arguments_as_text_are_read_and_broken_ones_are_asked_for_again():
    script = Second(broken="t1"), Second(calls=[("t2", "click", '{"element": 3}')])
    async with minicpm(*script) as server:
        session = await opened(server)
        reply = await session.reply(3)
        await session.close()
    assert reply.calls == [{"id": "t2", "name": "click", "args": {"element": 3}}]
    assert [(n, m["content"]) for n, m in server.told if "content" in m] == [(1, minicpm_session.UNREADABLE)]


async def test_a_result_goes_back_under_the_id_of_its_call():
    async with minicpm(Second(calls=[("t1", "click", {})]), Second(calls=[("t2", "click", {})])) as server:
        session = await opened(server)
        await session.reply(3)
        await session.output("t1", "Clicked.")
        await session.reply(3)
        await session.close()
    assert (1, {"type": "input.tool_result", "tool_call_id": "t1", "content": "Clicked."}) in server.told


async def test_the_clock_stands_still_while_an_action_runs_and_nobody_is_heard():
    async with minicpm(Second(calls=[("t1", "click", {})])) as server:
        session = await opened(server)
        await session.reply(3)
        await asyncio.sleep(0.1)
        assert len(server.units) == 1
        await session.close()


async def test_a_call_begun_before_the_latest_result_is_refused():
    """The model planned it on the picture from before the click: it must not run on the window as it is now."""
    held = asyncio.Event()
    script = Second(calls=[("t1", "click", {"element": 1})]), Second(begins="t2", after=held), \
        Second(calls=[("t2", "click", {"element": 2})]), Second(calls=[("t3", "click", {"element": 3})])
    async with minicpm(*script) as server:
        session = await opened(server)
        await session.reply(3)
        session.listen(True)
        session.hear(LOUD)
        await until(lambda: len(server.units) == 2)
        await session.output("t1", "Clicked.")
        asked = asyncio.create_task(session.reply(5))
        await asyncio.sleep(0.02)
        held.set()
        session.hear(LOUD * 2)
        reply = await asked
        await session.close()
    assert [c["id"] for c in reply.calls] == ["t3"]
    assert [m["content"] for _, m in server.told if m.get("tool_call_id") == "t2"] == [outdated("click", {"element": 2})]


BEFORE = "Tree: full\n0 window Calculator\n\t\t5 text Edit field, Value: 0\n\t9 button All Clear | 20 button 1\n\t21 button 2"
CHANGED = "Sent.\nTree: diff\nRemoved element IDs: 4, 9\n \t3 container\n~\t\t5 text Edit field, Value: 1\n+\t\t53 button Clear"
ONE = ("click", {"app": 1, "element": 20})


async def early(call, result, before=BEFORE):
    """A call that the model began before ``result``, the answer to its last one: what came back, and whether it was refused."""
    name, args = call
    first = {"app": 1, "element": 9}
    script = Second(calls=[("t1", "click", first)], begins="t2"), Second(calls=[("t2", name, args)]), Second(calls=[("t3", "look", {})])
    async with minicpm(*script) as server:
        session = await opened(server)
        await session.text(before)
        await session.reply(3)
        await session.output("t1", result)
        reply = await session.reply(3)
        await session.close()
    refused = any(m.get("tool_call_id") == "t2" and m["content"] == outdated(name, args) for _, m in server.told)
    return [c["id"] for c in reply.calls], refused


@pytest.mark.parametrize("result", ["Sent.\nTree: unchanged\nAX: collected", CHANGED, BEFORE.replace("All Clear", "Clear"),
                                    CHANGED + '\n+\t52 menu button Window sharing, Actions: "AXShowMenu"'])  # macOS adds it
async def test_a_click_begun_before_the_result_runs_when_its_control_is_still_the_same(result):
    assert await early(ONE, result) == (["t2"], False)


@pytest.mark.parametrize(("call", "result"), [
    (ONE, CHANGED.replace("4, 9", "4, 20")),  # it is gone
    (ONE, CHANGED + "\n~\t\t20 button Delete"),  # it says something else now
    (ONE, CHANGED + "\n+\t60 dialog Save changes?"),  # something may lie over it
    (ONE, CHANGED + "\n+\t61 standard window Print"),
    (ONE, "0 window Calculator\nTree: full\n\t9 button All Clear"),
    (ONE, "Clicked."),  # nothing says what the window shows now
    (ONE, "ComputerUseError: no window\nTree: unchanged"),  # the step before it failed
    (ONE, "Not run: it needs a yes.\nTree: unchanged"),
    (("click", {"app": 2, "element": 20}), "Tree: unchanged"),  # another app's number
    (("click", {"app": 1, "x": 20, "y": 30}), "Tree: unchanged"),  # a place in an old picture
    (("type_text", {"app": 1, "text": "1"}), "Tree: unchanged"),  # the keyboard may be somewhere else now
])
async def test_other_steps_begun_before_the_result_are_refused(call, result):
    assert await early(call, result) == (["t3"], True)


@pytest.mark.parametrize("call", [("look", {"app": 1}), ("wait", {"app": 1, "seconds": 1})])
async def test_a_look_or_a_wait_begun_before_the_result_runs_whatever_it_says(call):
    assert await early(call, "ComputerUseError: no window") == (["t2"], False)


async def test_a_look_that_the_brain_adds_does_not_stop_a_click_begun_before_it():
    script = Second(calls=[("t1", *ONE)], begins="t2"), Second(calls=[("t2", *ONE)])
    async with minicpm(*script) as server:
        session = await opened(server)
        await session.text(BEFORE)
        await session.reply(3)
        await session.output("t1", "Sent.\nTree: unchanged")
        await session.text("The window at least 3 s after that click (read for you):\nTree: unchanged")
        reply = await session.reply(3)
        await session.close()
    assert [c["id"] for c in reply.calls] == ["t2"]


async def test_a_click_begun_before_the_person_said_more_is_refused():
    script = Second(calls=[("t1", *ONE)], begins="t2"), Second(calls=[("t2", *ONE)]), Second(calls=[("t3", "look", {})])
    async with minicpm(*script) as server:
        session = await opened(server)
        await session.text(BEFORE)
        await session.reply(3)
        await session.output("t1", "Tree: unchanged")
        await session.text("No, stop.")
        reply = await session.reply(3)
        await session.close()
    assert [c["id"] for c in reply.calls] == ["t3"]


async def test_a_call_that_nobody_waits_for_is_refused():
    async with minicpm(Second(calls=[("t1", "click", {})]), Second(calls=[("t2", "click", {})])) as server:
        session = await opened(server)
        await session.reply(3)
        session.listen(True)
        session.hear(LOUD)
        await until(lambda: any(m.get("tool_call_id") == "t2" for _, m in server.told))
        await session.close()
    assert [m["content"] for _, m in server.told if m.get("tool_call_id") == "t2"] == [outdated("click", {})]


async def test_sound_is_sent_once_in_whole_seconds_with_silence_after_it():
    async with minicpm() as server:
        session = await opened(server)
        session.listen(True)
        session.hear(LOUD[:len(LOUD) // 2])
        await asyncio.sleep(0.05)
        assert server.units == []  # half a second is not a unit
        session.hear(LOUD)
        await until(lambda: len(server.units) == 1)
        session.listen(False)
        asked = asyncio.create_task(session.reply(3))
        await until(lambda: len(server.units) >= 3)
        asked.cancel()
        await session.close()
    assert [round(loudness(u), 2) for u in server.units[:3]] == [0.5, 0.5, 0.0]


async def test_sound_that_the_model_is_too_slow_for_loses_its_oldest_part(caplog):
    held = asyncio.Event()
    async with minicpm(Second(after=held)) as server:
        session = await opened(server)
        session.listen(True)
        session.hear(LOUD)
        await until(lambda: len(server.units) == 1)
        for _ in range(minicpm_session.BACKLOG_S + 3):
            session.hear(LOUD)
        held.set()
        await session.close()
    assert "3.0 s of sound" in caplog.text


async def test_a_model_that_only_listens_gives_an_answer_with_no_call():
    async with minicpm(Second(says="Which one?")) as server:
        session = await opened(server)
        reply = await session.reply(5)
        await session.close()
    assert (reply.text, reply.calls) == ("Which one?", [])
    assert len(server.units) == minicpm_session.QUIET_UNITS


async def test_a_call_that_takes_many_units_is_waited_for():
    units = [Second(begins="t1"), *[Second()] * (minicpm_session.QUIET_UNITS + 2), Second(calls=[("t1", "click", {})])]
    async with minicpm(*units) as server:
        session = await opened(server)
        reply = await session.reply(5)
        await session.close()
    assert [c["id"] for c in reply.calls] == ["t1"]


async def test_the_context_is_estimated_when_the_server_does_not_say():
    async with minicpm(Second(calls=[("t1", "click", {})]), Second(calls=[("t2", "click", {})])) as server:
        session = await opened(server)
        before = (await session.reply(3)).input_tokens
        await session.output("t1", "word " * 3000)
        after = (await session.reply(3)).input_tokens
        await session.close()
    assert before > 0 and after - before > 3000


async def test_a_connection_that_ends_is_told_as_the_brain_knows_it():
    async with minicpm(Second(hangs_up=True)) as server:
        session = await opened(server)
        with pytest.raises(ConnectionClosedByModel):
            await session.reply(3)
        with pytest.raises(ConnectionClosedByModel):
            await session.reply(3)
        await session.close()


@pytest.mark.parametrize("message", [{"type": "error", "error": {"code": "bad_unit", "message": "Open Mail"}},
                                     {"type": "session.closed", "reason": "bad_unit"}])
async def test_an_error_of_the_server_gives_its_code_and_no_words(message):
    async with minicpm(Second(instead=message)) as server:
        session = await opened(server)
        with pytest.raises(ModelRefused, match="bad_unit") as refused:
            await session.reply(3)
        await session.close()
    assert "Open Mail" not in str(refused.value)


@pytest.mark.parametrize("refusal", [None, {"type": "session.closed", "reason": "local_model_busy"}])
async def test_it_waits_while_the_model_lets_go_of_the_session_before(refusal):
    async with minicpm(Second(calls=[("t1", "click", {})]), still_held=2, held_says=refusal) as server:
        session = await opened(server)
        reply = await session.reply(3)
        await session.close()
    assert server.connections == 3
    assert [c["id"] for c in reply.calls] == ["t1"]


async def test_a_model_that_never_lets_go_is_not_called_absent(monkeypatch):
    monkeypatch.setattr(minicpm_session, "RELEASE_LOOKS", 2)
    async with minicpm(still_held=99) as server:
        with pytest.raises(ConnectionClosedByModel):
            await opened(server)
    assert server.connections == 2


async def test_a_busy_model_is_refused_when_it_opens(monkeypatch):
    monkeypatch.setattr(minicpm_session, "RELEASE_LOOKS", 2)
    async with minicpm(refuses={"type": "session.closed", "reason": "local_model_busy"}) as server:
        with pytest.raises(ModelRefused, match="local_model_busy"):
            await opened(server)


async def test_no_server_says_where_it_was_looked_for():
    session = MiniCpmSession({URL_VARIABLE: "ws://127.0.0.1:9/v1/realtime"})
    with pytest.raises(ModelNotRunning, match="127.0.0.1:9"):
        await session.open("", ())


@pytest.mark.parametrize("url", ["wss://example.com/v1/realtime", "ws://192.168.1.4:8066/v1/realtime", "http://127.0.0.1:8066",
                                 "ws://me:secret@127.0.0.1:8066/v1/realtime", "ws://127.0.0.1.example.com/", "ws://[", """ ws://127.0.0.1:x/ """])
def test_only_a_plain_address_on_this_computer_is_taken(url):
    with pytest.raises(ConfigError):
        MiniCpmSession({URL_VARIABLE: url})


async def test_the_reply_ends_at_its_limit():
    held = asyncio.Event()
    async with minicpm(Second(after=held)) as server:
        session = await opened(server)
        with pytest.raises(TimeoutError):
            await session.reply(0.05)
        await session.close()


def test_the_brain_does_a_typed_task_on_it():
    async def task():
        script = Second(calls=[("t1", "look", {"app": 2})]), Second(calls=[("t2", "finish", {"answer": "It shows 7."})])
        async with minicpm(*script) as server:
            env = {"OPENSKYDIVE_BRAIN": live_brain.MINICPM_LIVE, URL_VARIABLE: server.url}
            brain = live_brain.LiveBrain(env, live_brain.wires(env, None), start=False)
            history = [SYSTEM, {"role": "user", "content": "Read the calculator"}]
            looked = await brain.ask(history, TOOLS)
            history += result(looked.calls[0]["id"], 'Window 1: "Calculator"\nTree: full\n1 text 7', png(40, 30))
            answer = await brain.ask(history, TOOLS)
            await brain.close()
        return brain.model, looked, answer, server

    model, looked, answer, server = asyncio.run(task())
    assert model == "MiniCPM-o 5.5"
    assert looked.calls[0]["name"] == "computer_use" and answer.text == "It shows 7."
    assert server.units[-1]["video_frames"] == [png(40, 30)]
    assert any("Calculator" in m.get("content", "") for _, m in server.told if m["type"] == "input.tool_result")


async def test_before_the_brain_has_a_picture_the_server_gets_a_readable_blank_one():
    image = pytest.importorskip("PIL.Image")
    async with minicpm(Second(calls=[("t1", "click", {})])) as server:
        session = await opened(server)
        await session.reply(3)
        await session.close()
    blank = image.open(io.BytesIO(base64.b64decode(server.units[0]["video_frames"][0])))
    blank.load()
    assert blank.size == (64, 64) and blank.getcolors() == [(64 * 64, 128)]


async def test_the_context_is_counted_from_the_first_word():
    """A Chinese character is about a token, and four other characters are one."""
    async with minicpm(Second(calls=[("t1", "click", {})]), Second(calls=[("t2", "click", {})])) as server:
        session = MiniCpmSession({URL_VARIABLE: server.url})
        await session.open("归档" * 300, (CLICK,))
        first = (await session.reply(3)).input_tokens
        await session.output("t1", "归档" * 500 + "abcd" * 100)
        second = (await session.reply(3)).input_tokens
        await session.close()
    plain = len(json.dumps(server.setup, ensure_ascii=False)) - 600
    assert (first, second - first) == (plain // 4 + 600 + minicpm_session.UNIT_TOKENS, 1100 + minicpm_session.UNIT_TOKENS)
    assert [u["input_id"] for u in server.units] == ["u0", "u1"]


async def test_a_look_begun_before_the_last_question_is_refused():
    """It was asked for two results ago."""
    script = (Second(calls=[("t1", "click", {"app": 1, "element": 9})], begins="t2"), Second(calls=[("t3", "look", {})]),
              Second(calls=[("t2", "look", {"part": "归档"})]), Second(calls=[("t4", "look", {})]))
    async with minicpm(*script) as server:
        session = await opened(server)
        await session.reply(3)
        await session.output("t1", BEFORE)
        await session.reply(3)
        await session.output("t3", BEFORE)
        reply = await session.reply(3)
        await session.close()
    assert [c["id"] for c in reply.calls] == ["t4"]
    told = [m["content"] for _, m in server.told if m.get("tool_call_id") == "t2"]
    assert len(told) == 1 and '"归档"' in told[0]


async def test_the_app_of_the_last_action_is_the_one_a_click_may_go_on_in():
    first = [("t0", "click", {"app": 2, "element": 5}), ("t1", "click", {"app": 1, "element": 9})]
    async with minicpm(Second(calls=first, begins="t2"), Second(calls=[("t2", *ONE)])) as server:
        session = await opened(server)
        await session.text(BEFORE)
        await session.reply(3)
        await session.output("t1", CHANGED)
        reply = await session.reply(3)
        await session.close()
    assert [c["id"] for c in reply.calls] == ["t2"]


async def test_quiet_counts_from_the_end_of_a_call_that_came_to_nothing():
    async with minicpm(Second(begins="t1"), Second(broken="t1")) as server:
        session = await opened(server)
        reply = await session.reply(3)
        await session.close()
    assert reply.calls == [] and len(server.units) == 1 + minicpm_session.QUIET_UNITS


async def test_a_connection_that_ends_while_nobody_asks_is_told_at_the_next_question(caplog):
    async with minicpm(Second(hangs_up=True)) as server:
        session = await opened(server)
        session.listen(True)
        session.hear(LOUD)
        await asyncio.wait({session._running}, timeout=3)
        with pytest.raises(ConnectionClosedByModel):
            await session.reply(3)
        assert session._running.exception() is None
        await session.close()


async def test_it_opens_again_from_nothing():
    """The brain opens it anew when the context has grown: what the last conversation held does not count."""
    async with minicpm(Second(calls=[("t1", "click", {})], tokens=9000), Second(calls=[("t2", "click", {})])) as server:
        session = await opened(server)
        await session.picture(png(40, 30))
        first = await session.reply(3)
        await session.open("You click.", (CLICK,))
        second = await session.reply(3)
        await session.close()
    assert first.input_tokens == 9000 and second.input_tokens < 1000
    assert server.connections == 2 and server.units[1]["video_frames"] == [minicpm_session.BLANK]


async def test_sound_dropped_in_one_session_is_told_once(caplog):
    held = asyncio.Event()
    async with minicpm(Second(after=held)) as server:
        session = await opened(server)
        session.listen(True)
        session.hear(LOUD * (minicpm_session.BACKLOG_S + 1))
        await session.close()
        await session.close()
        held.set()
    assert caplog.text.count("of sound was dropped") == 1


async def test_an_opening_that_takes_too_long_says_so_and_frees_the_server(monkeypatch):
    monkeypatch.setattr(minicpm_session, "OPEN_S", 0.2)
    async with minicpm() as server:
        server.slow = asyncio.Event()
        with pytest.raises(TimeoutError):
            await opened(server)
        await until(lambda: server.left == 1)
