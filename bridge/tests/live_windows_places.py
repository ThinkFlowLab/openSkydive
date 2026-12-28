"""Check typed folder requests on a disposable Windows desktop."""

import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Protocol

import pytest

from openskydive_bridge import driver_patches, explorer_selection
from openskydive_bridge.agent_port import Authorize
from openskydive_bridge.computer_media import settled
from openskydive_bridge.foreground import WindowsFront
from openskydive_bridge.open_first import only_answer
from openskydive_bridge.real_desktop import ComputerUseDesktop
from tests.live_desktop import hosted
from tests.test_open_first import act, agent_with, authorizing

if sys.platform == "win32":
    from win32com.client import Dispatch

PLATFORM = sys.platform


class Driver(Protocol):
    async def call(self, name: str, inputs: dict[str, str]) -> SimpleNamespace: ...


class Folders:
    def __init__(self, connection: Driver) -> None:
        self.connection = connection

    async def call(self, name: str, inputs: dict[str, str]) -> SimpleNamespace:
        reply = await self.connection.call(name, inputs)
        text = "\n".join(block.text for block in reply.content if block.type == "text")
        return SimpleNamespace(success=not reply.isError, data={"content": text}, error=text if reply.isError else None)


def first_request(asked: list[tuple[str, str]], words: str) -> Authorize:
    check = authorizing(asked, words=words)
    check.first_task = True
    return check


def front_folder(folder: Path) -> bool:
    active = WindowsFront().identity()
    windows = explorer_selection._find(Dispatch("Shell.Application"), str(folder))
    return active is not None and len(windows) == 1 and windows[0].HWND == active[1]


@pytest.mark.asyncio
async def test_windows_places() -> None:
    if PLATFORM != "win32" or not hosted(os.environ):
        raise RuntimeError("requires a manual hosted Windows session")
    assert driver_patches.offers_places()
    desktop = ComputerUseDesktop()
    try:
        await desktop.prepare()
        for words, folder in (("open the Downloads folder", "Downloads"), ("打开文档文件夹", "Documents")):
            path = Path.home() / folder
            path.mkdir(exist_ok=True)
            assert not front_folder(path)
            sent, asked = [], []
            agent = agent_with(Folders(desktop._connected()), sent)
            answer = await agent.run(act(words), "c", lambda kind, data: None, first_request(asked, words))
            assert (len(sent), len(asked)) == (0, 1)
            assert answer.startswith(only_answer("place:" + folder.lower(), words)), answer
            assert settled(lambda: front_folder(path))
            print("Verified Explorer path and zero planner calls for", words)
    finally:
        await desktop.close()
