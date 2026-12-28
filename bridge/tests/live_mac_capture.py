"""Check the local screen helper on a manually selected disposable Mac."""

import os
import sys
from pathlib import Path

import pytest
from PIL import Image

from openskydive_bridge import screen_stream
from openskydive_bridge.computer_capture import capture_for
from tests.live_desktop import hosted, pictures, prompts
from tests.test_local_answers import Told


def verify_picture(path: Path, size: tuple[int, int]) -> None:
    with Image.open(path) as saved:
        assert saved.format == "PNG" and saved.size == size
        saved.verify()


@pytest.mark.asyncio
async def test_mac_capture() -> None:
    if sys.platform != "darwin" or not hosted(os.environ):
        raise RuntimeError("requires a manual hosted Mac session")
    assert screen_stream.offered() is None
    main, = [display for display in screen_stream.list_displays() if display["main"]]
    size = int(main["pixel_width"]), int(main["pixel_height"])
    folder = Path.home() / "Desktop"
    before = pictures(folder)
    capture = capture_for(sys.platform, os.environ)
    assert capture is not None
    told = Told()
    told.session.use_capture(capture)
    words = prompts(os.environ["DESKTOP_LANGUAGE"])[2]
    await told.says(words)
    assert told.kinds[-1] == "done", told.said
    if told.planner.queries:
        assert len(told.planner.queries) == 1 and "Screen Recording" in told.said[0]
        assert pictures(folder) == before
        print("Verified a single handoff without a local image for", words)
        return
    picture, = pictures(folder) - before
    assert picture.name in told.said[0]
    verify_picture(picture, size)
    print("Verified the main display PNG without a model call for", words, size)
