import asyncio
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from openskydive_bridge.protocol import Command
from tests.test_local_answers import Told
from tests.test_sound import FakeSound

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


@pytest.mark.asyncio
@pytest.mark.parametrize("ended", [False, True])
@pytest.mark.parametrize("words", ["lock the screen", "dark mode on", "take a screenshot", "pause the music", "volume 60",
                                   "open wikipedia.org", "set a timer for 5 minutes"])
async def test_a_local_change_needs_the_app_connected(tmp_path: Path, monkeypatch, words: str, ended: bool) -> None:
    sound, timers = FakeSound(), tmp_path / "timers.json"
    trial = Told(sound=sound)
    session = trial.session
    done: list[str] = []

    def change(allowed: Callable[[], bool]) -> bool:
        if allowed():
            done.append("changed")
        return True

    def capture(allowed: Callable[[], bool]) -> Path:
        change(allowed)
        return tmp_path / "image.png"

    session.use_lock(change)
    session.use_appearance(lambda dark, allowed: change(allowed))
    session.use_capture(capture)
    session.use_media(SimpleNamespace(ask=lambda wish, allowed: change(allowed)))
    session.use_browser(lambda address: change(lambda: True))
    session.use_timers(timers)
    admit = session._arbiter.admit

    async def leave() -> None:
        if ended:
            session.input_ended()
        await admit()

    monkeypatch.setattr(session._arbiter, "admit", leave)
    await trial.says(words)
    assert bool(done or sound.set or timers.exists()) is not ended
    assert not trial.planner.queries
