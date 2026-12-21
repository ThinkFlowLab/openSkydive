"""What reaches the mock model on a task with desktop screenshots. No live driver or credentials."""
import base64
import io
import random

import pytest
from PIL import Image

from .jiuwen_stand_ins import Connection, ScriptedModel, text_reply, tool_reply
from .test_jiuwen_agent import _agent, _allow, needs_computer_use  # noqa: F401


def _png():
    buf = io.BytesIO()
    pixels = random.Random(413).randbytes(320 * 180 * 3)
    Image.frombytes("RGB", (320, 180), pixels).save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


class Window(Connection):
    def __init__(self):
        super().__init__()
        self.png = _png()
        self.reads = 0

    async def call(self, name, inputs):
        from mcp.types import CallToolResult, ImageContent, TextContent

        if name != "computer_use" or ".read(" not in inputs.get("code", ""):
            return await super().call(name, inputs)
        self.reads += 1
        return CallToolResult(content=[
            TextContent(type="text", text=f"Read number {self.reads}"),
            ImageContent(type="image", mimeType="image/png", data=self.png),
        ])


def images(request):
    return [part["image_url"]["url"] for m in request["messages"] if isinstance(m["content"], list)
            for part in m["content"] if part["type"] == "image_url"]


@pytest.mark.parametrize("reads,limit", [(1, 256 * 1024), (4, 256 * 1024), (5, 1024 * 1024)])
async def test_simple_screen_task_with_limited_model_gateway(needs_computer_use, reads, limit):
    look = tool_reply(("computer_use", {"title": "Look", "code": "computer.app('Calc').read(view='image')"}))
    model = ScriptedModel([look] * reads + [text_reply("Done.")], max_bytes=limit)
    window = Window()
    agent = _agent(model, window)
    try:
        answer = await agent.run("Read Calculator", "small", lambda *args: None, _allow)
        assert answer == "Done."
        assert window.reads == reads
        assert model.sizes[-1] <= limit
        assert len(model.requests) <= reads + 2
        if limit == 1024 * 1024:
            assert max(model.sizes) <= limit  # no need to wait for a 413 on accumulated history
        else:
            assert model.sizes[1] > limit and max(model.sizes[2:]) <= limit
        latest = images(model.requests[-1])[-1]
        assert Image.open(io.BytesIO(base64.b64decode(latest.split(",")[1]))).size == (320, 180)
        assert sum(m["role"] == "tool" for m in model.requests[-1]["messages"]) == reads
    finally:
        await agent.close()
        model.close()
