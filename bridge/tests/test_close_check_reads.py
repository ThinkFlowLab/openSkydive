"""What the check for a step that closes a window reads of the computer: nothing for a step that closes none."""

import pytest

from .test_harmless_asks import Run
from .test_one_close_check import BARS, HEAD, NOTES, ONE_WINDOW, in_front, screen  # noqa: F401 - a fixture used by all

PLAIN = {
    "read": NOTES + ".read()",
    "list the apps": "print(computer.list_apps())",
    "click": NOTES + ".element(14).click()",
    "click by name": NOTES + ".element('Back').click()",
    "click at a point": NOTES + ".click(at=(9, 9), window=2)",
    "click in an app by its number": "computer.app(3).element(14).click()",
    "type": NOTES + ".element(14).type_text('hello')",
    "key of an element": NOTES + ".element(14).press_key('ctrl+s')",
    "key of an app": NOTES + ".press_key('Enter')",
    "action": NOTES + ".element(14).perform_action('Invoke')",
    "scroll": NOTES + ".scroll(0, 3)",
}
MAY_CLOSE = {  # which element or action it is stands nowhere in the code
    "element not shown": f"app = {NOTES}\nn = int(input())\napp.element(n).click()",
    "action not shown": f"what = input()\n{NOTES}.element(14).perform_action(what)",
}


class Front:
    """The app in front, by pid, with how often it was read."""

    reads = 0

    def front(self) -> int:
        self.reads += 1
        return 7

    def name(self, app: int) -> str:
        return "Notepad"


async def counted(*, safe: bool) -> tuple[Run, Front, list[str]]:
    run, front, looks = Run(confirm=safe), Front(), []
    run.step.reads_with(screen(ONE_WINDOW, looks))
    run.step._foreground = front  # noqa: SLF001
    await run.list_apps()
    run.step._labels.saw(HEAD + BARS["win32, a browser"])  # noqa: SLF001
    looks.clear()
    front.reads = 0
    return run, front, looks


@pytest.mark.parametrize("safe", [False, True], ids=["Normal", "Safe"])
@pytest.mark.parametrize("step", PLAIN)
async def test_a_step_that_closes_no_window_reads_nothing_for_it(step: str, safe: bool) -> None:
    run, front, looks = await counted(safe=safe)
    assert await run.step("Go on", PLAIN[step]) is None
    assert (front.reads, looks) == (0, [])


@pytest.mark.parametrize("step", MAY_CLOSE)
async def test_a_step_that_only_may_close_a_window_reads_nothing_in_normal_mode(step: str) -> None:
    run, front, looks = await counted(safe=False)
    assert await run.asked(MAY_CLOSE[step]) == 0
    assert (front.reads, looks) == (0, [])


@pytest.mark.parametrize("safe", [False, True], ids=["Normal", "Safe"])
@pytest.mark.parametrize("step", MAY_CLOSE)
async def test_a_question_about_it_names_the_window_in_both_modes(step: str, safe: bool) -> None:
    run, front, looks = await counted(safe=safe)
    assert await run.step("Go on", MAY_CLOSE[step], always_ask=True) is None
    assert len(run.questions) == 1 and "Shopping - Notepad" in run.questions[0]
    assert front.reads == 0 and all("list_windows" in look for look in looks)


@pytest.mark.parametrize("code, reads", [
    (NOTES + ".close_window(2)", 0), ("computer.app(3).close_window(2)", 0), (NOTES + '.press_key("Alt+F4")', 0),
    ('computer.press_key("Alt+F4")', 1), ('computer.app(3).close_window(2)\ncomputer.press_key("Alt+F4")', 1),
    ('computer.press_key("Alt+F4")\ncomputer.press_key("ctrl+w")', 1)])
async def test_the_app_in_front_is_read_once_and_only_for_keys_that_go_there(code: str, reads: int) -> None:
    run, front, _ = await counted(safe=True)
    close = await run.step._window_close(code)  # noqa: SLF001
    assert "notepad" in close.app.casefold() and front.reads == reads
