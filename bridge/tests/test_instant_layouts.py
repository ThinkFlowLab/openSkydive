from pathlib import Path
from unittest.mock import Mock, call

import pytest

from tests import live_path  # noqa: F401
import instant_layouts
from instant_commands import Tab, Window
from instant_layouts import HISTORY_AND_TABS, run


def test_history_and_numbered_tabs_require_a_change_in_the_expected_order() -> None:
    assert [step.words for step in HISTORY_AND_TABS] == ["go back", "前进", "tab 3", "tab 1"]
    tabs = ("One", "Two", "Three")
    first = before = Window(tabs, Tab("One"))
    for step, title in zip(HISTORY_AND_TABS, ("Before", "One", "Three", "One"), strict=True):
        after = Window(tabs, Tab(title))
        assert not step.asks_model
        assert not step.change(first, before, after)
        assert step.change(first, before, before)
        assert step.change(first, after, after)
        before = after


@pytest.mark.parametrize("system,actions,runner", [
    ("darwin", "", "github-hosted"), ("darwin", "true", "self-hosted"), ("linux", "true", "github-hosted")
])
def test_layout_probe_requires_a_hosted_runner(monkeypatch, tmp_path, system, actions, runner) -> None:
    monkeypatch.setattr(instant_layouts.sys, "platform", system)
    monkeypatch.setenv("GITHUB_ACTIONS", actions)
    monkeypatch.setenv("RUNNER_ENVIRONMENT", runner)
    with pytest.raises(SystemExit, match="hosted Mac"):
        run(tmp_path, tmp_path / "select-layout")


@pytest.mark.parametrize("switched,failed", [(True, False), (False, False), (False, True)])
def test_layout_probe_restores_the_original_even_if_chrome_switches_layout(monkeypatch, tmp_path: Path, capsys, switched: bool, failed: bool) -> None:
    monkeypatch.setattr(instant_layouts.sys, "platform", "darwin")
    monkeypatch.setattr(instant_layouts.os, "environ", {"GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "github-hosted"})
    app = Mock(env={})
    row = {"words": "go back", "keyboard_in": "", "mode": "act", "seconds": 0.1, "faults": [], "said": "Done"}
    app.say.side_effect = [row] * 20 + [{**row, "faults": ["wrong tab"] if failed else []}]
    session = Mock(return_value=app)
    monkeypatch.setattr(instant_layouts, "Session", session)
    for name in ("ScriptedModel", "Browser", "Bridge"):
        monkeypatch.setattr(instant_layouts, name, Mock(return_value=app))
    sources = ["com.apple.keylayout." + name for name in ("German", "French", "Spanish", "Spanish-ISO", "Italian")]
    active = ["US"] if switched else [source for source in sources for _ in HISTORY_AND_TABS]
    commands = Mock()
    commands.check_output.side_effect = ["US", *active]
    monkeypatch.setattr(instant_layouts, "subprocess", commands)
    selector = tmp_path / "select-layout"
    if switched:
        with pytest.raises(RuntimeError, match="Expected com.apple.keylayout.German"):
            run(tmp_path, selector)
        sources = sources[:1]
    else:
        out = tmp_path if failed else tmp_path / "new" / "session"
        assert run(out, selector) == int(failed)
        assert app.say.call_count == 21
        assert capsys.readouterr().out.splitlines()[1].startswith("German PASS  1")
    assert session.call_args.kwargs["closes_small_windows"]
    assert commands.check_output.call_args_list == [call([selector], text=True, timeout=10)] * (1 + len(active))
    assert commands.run.call_args_list == [call([selector, source], check=True, timeout=10) for source in [*sources, "US"]]


@pytest.mark.parametrize("observed", [("abc3", 4, 4), ("abc", 1, 1), ("abc", 0, 3)])
def test_a_successful_tab_switch_cannot_edit_the_field_or_selection(observed: tuple[str, int, int]) -> None:
    app = Mock()
    app.editor_selection.side_effect = [("abc", 0, 0), observed]
    app.say.return_value = {"faults": []}
    assert instant_layouts.checked_step(app, app, HISTORY_AND_TABS[2])["faults"]


def test_the_layout_check_reads_the_editor_even_in_a_background_tab() -> None:
    browser = Mock()
    browser._url.return_value = "http://localhost/Three"
    dev = browser._devtools
    target = {"url": "http://localhost/Three"}
    dev.targets.return_value = [{"url": "http://localhost/Two"}, target]
    dev.ask.return_value = {"result": {"value": ["abc", 1, 2]}}
    assert instant_layouts.Browser.editor_selection(browser) == ("abc", 1, 2)
    assert dev.ask.call_args.args[0] == target
    assert dev.ask.call_args.args[1] == "Runtime.evaluate"
    assert dev.ask.call_args.args[2]["returnByValue"] is True
