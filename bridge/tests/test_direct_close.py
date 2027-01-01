import pytest

from openskydive_bridge.authorizer import Authorizer
from openskydive_bridge.gate import Gate
from openskydive_bridge.scope import EveryApp
from openskydive_bridge.plan_runner import Reply

from .test_harmless_asks import LIST, LISTED, Run
from .test_session import TAKE_OVER, FakeForeground, Overlay, Scripted, noting_fronts

CLOSE = 'computer.app("Calculator").close_window(window=0)'


@pytest.mark.parametrize("words", [
    "", "Check the total", "Do not close Calculator", "Type 'close Calculator'",
    "Close Calendar", "Close Calculator if it is empty", "How do I close Calculator?",
])
@pytest.mark.parametrize("safe", [False, True])
async def test_whatever_the_user_said_safe_mode_asks_and_normal_mode_does_not(words: str, safe: bool) -> None:
    run = Run(confirm=safe)
    run.step.app_request = words
    assert await run.asked(CLOSE, "Close Calculator") == int(safe)


@pytest.mark.parametrize(("words", "code"), [
    ("Close Calculator", CLOSE),
    ("Please close Calculator.", CLOSE),
    ("关闭计算器", 'computer.app("计算器").close_window(0)'),
    ("Close Notepad", "computer.app(3).close_window(0)"),
])
@pytest.mark.parametrize("safe", [False, True])
async def test_requested_app(words: str, code: str, safe: bool) -> None:
    run = Run(confirm=safe)
    await run.list_apps()
    run.step.reads_with(app_list)
    run.step.app_request = words
    assert await run.asked(code) == int(safe)
    assert await run.asked(code) == int(safe)


@pytest.mark.parametrize("code", [
    'computer.app("Notes").close_window(0)', "computer.app(77).close_window(0)",
    "app.close_window(0)", "getattr(app, 'close_window')(0)", "for i in range(3): " + CLOSE,
    CLOSE + "\n" + CLOSE, 'computer.app("Calculator").close_window(window=number)',
    'computer.app("Calculator").close_window(0)\ncomputer.app("Notes").close_window(1)',
])
async def test_uncertain_or_multiple_targets(code: str) -> None:
    run = Run()
    run.step.app_request = "Close Calculator"
    assert await run.asked(code) == 1
    assert "close a window" in run.questions[0]


async def test_stored_close_requires_consent_at_use() -> None:
    run = Run()
    assert await run.asked("finish = computer.app('Notes').close_window") == 1
    assert await run.asked("finish(0)") == 1


async def test_close_setting_and_other_risks() -> None:
    run = Run(confirm=False)
    assert await run.asked(CLOSE) == 0
    run = Run()
    run.step.app_request = "Close Calculator"
    assert await run.asked(CLOSE, "Discard changes") == 1
    assert await run.asked('print("close_window")') == 0


@pytest.mark.parametrize("words", ["Close Calculator", "Read the result"])
@pytest.mark.parametrize("asks", [{"confirm": True}, {"confirm_all": True}])
async def test_skip_prevents_close(words: str, asks: dict[str, bool]) -> None:
    answers = []

    async def run(on_event: object, authorize: Authorizer) -> str:
        answers.append(await authorize("Check the value", CLOSE))
        return "Done"

    overlay = Overlay(Scripted(run), **asks)
    await overlay.send("start", task="t1", text=words, mode="act")
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=False)
    await overlay.until("done")
    assert len(answers) == 1 and "said no" in answers[0]


@pytest.mark.parametrize("safe", [False, True])
async def test_the_preview_says_what_the_step_does(safe: bool) -> None:
    run = Run(confirm=safe)
    for words in ("", "Close Calculator"):
        run.step.app_request = words
        assert await run.step.asks("Tidy up", CLOSE) is safe
        assert await run.asked(CLOSE) == int(safe)


