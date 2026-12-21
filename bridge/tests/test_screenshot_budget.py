"""Pure request tests run without a model SDK, network or desktop."""
import base64
from copy import deepcopy
import io
import random
from types import SimpleNamespace

import pytest
from PIL import Image

from openskydive_bridge import screenshot_budget as budget


def picture(size=(160, 90)):
    png = io.BytesIO()
    pixels = random.Random(413).randbytes(size[0] * size[1] * 3)
    Image.frombytes("RGB", size, pixels).save(png, "PNG")
    url = "data:image/png;base64," + base64.b64encode(png.getvalue()).decode()
    return {"type": "image_url", "image_url": {"url": url, "detail": "high"}}


def tool(*blocks):
    return {"role": "tool", "tool_call_id": "c1", "content": list(blocks)}


def url(part):
    return part["image_url"]["url"]


async def test_normal_requests_keep_each_screen_even_when_history_exceeds_the_budget():
    shot = picture((320, 180))
    messages = [tool(shot) for _ in range(6)]
    assert budget._image_bytes(messages) > budget.IMAGE_BUDGET
    sent = await budget._fit(messages)
    assert len(sent) == len(messages)
    assert budget._image_bytes(sent) < budget._image_bytes(messages)
    # Appending a screen must leave the already cached prefix byte-for-byte unchanged.
    for end in range(1, len(messages)):
        assert sent[:end] == await budget._fit(messages[:end])
    for message in sent:
        part, = message["content"]
        assert part["type"] == "image_url"
        assert Image.open(io.BytesIO(base64.b64decode(url(part).split(",")[1]))).size == (320, 180)


async def test_only_old_desktop_pictures_are_omitted_after_413_and_history_is_unchanged():
    shot = picture()
    reference = {"role": "user", "content": [shot]}
    call = {"role": "assistant", "tool_calls": [{"id": "c1", "extra_content": {"signature": "abc"}}]}
    receipt = {"type": "text", "text": "Sent once"}
    messages = [reference, call, tool(shot, receipt), tool(receipt),
                {"role": "user", "content": [shot, shot]}]
    original = deepcopy(messages)
    assert await budget._fit(messages) is messages
    sent = await budget._fit(messages, compact=True)
    assert sent[:2] == [reference, call]
    assert sent[2]["content"][0]["type"] == "text" and "omitted" in sent[2]["content"][0]["text"]
    assert sent[2]["content"][1] == receipt and sent[2]["tool_call_id"] == "c1"
    assert sent[3] == messages[3] and messages == original
    assert len(sent[4]["content"]) == 2
    assert all(block["type"] == "image_url" for block in sent[4]["content"])


@pytest.mark.parametrize("count", [1, 2])
async def test_large_current_capture_keeps_every_tile_at_its_original_size(count):
    size = (1920 // count, 1080)
    shot = picture(size)
    messages = [tool(*([shot] * count))]
    sent = await budget._fit(messages)
    tiles = sent[0]["content"]
    assert len(tiles) == count
    assert sum(len(url(tile)) for tile in tiles) <= budget.IMAGE_BUDGET
    for tile in tiles:
        assert url(tile).startswith("data:image/jpeg;base64,")
        assert tile["image_url"]["detail"] == "high"
        assert Image.open(io.BytesIO(base64.b64decode(url(tile).split(",")[1]))).size == size
    assert url(shot).startswith("data:image/png;base64,")


class Client:
    def __init__(self, errors, *, partial=False):
        self.sent = []
        self.errors = list(errors)
        self.partial = partial

    def _send(self, messages, kwargs):
        self.sent.append((messages, kwargs))
        if self.errors:
            raise self.errors.pop(0)
        return "ok"

    async def invoke(self, messages, **kwargs):
        return self._send(messages, kwargs)

    async def stream(self, messages, **kwargs):
        if self.partial:
            yield "first"
        yield self._send(messages, kwargs)


def setup(errors, *, partial=False):
    client = Client(errors, partial=partial)
    limits = budget.ScreenshotBudget()
    limits.install(SimpleNamespace(_client=client))
    limits.begin("a")
    return client, limits


@pytest.mark.parametrize("stream", [False, True])
async def test_only_the_rejected_model_call_is_retried_and_the_next_task_starts_fresh(stream):
    client, limits = setup([RuntimeError("HTTP 413")])
    messages = [tool(picture())]
    if stream:
        assert [x async for x in client.stream(messages, model="m")] == ["ok"]
    else:
        assert await client.invoke(messages, model="m") == "ok"
    assert len(client.sent) == 2
    assert client.sent[0] == (messages, {"model": "m"})
    smaller, kwargs = client.sent[1]
    assert kwargs == {"model": "m"}
    assert len(url(smaller[0]["content"][0])) < len(url(messages[0]["content"][0]))
    limits.begin("a")
    await client.invoke(messages)
    assert client.sent[-1][0] == smaller
    limits.begin("b")
    await client.invoke(messages)
    assert client.sent[-1][0] is messages


async def test_no_stream_replay_after_the_first_chunk():
    client, _ = setup([RuntimeError("HTTP 413")], partial=True)
    stream = client.stream([tool(picture())])
    assert await anext(stream) == "first"
    with pytest.raises(RuntimeError, match="413"):
        await anext(stream)
    assert len(client.sent) == 1


async def test_a_large_capture_matches_the_accepted_retry_on_the_next_call():
    client, _ = setup([RuntimeError("HTTP 413")])
    messages = [tool(picture((640, 360)))]
    await client.invoke(messages)
    first, retry = [sent[0] for sent in client.sent]
    assert len(url(retry[0]["content"][0])) < len(url(first[0]["content"][0]))
    await client.invoke([*messages, {"role": "user", "content": "And the title?"}])
    assert client.sent[-1][0][0] == retry[0]


async def test_no_retry_if_already_at_the_smallest_encoding(monkeypatch):
    client, _ = setup([RuntimeError("HTTP 413")])
    monkeypatch.setattr(budget, "IMAGE_BUDGET", 1)
    monkeypatch.setattr(budget, "COMPACT_BUDGET", 1)
    with pytest.raises(RuntimeError, match="413"):
        await client.invoke([tool(picture())])
    assert len(client.sent) == 1


@pytest.mark.parametrize("error,messages", [
    ("HTTP 413", [{"role": "user", "content": [picture()]}]),
    ("HTTP 413", [tool({"type": "text", "text": "a long tool reply"})]),
    ("HTTP 413", [tool({"type": "image_url", "image_url": {"url": "data:image/png;base64,bad"}})]),
    ("HTTP 429", [tool(picture())]),
])
async def test_no_retry_for_unshrinkable_requests_or_other_errors(error, messages):
    client, _ = setup([RuntimeError(error)])
    with pytest.raises(RuntimeError, match=error):
        await client.invoke(messages)
    assert len(client.sent) == 1


async def test_a_second_rejection_stops_the_run():
    client, _ = setup([RuntimeError("HTTP 413"), RuntimeError("HTTP 413 again")])
    with pytest.raises(RuntimeError, match="again"):
        await client.invoke([tool(picture())])
    assert len(client.sent) == 2
