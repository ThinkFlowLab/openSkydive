"""Verify the foreground process on a disposable Mac."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from openskydive_bridge.app_switch import lookup, resolve
from openskydive_bridge.computer_media import settled
from openskydive_bridge.foreground import MacForeground
from openskydive_bridge.protocol import Command
from tests.live_desktop import hosted
from tests.test_local_answers import Told

PLATFORM = sys.platform


def prepared(front: int | None) -> bool:
    editor = lookup("TextEdit")
    return editor is not None and front == editor.pid and lookup("Finder") is not None


def prepare_apps(folder: Path, front: MacForeground) -> None:
    note = folder / "switch.txt"
    note.write_text("test")
    subprocess.run(["/usr/bin/open", "-a", "Finder", str(folder)], check=True, timeout=5)
    assert settled(lambda: (finder := lookup("Finder")) is not None and front.front() == finder.pid), "Finder did not activate"
    subprocess.run(["/usr/bin/open", "-a", "TextEdit", str(note)], check=True, timeout=5)
    assert settled(lambda: prepared(front.front())), "TextEdit did not activate with Finder running"


async def request_switch(trial: Told, words: str) -> None:
    try:
        await trial.session.handle(Command("start", {"task": "t", "text": words, "mode": "act"}))
        worker = trial.session._worker
        if worker is not None:
            await worker
        assert trial._events[-1].type == "done", trial._events[-1]
    finally:
        await trial.session.close()


@pytest.mark.asyncio
async def test_switch_between_apps() -> None:
    if PLATFORM != "darwin" or not hosted(os.environ):
        raise RuntimeError("requires a manual hosted Mac session")
    with tempfile.TemporaryDirectory() as folder:
        front = MacForeground()
        prepare_apps(Path(folder), front)
        for words, app, start in (("switch to Finder", "Finder", "TextEdit"), ("切换到TextEdit", "TextEdit", "Finder")):
            initial = lookup(start)
            assert initial is not None and front.front() == initial.pid, f"Expected {start} in front"
            target = lookup(app)
            assert target is not None and initial.pid != target.pid
            trial = Told()
            trial.session.use_switch(resolve)
            await request_switch(trial, words)
            assert not trial.planner.queries and not trial.desktop.calls
            assert front.front() == target.pid
            print("Verified foreground process for", words)
        missing = Told()
        missing.session.use_switch(resolve)
        await request_switch(missing, "switch to UnlistedExample")
        assert len(missing.planner.queries) == 1 and front.front() == target.pid
