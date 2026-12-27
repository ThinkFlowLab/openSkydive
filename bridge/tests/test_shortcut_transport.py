import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from openskydive_bridge import driver_patches
from openskydive_bridge.instant_agent import _WithRealKeys
from openskydive_bridge.real_desktop import ComputerUseDesktop

from .test_agreed_paste import KINDS, agent_of
from .test_driver_patches import PATCHED, _other_python


@pytest.mark.parametrize("kind", KINDS)
async def test_every_call_of_an_agent_tells_the_driver_and_the_model_cannot_say_it(kind, monkeypatch):
    pytest.importorskip("openjiuwen")
    agent, sent = agent_of(kind, monkeypatch, None)
    await agent._toolkit.call("computer_use", {"title": "Look", "code": "x = 0", "_ask_first": []})
    agent._authorize.not_asked = lambda code: ["ctrl+w"] if "press" in code else None  # noqa: SLF001
    for code in ('app.press_key("a")', "x = 1"):
        await agent._toolkit.call("computer_use", {"title": "Go on", "code": code, "_ask_first": []})  # noqa: SLF001
    assert "_ask_first" not in sent[0] and "_ask_first" not in sent[2]
    assert sent[1]["_ask_first"] == ["ctrl+w"]


async def test_the_desktop_gives_the_list_beside_the_code(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(driver_patches, "offers_front_keys", lambda: True)
    sent = []

    class Connection:
        async def call(self, name, arguments, **options):
            sent.append((arguments, options))
            return SimpleNamespace(model_dump=lambda **_: {"content": [], "isError": False})

    desktop = ComputerUseDesktop()
    desktop._connection = Connection()  # noqa: SLF001
    await _WithRealKeys(desktop, "ctrl+tab").call("Next tab", "x", ask_first=["ctrl+w"])
    await desktop.call("Look", "x")
    call = {"title": "Next tab", "code": "x"}
    assert sent == [({**call, "_ask_first": ["ctrl+w"]}, {"real_keys": "ctrl+tab"}), ({**call, "title": "Look"}, {})]


@pytest.mark.driver_patches
@pytest.mark.parametrize("revision, offered", ((None, False), (0, False), (1, True)))
def test_a_driver_with_the_patch_s_file_is_told(tmp_path, monkeypatch, revision, offered):
    (tmp_path / "session").mkdir()
    if revision is not None:
        (tmp_path / "session" / "ask_first.py").write_text(f'"""x"""\nREVISION = {revision}\n')
    monkeypatch.setattr(driver_patches, "_find", lambda name: SimpleNamespace(submodule_search_locations=[tmp_path]))
    assert driver_patches.offers_ask_first() is offered

@pytest.mark.driver_patches
@pytest.mark.skipif(sys.platform == "win32", reason="The driver fixture starts a shell script.")
def test_shortcuts_require_both_driver_installations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    marker = "computer_use/session/ask_first.py"
    source = "REVISION = 1\n"
    python = _other_python(tmp_path, {**PATCHED, marker: source})
    monkeypatch.setenv(driver_patches.DRIVER_PYTHON, python)
    monkeypatch.setattr(driver_patches, "_find", lambda name: SimpleNamespace(submodule_search_locations=[tmp_path]))
    assert not driver_patches.offers_ask_first()
    (tmp_path / "session").mkdir()
    (tmp_path / "session/ask_first.py").write_text(source)
    assert driver_patches.offers_ask_first()