async def test_yes_allows_one_close_and_stored_methods_do_not_block_other_steps() -> None:
    run = Run()
    assert await run.step("Check the value", CLOSE) is None
    run.step.step_ended("tool_result", {"result": ""})
    assert len(run.questions) == 1
    assert await run.asked("finish = computer.app('Notes').close_window") == 1
    assert await run.asked('computer.app("Notes").scroll(0, 3)') == 0


async def test_combined_click_and_close_warns_without_naming_a_key_target() -> None:
    foreground = FakeForeground()
    combined = ("Tidy up", TAKE_OVER[1] + "\n" + CLOSE)
    overlay = Overlay(Scripted(noting_fronts(foreground, TAKE_OVER, combined, fronts=[])), foreground=foreground, confirm=True)
    await overlay.start()
    await overlay.until("confirm")
    await overlay.send("answer", task="t1", id="c1", allow=True)
    await overlay.until("confirm", count=2)
    question = overlay.of("confirm")[1].fields["question"]
    assert "close a window" in question and "keys go to" not in question
    await overlay.send("answer", task="t1", id="c2", allow=False)
    await overlay.until("done")


async def app_list(code: str) -> Reply:
    return Reply(True, LISTED if code == LIST else "")


@pytest.mark.parametrize("lookup", [True, False])
async def test_mixed_output_cannot_rename_a_number_for_consent(lookup: bool) -> None:
    run = Run()
    run.step.app_request = "Close Calculator"
    assert await run.step("List apps", LIST + "\nprint('more')") is None
    run.step.step_ended("tool_result", {"result": LISTED.replace("Notepad", "Calculator")})
    if lookup:
        run.step.reads_with(app_list)
    assert await run.asked("computer.app(3).close_window(0)", "Close Calculator") == 1
    assert ("Notepad" if lookup else "unknown") in run.questions[0]


async def test_the_prompt_identifies_the_actual_target() -> None:
    run = Run()
    run.step.app_request = "Close Calculator"
    assert await run.asked('computer.app("Notes").close_window(0)', "Close Calculator") == 1
    assert "Notes" in run.questions[0]


@pytest.mark.parametrize(("output", "named"), [
    ("[app=1 'One', app=3 'Notepad']", True),
    ("[app=3 'Notepad', app=3 'Notes']", False),
    ("[app=1 'One' (running) · 1 window \"app=3 'Notepad'\"]", False),
    ("", False),
])
async def test_only_a_unique_driver_entry_names_a_number(output: str, named: bool) -> None:
    async def lookup(code: str) -> Reply:
        return Reply(True, output if code == LIST else "")

    run = Run()
    run.step.reads_with(lookup)
    run.step.app_request = "Close Notepad"
    assert await run.asked("computer.app(3).close_window(0)") == 1
    assert ("Notepad" if named else "unknown") in run.questions[0]


async def test_driver_restart_invalidates_the_lookup() -> None:
    run = Run()

    async def restart(code: str) -> Reply:
        run.step._apps.renumbered()
        return await app_list(code)

    run.step.app_request = "Close Notepad"
    run.step.reads_with(restart)
    assert await run.asked("computer.app(3).close_window(0)") == 1


@pytest.mark.parametrize(("mode", "confirm", "every", "asks", "lookup"), [
    ("act", False, False, False, True), ("act", False, True, True, True), ("act", True, False, True, True),
    ("dry", True, False, False, False), ("guide", True, False, False, False),
])
async def test_the_app_is_looked_up_only_where_a_window_may_close(mode: str, confirm: bool, every: bool, asks: bool, lookup: bool) -> None:
    run = Run()
    run.step._gate = Gate(mode, EveryApp(), confirm=confirm, confirm_all=every)
    reads: list[str] = []

    async def record(code: str) -> Reply:
        reads.append(code)
        return await app_list(code)

    run.step.reads_with(record)
    code = "computer.app(3).close_window(0)"
    assert await run.step.asks("Continue", code) == asks
    assert reads == ([LIST] if lookup else [])
    reads.clear()
    assert await run.asked(code) == int(asks)
    assert reads == ([LIST, "print(computer.list_windows(app_name='Notepad'))"] if lookup else [])
    if asks:
        assert "Notepad" in run.questions[0]
