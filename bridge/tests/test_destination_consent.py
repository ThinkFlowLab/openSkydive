import asyncio
from collections.abc import Callable

import pytest

from openskydive_bridge.protocol import Command
from tests.test_local_answers import Told

REQUESTS = ("switch to Notes", "hide Notes", "open Downloads", "show my latest download",
            'make a folder named "Travel Plans" in Downloads', "zip the selected file", "rename the selected file to Plans")


@pytest.mark.asyncio
@pytest.mark.parametrize("words", REQUESTS)
@pytest.mark.parametrize("reason", ["mode", "background", "ended", "same"])
async def test_dispatch_permission_covers_the_current_mode_and_connection(words: str, reason: str) -> None:
    trial = Told()
    before = asyncio.Event()
    release = asyncio.Event()
    loop = asyncio.get_running_loop()
    grants = []

    def apply(allowed: Callable[[], bool]) -> bool:
        loop.call_soon_threadsafe(before.set)
        asyncio.run_coroutine_threadsafe(release.wait(), loop).result(timeout=4)
        grants.append(allowed())
        return grants[-1]

    def place(name: str, allowed: Callable[[], bool]) -> bool:
        return apply(allowed)

    trial.session.use_switch(lambda name: apply)
    trial.session.use_hide(lambda name: apply)
    trial.session.use_folders(place)
    trial.session.use_downloads(place)
    trial.session.use_create_folder(place)
    trial.session.use_zip(place)
    trial.session.use_rename(place)
    task = asyncio.create_task(trial.says(words))
    try:
        await asyncio.wait_for(before.wait(), 1)
        if reason == "ended":
            trial.session.input_ended()
        elif reason != "same":
            await trial.session.handle(Command("set_mode", {"mode": "dry" if reason == "mode" else "act", "background": reason == "background"}))
    finally:
        release.set()
        await task
    assert grants == [reason != "ended"] and not trial.planner.queries
