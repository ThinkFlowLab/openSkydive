"""Several lines are pasted into a terminal only after the person saw all of them and said yes.

A terminal runs what it gets. A driver with patch 0047 (scripts/computer-use-patches) refuses to paste more than one
line into one unless the bridge gives it the exact text the person agreed to. Here: when the bridge says so, and that it
never does otherwise. Nothing here changes what is asked about; the tests of that are in test_terminal_input_asks.py.
"""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from openskydive_bridge import driver_patches
from openskydive_bridge.confirmation import Confirmations
from openskydive_bridge.real_agent import Call
from openskydive_bridge.runs_commands import Apps, names

from .test_always_ask import authorizer_for
from .test_terminal_input_asks import Steps, window

LINES = "cd /tmp\nls"
MIDWAY = "(some programs run each line at once, and that cannot be stopped midway)"
LINUX = Apps(commands=names(["Terminal"]), others=names(["Text Editor"]), front_name="Text Editor")


def paste(text: str, app: str = "Terminal") -> str:
    return f"computer.app({app!r}).paste({text!r})"


async def agreed(code: str, **options) -> tuple[str | None, list[str]]:
    steps = Steps("text area shell", apps=LINUX, **options)
    outcome = await steps.step("Paste", code)
    assert isinstance(outcome, Call), outcome
    return steps.authorize.agreed_paste(code), steps.questions


# ---- the question ----------------------------------------------------------------------------------------------------

async def test_several_lines_are_shown_whole_and_the_question_says_they_may_run_at_once():
    text, questions = await agreed(paste(LINES))
    assert questions == [f'Run in Terminal: "cd /tmp⏎ls" {MIDWAY}?']
    assert text == LINES


async def test_what_the_code_does_with_what_it_read_changes_neither_the_question_nor_the_text():
    text, questions = await agreed(f"{paste(LINES)}\nprint([l for l in computer.app('Terminal').read().text.splitlines() if 'x' in l])")
    assert (text, questions) == (LINES, [f'Run in Terminal: "cd /tmp⏎ls" {MIDWAY}?'])


@pytest.mark.parametrize("text", ["ls", "ls\n"])
async def test_one_line_is_asked_about_as_before(text):
    _, questions = await agreed(paste(text))
    assert questions == [f'Run in Terminal: "{text.replace(chr(10), "⏎")}"?']


# ---- what counts as agreed -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("code", [
    "text = open('notes.txt').read()\ncomputer.app('Terminal').paste(text)",  # the question cannot show it
    f"for _ in range(3):\n    {paste(LINES)}",  # asked about once, pasted three times
    f"{paste(LINES)}\n{paste('rm x' + chr(10) + 'ls')}",  # two pastes in one step
    f"if True:\n    {paste(LINES)}",
    f"[{paste(LINES)} for _ in range(3)]",
    f"assert computer.app('Terminal').read().text, {paste(LINES)}",
    f"try:\n    {paste(LINES)}\nexcept Exception as gone:\n    print(gone)",
    paste("export K=sk-ant-api03-" + "a" * 40 + "\nls"),  # the question hides the key
    paste(LINES, app="Text Editor"),  # no question at all
    paste("ls"),  # needs no word from the bridge
    f"{paste(LINES)}\ncomputer.app('Terminal').press_key('ctrl+shift+v')",  # more, which the question cannot show
])
async def test_text_the_person_was_not_shown_as_it_is_is_not_agreed_to(code):
    steps = Steps("text area shell", apps=LINUX)
    await steps.step("Paste", code)
    assert steps.authorize.agreed_paste(code) is None


async def test_a_paste_kept_from_an_earlier_step_does_not_count():
    steps = Steps("text area shell", apps=LINUX)
    await steps.step("Keep", "p = computer.app('Terminal').paste")
    code = f"{paste(LINES)}\np({LINES!r})"
    await steps.step("Paste", code)
    assert steps.authorize.agreed_paste(code) is None


async def test_an_app_the_question_cannot_name_is_not_agreed_to():
    """An open app that no list has: beside an open terminal it may be that one, under another name."""
    code = paste(LINES, app="Something Else")
    steps = Steps("text area shell", apps=replace(LINUX, open=True))
    steps.authorize.saw(window("Something Else", "instance:0A1B:107"))
    assert isinstance(await steps.step("Paste", code), Call) and len(steps.questions) == 1
    assert steps.authorize.agreed_paste(code) is None


async def test_a_no_agrees_to_nothing(monkeypatch):
    answer = Confirmations.answer
    monkeypatch.setattr(Confirmations, "answer", lambda self, number, allow: answer(self, number, False))
    steps = Steps("text area shell", apps=LINUX)
    outcome = await steps.step("Paste", paste(LINES))
    assert not isinstance(outcome, Call) and steps.questions
    assert steps.authorize.agreed_paste(paste(LINES)) is None


