"""A stop while watch_and_click opens the screen stream: the stream's helper goes on capturing until its source is closed."""

import asyncio
import threading
import time

import pytest

from openskydive_bridge.frame_source import Refused, open_source
from openskydive_bridge.watch_click import WatchAndClick

from . import test_watch_area as area
from . import test_watch_click as control
from .desk_fakes import StillDesk, overlay_freed, overlay_ready


class Source:
    """A stream whose first frame never comes; ``busy`` is set while the loop waits for it."""

    def __init__(self):
        self.closed, self.busy = threading.Event(), threading.Event()

    def next(self, after, wait):
        self.after = after
        self.busy.set()
        self.closed.wait(5)

    def window_change(self):
        return None

    def close(self):
        self.closed.set()


class Opening:
    """An opener that waits until it is let go."""

    def __init__(self, gives):
        self.gives, self.begun, self.go = gives, threading.Event(), threading.Event()

    def __call__(self, *args):
        self.args = args
        self.begun.set()
        self.go.wait(5)
        if isinstance(self.gives, Exception):
            raise self.gives
        return self.gives


def control_mode(frames):
    desk = control.Desk()
    loop = WatchAndClick(desk.read, control.Model(desk), desk.step, desk.authorize, watch=control.Hands(), holds=lambda: 0,
                         front=lambda: 5, system="linux", frames=frames)
    return loop({"app": "Wizard", "target": "Next"})


def area_mode(frames):
    desk = area.Desk(area.moving(50))
    desk.clock = time.monotonic
    loop = WatchAndClick(desk.read, area.Model(desk), desk.step, desk.authorize, watch=area.Hands(), holds=lambda: 0,
                         front=lambda: 5, system="darwin", desk=StillDesk(), hands_busy=overlay_ready,
                         hands_free=overlay_freed, frames=frames)
    return loop({"app": 7, "target": "the lit cell", "region": area.REGION})


async def stopped_when(task: asyncio.Task, seen: threading.Event) -> None:
    assert await asyncio.to_thread(seen.wait, 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.parametrize("mode", [control_mode, area_mode])
async def test_a_stream_still_opening_at_a_stop_is_closed_once_it_is_open(mode):
    source = Source()
    opening = Opening(source)
    await stopped_when(asyncio.ensure_future(mode(opening)), opening.begun)
    assert not source.closed.is_set()  # it is not open yet
    caption, title, *_ = opening.args
    assert title in caption
    opening.go.set()
    assert await asyncio.to_thread(source.closed.wait, 5)


@pytest.mark.parametrize("mode", [control_mode, area_mode])
async def test_a_stream_whose_first_frame_is_awaited_at_a_stop_is_closed(mode):
    source = Source()
    await stopped_when(asyncio.ensure_future(mode(lambda *args: source)), source.busy)
    assert source.closed.is_set() and source.after == -1  # any frame would do


@pytest.mark.parametrize("gives", [OSError("no helper"), "no screen stream here", Refused("not on this desktop")])
async def test_an_opener_that_gives_no_stream_after_a_stop_leaves_nothing_to_close(gives, caplog):
    opening = Opening(gives)
    trouble = []
    asyncio.get_running_loop().set_exception_handler(lambda loop, context: trouble.append(context))
    await stopped_when(asyncio.ensure_future(open_source(asyncio.to_thread, opening)), opening.begun)
    opening.go.set()
    await asyncio.sleep(0.05)
    assert trouble == [] and "exception" not in caplog.text


async def test_a_source_that_cannot_be_closed_does_not_disturb_the_bridge():
    class Stuck(Source):
        def close(self):
            super().close()
            raise OSError("the helper is gone")

    source = Stuck()
    opening = Opening(source)
    trouble = []
    asyncio.get_running_loop().set_exception_handler(lambda loop, context: trouble.append(context))
    await stopped_when(asyncio.ensure_future(open_source(asyncio.to_thread, opening)), opening.begun)
    opening.go.set()
    assert await asyncio.to_thread(source.closed.wait, 5)
    await asyncio.sleep(0.05)
    assert trouble == []


async def test_a_stream_that_opens_with_no_stop_is_handed_over_open():
    source = Source()
    assert await open_source(asyncio.to_thread, lambda *args: source) is source
    await asyncio.sleep(0.05)
    assert not source.closed.is_set()
