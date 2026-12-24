"""The realtime wire and the actual tool handoff, with a controllable response boundary."""
import asyncio
import json

import pytest

from openskydive_bridge.live_brain import LiveBrain, QwenWire
from .test_live_brain import ENV, TOOLS, result


class Socket:
    def __init__(self):
        self.events = asyncio.Queue()
        self.waiting = asyncio.Event()
        self.sent = []
        self.events.put_nowait({"type": "response.created", "response": {"id": "r"}})
        self.output = []

    async def send(self, raw):
        self.sent.append(json.loads(raw))

    async def recv(self):
        if self.events.empty():
            self.waiting.set()
        return json.dumps(await self.events.get())

    def call(self, name="look", app=1, window=0, id="first"):
        item = {"name": name, "call_id": id, "arguments": json.dumps({"app": app, "window": window})}
        self.events.put_nowait({"type": "response.function_call_arguments.done", "response_id": "r",
                                "output_index": len(self.output), **item})
        self.output.append(item)

    def end(self, status="completed"):
        self.events.put_nowait({"type": "response.done", "response": {"id": "r", "status": status, "output": self.output,
                                 "usage": {"input_tokens": 123, "output_tokens": 4}}})


def setup(mode):
    env = dict(ENV, OPENSKYDIVE_STREAM_EXECUTION=mode)
    wire = QwenWire(env)
    socket = wire.ws = Socket()
    b = LiveBrain(env, lambda: wire, start=False)
    b._wire = wire
    b._signature = ("computer_use", "run_plan")
    b._windowed = {1}
    b._note_window("look", 1, "Image: Window 0")
    return b, socket


@pytest.mark.asyncio
async def test_read_handed_to_agent_before_end_but_result_waits_for_usage():
    b, ws = setup("read")
    ws.call()
    history = [{"role": "user", "content": "Read the counter"}]
    reply = await asyncio.wait_for(b.ask(history, TOOLS), 1)
    assert len(reply.calls) == 1 and reply.calls[0]["id"] == "first"
    assert 'app.read(view="both", window=0' in reply.calls[0]["args"]["code"]
    following = asyncio.create_task(b.ask(history + result("first", "counter 17"), TOOLS))
    await asyncio.sleep(0)
    assert not any(e["type"] == "conversation.item.create" and e["item"]["type"] == "function_call_output"
                   for e in ws.sent)
    ws.end()
    ws.events.put_nowait({"type": "response.function_call_arguments.done", "call_id": "answer", "name": "finish",
                          "arguments": '{"answer":"17"}'})
    ws.end()
    assert (await asyncio.wait_for(following, 1)).text == "17"
    assert [e["item"]["call_id"] for e in ws.sent if e.get("item", {}).get("type") == "function_call_output"] == ["first"]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,name,window", [
    ("off", "look", 0), ("observe", "look", 0), ("read", "look", 9),
    ("read", "look", None), ("read", "press", 0), ("read", "steps", 0), ("read", "apps", 0),
])
async def test_never_skip_an_ineligible_call(mode, name, window):
    b, ws = setup(mode)
    marks = []
    b.mark = lambda event, **fields: marks.append(fields)
    ws.call(name, window=window)
    ws.call(id="second")
    task = asyncio.create_task(b._reply(actions=True))
    await asyncio.wait_for(ws.waiting.wait(), 1)
    await asyncio.sleep(0)
    assert not task.done()
    ws.end()
    assert len((await asyncio.wait_for(task, 1)).calls) == 2
    if mode == "off":
        assert not marks
    else:
        mark, = marks
        assert mark["eligible"] == (mode == "observe")
        assert mark["packed"] == (name in ("press", "steps"))
        assert not mark["early"] and mark["first_ms"] <= mark["end_ms"]


@pytest.mark.asyncio
async def test_buffered_events_need_no_background_reader():
    b, ws = setup("read")
    ws.call()
    ws.end()
    await b.ask([{"role": "user", "content": "Read"}], TOOLS)
    assert b._tail is None and b.spent > 0


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["disconnect", "cancelled", "mismatch", "duplicate", "pause", "stop", "click"])
async def test_reconcile_before_sharing(ending):
    from openskydive_bridge.live_brain import AgentFailed

    b, ws = setup("read")
    ws.call()
    await asyncio.wait_for(b.ask([{"role": "user", "content": "Read"}], TOOLS), 1)
    if ending == "stop":
        b.run_over()
    elif ending == "disconnect":
        ws.events.put_nowait({"type": "error"})
    elif ending == "mismatch":
        ws.output[0]["arguments"] = "{}"
    elif ending == "duplicate":
        ws.call()
    elif ending == "pause":
        b.invalidate_read()
    elif ending == "click":
        ws.call("click", id="later")
    ws.end("cancelled" if ending == "cancelled" else "completed")
    if ending in ("disconnect", "cancelled", "mismatch", "duplicate"):
        with pytest.raises(ConnectionError if ending == "disconnect" else AgentFailed):
            await b._finish_read()
    else:
        await b._finish_read()
    assert b._tail is None and not b._queue
    if ending == "click":
        assert "later" in b._unrun and b._context == 123
    else:
        assert not b._clean
        assert "private" not in str(b._as_given(result("first", "private")))


@pytest.mark.asyncio
async def test_usage_arriving_between_agent_calls_is_reported_once():
    pytest.importorskip("openjiuwen")
    from openskydive_bridge.live_brain import BrainClient

    b, ws = setup("read")
    client = BrainClient(b)
    ws.call()
    history = [{"role": "user", "content": "Read"}]
    first = await asyncio.wait_for(client.invoke(history, tools=TOOLS), 3)
    assert first.tool_calls[0].id == "first"
    ws.end()
    await b._tail
    assert b.spent > 0
    ws.events.put_nowait({"type": "response.function_call_arguments.done", "call_id": "answer", "name": "finish",
                          "arguments": '{"answer":"17"}'})
    ws.end()
    second = await client.invoke(history + result("first", "counter 17"), tools=TOOLS)
    assert first.usage_metadata.total_cost == 0
    assert second.usage_metadata.total_cost == round(b.spent, 6)


@pytest.mark.asyncio
async def test_changed_tools_discard_the_pending_read():
    b, ws = setup("read")
    ws.call()
    history = [{"role": "user", "content": "Read"}]
    await asyncio.wait_for(b.ask(history, TOOLS), 1)
    ws.end()
    with pytest.raises(RuntimeError, match="computer_use"):
        await b.ask(history + result("first", "private"), [])
    assert not b._clean and b._is_kept("first")


@pytest.mark.asyncio
async def test_pause_before_complete_arguments_prevents_early_release():
    b, ws = setup("read")
    task = asyncio.create_task(b._reply(actions=True))
    await asyncio.wait_for(ws.waiting.wait(), 1)
    ws.waiting.clear()
    b.invalidate_read()
    ws.call()
    await asyncio.wait_for(ws.waiting.wait(), 1)
    await asyncio.sleep(0)
    assert not task.done()
    ws.end()
    await asyncio.wait_for(task, 1)
    assert b._tail is None