async def test_no_one_is_asked_so_nothing_is_agreed_to():
    authorize, _, questions = authorizer_for(confirm=True)  # an agent that does not look for command apps
    await authorize("Paste", paste(LINES))
    assert authorize.agreed_paste(paste(LINES)) is None and questions == []


async def test_it_is_for_that_code_only_and_ends_with_the_next_step():
    steps = Steps("text area shell", apps=LINUX)
    await steps.step("Paste", paste(LINES))
    assert steps.authorize.agreed_paste(paste(LINES)) == LINES
    assert steps.authorize.agreed_paste(paste("cd /tmp\nrm x")) is None
    await steps.step("Read", "computer.app('Terminal').read()")
    assert steps.authorize.agreed_paste(paste(LINES)) is None


@pytest.mark.parametrize("change", ["pause", "steer"])
async def test_a_pause_or_a_new_instruction_ends_it(change):
    steps = Steps("text area shell", apps=LINUX)
    await steps.step("Paste", paste(LINES))
    if change == "pause":
        steps.authorize._arbiter.epoch += 1  # noqa: SLF001
    else:
        steps.authorize._confirmations.withdraw()  # noqa: SLF001
    assert steps.authorize.agreed_paste(paste(LINES)) is None


# ---- what the driver is given ----------------------------------------------------------------------------------------

KINDS = ["jiuwen", "classic"]


def agent_of(kind, monkeypatch, text, offered=True):
    pytest.importorskip("openjiuwen")
    from .test_call_target_check import Desk, agent_with_rail

    sent = []

    class Recorded(Desk):
        async def dispatch(self, name, inputs):
            sent.append(dict(inputs))
            return SimpleNamespace(success=True, data={"content": "ok"}, error=None)

    monkeypatch.setattr(driver_patches, "offers_agreed_paste", lambda: offered)
    monkeypatch.setattr(driver_patches, "offers_element_baseline", lambda: False)
    agent, _ = agent_with_rail(kind, Recorded(), monkeypatch)

    class Authorize:
        async def __call__(self, title, code, **options):
            return None

        def agreed_paste(self, code):
            return text if code == paste(LINES) else None

    agent._authorize = Authorize()
    return agent, sent


@pytest.mark.parametrize("kind", KINDS)
async def test_the_driver_gets_the_agreed_text_with_that_call_only(kind, monkeypatch):
    agent, sent = agent_of(kind, monkeypatch, LINES)
    await agent._toolkit.call("computer_use", {"title": "Paste", "code": paste(LINES)})
    await agent._toolkit.call("computer_use", {"title": "Paste", "code": "x = 1"})
    assert [call.get("_agreed_paste") for call in sent] == [LINES, None]


@pytest.mark.parametrize("kind", KINDS)
async def test_the_model_cannot_say_it_was_agreed(kind, monkeypatch):
    agent, sent = agent_of(kind, monkeypatch, None)
    await agent._toolkit.call("computer_use", {"title": "Paste", "code": paste(LINES), "_agreed_paste": LINES})
    assert sent == [{"title": "Paste", "code": paste(LINES)}]


@pytest.mark.parametrize("kind", KINDS)
async def test_a_driver_without_the_patch_gets_nothing_new(kind, monkeypatch):
    agent, sent = agent_of(kind, monkeypatch, LINES, offered=False)
    await agent._toolkit.call("computer_use", {"title": "Paste", "code": paste(LINES)})
    assert sent == [{"title": "Paste", "code": paste(LINES)}]


async def test_a_call_of_the_model_s_with_that_argument_is_refused():
    from openskydive_bridge.real_agent import screen

    steps = Steps("text area shell", apps=LINUX)
    outcome = await screen({"title": "Paste", "code": paste(LINES), "_agreed_paste": LINES}, steps.authorize)
    assert not isinstance(outcome, Call) and steps.questions == []


@pytest.mark.driver_patches
@pytest.mark.parametrize("platform, revision, offered", [
    ("linux", None, False), ("linux", 0, False), ("linux", 1, True), ("darwin", 1, False), ("win32", 1, False)])
def test_only_a_linux_driver_with_the_patch_s_file_is_told(tmp_path, monkeypatch, platform, revision, offered):
    (tmp_path / "session").mkdir()
    if revision is not None:
        (tmp_path / "session" / "agreed_paste.py").write_text(f'"""x"""\nREVISION = {revision}\n')
    monkeypatch.setattr(driver_patches, "_find", lambda name: SimpleNamespace(submodule_search_locations=[tmp_path]))
    monkeypatch.setattr(driver_patches.sys, "platform", platform)
    assert driver_patches.offers_agreed_paste() is offered


async def test_a_click_in_an_app_the_question_does_not_name_leaves_the_paste_agreed_to():
    code = f"computer.app('Something Else').element(7).click()\n{paste(LINES)}"
    steps = Steps("button Run", apps=replace(LINUX, open=True))
    steps.authorize.saw(window("Something Else", "instance:0A1B:107"))
    assert isinstance(await steps.step("Paste", code), Call) and len(steps.questions) == 1
    assert steps.authorize.agreed_paste(code) == LINES
