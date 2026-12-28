"""Scrolling to a text of the page: which words ask for it, which element it is, and that nothing is clicked or typed."""

import sys
from collections.abc import Mapping
from pathlib import Path

import pytest

from openskydive_bridge import instant, session
from openskydive_bridge.controls import Control, on_the_page
from openskydive_bridge.gate import keys_to_front, takes_over_input
from openskydive_bridge.instant import Target, plan
from openskydive_bridge.scope import EveryApp, OneApp
from tests.test_press_by_name import FRONT, Shop, said

TREES = {path.stem: path.read_text(encoding="utf-8") for path in (Path(__file__).parent / "fixtures" / "reveal").glob("*.txt")}
CHROME = Target("Google Chrome", window=7, title="Shop", visible_count=1, program="chrome")
PAGE = "Region: 2 document Shop"
FAR, NEAR = "\t4 text Delivery dates, Offscreen: true", "\t4 text Delivery dates"
ACTIONS = {"darwin": "AXScrollToVisible", "win32": "ScrollItem.ScrollIntoView"}
IN_VIEW = "“Delivery dates” is in view."
ASKED = "Asked the browser to scroll to “Delivery dates”. openSkydive did not confirm that it is in view."


@pytest.fixture(params=sorted(ACTIONS))
def system(request, monkeypatch: pytest.MonkeyPatch) -> str:
    on(monkeypatch, request.param)
    return request.param


def on(monkeypatch: pytest.MonkeyPatch, platform: str) -> None:
    monkeypatch.setattr(session, "PLATFORM", platform)
    monkeypatch.setattr(sys, "platform", platform)


def found(tree: str, name: str) -> Control | None:
    return on_the_page(tree, name.casefold(), None, name.casefold())


@pytest.mark.parametrize("words, name", (
    ("scroll to Delivery dates", "delivery dates"), ("Please scroll down to the delivery dates.", "delivery dates"),
    ("scroll back up to “Delivery dates”", "delivery dates"), ('scroll to "Terms and conditions"', "terms and conditions"),
    ("scroll to “Top”", "top"), ("scroll to “Where is my order?”", "where is my order?"), ("scroll to next steps", "next steps"),
    ("scroll to “Chapter 3”", "chapter 3"), ("scroll to chapter 3 overview", "chapter 3 overview"), ("scroll to page layout", "page layout"),
    ("scroll to Q&A", "q&a"), ("scroll to “Terms & Conditions”", "terms & conditions"), ("scroll to version 2.0", "version 2.0"), ("scroll to Next.js", "next.js"),
    ("滚动到“售后点评”", "售后点评"), ("滚动到合并报表", "合并报表"), ("滚动到售后服务", "售后服务"),
    ("滚动到运费说明", "运费说明"), ("请滚动到“运费说明”。", "运费说明"), ("向下滚动到 运费说明", "运费说明"),
    ("滚动到「第二页」", "第二页"), ("滚动到再生能源", "再生能源"), ("滚到上海", "上海"), ("滚动到中国", "中国"), ("滚动到左右为难", "左右为难"),
))
def test_what_is_heard_as_a_text_to_scroll_to(words: str, name: str) -> None:
    intent = instant.match(words)
    assert intent is not None and (intent.action, intent.heard["name"]) == ("reveal", name)


@pytest.mark.parametrize("words", (
    "scroll to Shipping and click it", "scroll to Shipping, then pay", "scroll to Shipping; pay", "scroll to Shipping or Returns",
    "scroll to “Shipping” and click it", "do not scroll to Shipping", "how do I scroll to Shipping", "scroll to Shipping?",
    "scroll to Shipping after login", "scroll to Shipping. Click it", "scroll to Shipping & click Buy", "scroll to Shipping &click Buy", "scroll to Shipping& click Buy",
    "滚动到运费说明后点击", "滚动到运费说明并打开", "滚动到运费说明再打开", "滚动到运费说明并按下", "滚动到运费说明后选择",
    "scroll to page 3", "scroll to the page 3 of 10", "scroll to line 40", "scroll to slide 2", "scroll to chapter 3", "scroll to section 2.1", "scroll to page number 3",
    "scroll to page three", "滚动到第3页", "滚动到运费然后关闭", "滚动到“运费”并点击它", "滚动到运费，点击它", "滚动到运费并点击", "滚动到运费再点一下",
    "scroll to", "scroll to it", "scroll to here", "scroll to the first", "滚动到这里", "滚动到", "scroll to “ ”", "scroll to “”",
    'scroll to "FAQ', "scroll to FAQ”", 'scroll to “FAQ"', "滚动到“FAQ", "scroll to “FAQ” “Pay”",
    "scroll to top", "scroll to the middle", "scroll to the bottom of the list", "scroll to the right", "scroll to the left side", "scroll to 50%", "scroll to halfway down",
    "scroll to the next section", "scroll to the last comment", "scroll to see more", "scroll to find the price", "scroll to read more",
    "滚动到左边", "滚动到最右边", "滚动到中间", "滚动到页面中间", "滚动到最后", "滚动到下一节", "滚动到第二页", "滚动到第三章", "滚动到看见价格", "滚动到能看到价格",
))
def test_a_place_a_purpose_or_a_second_request_is_for_the_model(words: str) -> None:
    assert instant.match(words) is None


@pytest.mark.parametrize("words, action", (
    ("scroll to the top", "scroll_top"), ("scroll to the bottom", "scroll_bottom"), ("scroll all the way to the end", "scroll_bottom"),
    ("滚动到顶部", "scroll_top"), ("滚到底部", "scroll_bottom"), ("滚动到页面顶部", "scroll_top"), ("滚动到开头", "scroll_top"), ("滚动到末尾", "scroll_bottom"),
    ("scroll down", "scroll_down"), ("keep scrolling", "scroll_keep_down"), ("继续滚动", "scroll_keep_down"),
))
def test_the_other_scroll_commands_stay_as_they_are(words: str, action: str) -> None:
    assert instant.match(words).action == action


@pytest.mark.parametrize("name, windows, mac", (
    ("Delivery dates", 149, 26), ("Returns", 155, 31), ("Split heading words", 158, 34), ("Far link", 164, 41), ("Far button", 171, 47),
    ("运费说明", 176, 53), ("Last words", 197, 73), ("Folded words", 183, 59), ("Probe heading", 147, 24),
    ("Closed words", None, None), ("Gone words", None, None), ("Twice here", None, None), ("Email", None, None), ("Delivery", None, None),
    ("Probe", None, None), ("Bookmark this tab", None, None), ("Two", None, None), ("More details", None, None), ("…", None, None),
))
def test_the_one_text_of_a_recorded_page(name: str, windows: int | None, mac: int | None) -> None:
    """The browser's own buttons, the title and the tabs are not on the page. A closed or doubled text has no one place."""
    numbers = {system: text and text.number for system, text in ((system, found(tree, name)) for system, tree in TREES.items())}
    assert numbers == {"windows": windows, "macos": mac}


def window(*rows: str) -> str:
    return Shop(*rows)._answer("read")


@pytest.mark.parametrize("rows, number", (
    ((PAGE, "\t3 heading FAQ", "\t\t4 text FAQ"), 4),
    ((PAGE, "\t3 region FAQ", "\t\t4 container", "\t\t\t5 text FAQ"), 5),
    ((PAGE, "\t3 heading FAQ", "\t\t4 text Intro", "\t\t5 link FAQ"), None),
    ((PAGE, "\t3 heading FAQ", "\t\t4 text FAQ", "\t\t5 link FAQ"), None),
    ((PAGE, "\t3 heading FAQ", "\t4 text FAQ"), None),
    ((PAGE, "\t3 heading FAQ | 4 text FAQ"), None),
    ((PAGE, "\t3 heading (read-only, heading level 2) FAQ, Outline level: 1, Value: 2"), 3),
    ((PAGE, '\t3 heading "FAQ", Outline level: 1'), 3),
    ((PAGE, "\t3 heading (heading level 2) FAQ"), 3),
    ((PAGE, "\t3 heading (heading level 2, collapsed) FAQ"), 3),
    ((PAGE, "\t3 heading FAQ", "\t4 container", "\t\t5 text FAQ"), None),
    ((PAGE, "\t3 region FAQ", "\t\t4 container", "\t\t5 text FAQ"), None),
    ((PAGE, "\t3 container", "\t\t4 text FAQ"), 4),
    ((PAGE, "\t3 link FAQ", "\t4 heading 42 FAQ"), None),
    ((PAGE, "\t3 link FAQ", "\t\t4 text FAQ", "\t5 text See the FAQ below"), None),
    ((PAGE, "\t3 link FAQ", "\t4 text Intro", "5 region The FAQ"), 3),
    ((PAGE, "\t3 heading FAQ", "\t4 text See the FAQ below", "\t5 link Pay"), 3),
    (("1 tab FAQ", PAGE, "\t3 heading FAQ", "\t4 text See the FAQ below"), 3),
    ((PAGE, "\t3 heading FAQ", "\t\t4 text Intro", "\t5 text FAQ [6 text FAQ]"), None),
    ((PAGE, "\t3 heading FAQ", "\t\t4 text FAQ | 5 text Intro"), None),
    ((PAGE, "\t3 button Pay | 4 heading FAQ", "\t\t5 text FAQ"), None),
    ((PAGE, "\t3 heading FAQ", "\t\tDescription: Help", "\t\t4 text FAQ"), 4),
    ((PAGE, "\t3 text The FAQ"), 3),
    ((PAGE, "\t3 text The FAQ", "\t4 text FAQ"), None),
    ((PAGE, "\t3 text field (text-input) FAQ"), None),
    ((PAGE, "\t3 text FAQ", "\t4 list item FAQ"), None),
    ((PAGE, "\t3 button (disabled) FAQ"), None),
    ((PAGE, "\t3 text FAQ [4 container]"), None),
    ((PAGE, "\t3 text FAQ", "\t4 text Intro [5 text FAQ]"), None),
    ((PAGE, "\t3 text FAQ", "\t4 text Intro [5 text Help]"), 3),
    ((PAGE, "\tElements [text FAQ]: 3, 4"), None),
    ((PAGE, "3 text FAQ"), None),
    (("3 text FAQ", PAGE), None),
    ((PAGE, "\t3 text FAQ", "4 region", "\t5 text FAQ"), 3),
    (("2 HTML 内容 Shop", "\t3 text FAQ"), 3),
))
def test_what_makes_a_place_unclear(rows: tuple[str, ...], number: int | None) -> None:
    text = on_the_page(window(*rows), "faq", None, "the faq")
    assert (text and text.number) == number


def test_a_part_of_a_window_does_not_say_that_a_text_is_the_only_one() -> None:
    tree = window(PAGE, "\t3 text FAQ")
    assert found(tree, "FAQ").number == 3
    assert found(tree.replace("Tree: full", "Tree: partial (presentation budget exhausted)"), "FAQ") is None


class Page(Shop):
    """A browser whose page shows the text far down until it is asked to scroll, where ``scrolls``."""

    def __init__(self, *lines: str, then: Mapping[int, tuple[str, ...]] | None = None, scrolls: bool = True) -> None:
        super().__init__(PAGE, *lines, then=then)
        self._scrolls = scrolls

    def _answer(self, code: str) -> str:
        said_ = super()._answer(code)
        if ".element(4).perform_action(" in code and self._scrolls:
            self._lines = tuple(line.replace(", Offscreen: true", "") for line in self._lines)
        if code.endswith(".element(4).read()"):
            return "Element 4:\nTree: full\n" + next(line.strip() for line in self._lines if line.strip().startswith("4 "))
        return said_


@pytest.mark.asyncio
async def test_it_asks_the_element_to_scroll_and_sends_no_click_or_key(system: str) -> None:
    desktop = Page(FAR)
    expected = IN_VIEW if system == "win32" else ASKED
    assert await said("scroll to Delivery dates", desktop, front=lambda: CHROME) == (expected, [], [])
    sent = [code for code in desktop.codes if ".read(" not in code]
    assert len(sent) == 1 and sent[0].startswith(f'computer.app("instance:A:1").element(4).perform_action("{ACTIONS[system]}")\n')
    assert all(".click(" not in code and "press_key" not in code and not takes_over_input(code) and not keys_to_front(code) for code in desktop.codes)


@pytest.mark.asyncio
async def test_a_request_in_chinese_is_answered_in_chinese(monkeypatch: pytest.MonkeyPatch) -> None:
    on(monkeypatch, "win32")
    row = "\t4 text 运费说明, Offscreen: true"
    assert (await said("滚动到运费说明", Page(row), front=lambda: CHROME))[0] == "“运费说明”已在可见区域。"
    hidden = await said("滚动到运费说明", Page(row, scrolls=False), front=lambda: CHROME)
    assert hidden[0] == "已请求浏览器滚动到“运费说明”，但 openSkydive 未能确认它已显示。"


@pytest.mark.asyncio
async def test_a_text_that_stays_out_of_view_is_not_said_to_be_in_view(monkeypatch: pytest.MonkeyPatch) -> None:
    on(monkeypatch, "win32")
    assert (await said("scroll to Delivery dates", Page(FAR, scrolls=False), front=lambda: CHROME))[0] == ASKED


@pytest.mark.asyncio
async def test_a_text_in_view_is_asked_for_too_because_only_its_edge_may_show(monkeypatch: pytest.MonkeyPatch) -> None:
    on(monkeypatch, "win32")
    desktop = Page(NEAR)
    assert (await said("scroll to Delivery dates", desktop, front=lambda: CHROME))[0] == IN_VIEW and desktop.pressed == [4]


@pytest.mark.asyncio
async def test_a_mac_is_not_read_again_for_a_proof_it_cannot_give(monkeypatch: pytest.MonkeyPatch) -> None:
    on(monkeypatch, "darwin")
    desktop = Page(FAR)
    await said("scroll to Delivery dates", desktop, front=lambda: CHROME)
    assert "perform_action" in desktop.codes[-1]


@pytest.mark.asyncio
@pytest.mark.parametrize("rows", ((), (FAR, FAR.replace("4 ", "5 ")), ("\t4 text field (text-input) Delivery dates",)))
async def test_none_or_several_go_to_the_model_once(system: str, rows: tuple[str, ...]) -> None:
    desktop = Page(*rows)
    summary, asked, planned = await said("scroll to Delivery dates", desktop, front=lambda: CHROME)
    assert (summary, asked, desktop.pressed) == ("Planner handled it.", [], []) and len(planned) == 1 and "scroll to Delivery dates" in planned[0]


@pytest.mark.asyncio
async def test_a_browser_that_refuses_the_action_leaves_the_request_to_the_model(system: str) -> None:
    desktop = Page(FAR)
    call = desktop.call

    async def refuses(title: str, code: str) -> Mapping[str, object]:
        if "perform_action" in code:
            return {"content": [{"type": "text", "text": "ComputerUseError: action: unsupported.\nEffect: none"}], "isError": True}
        return await call(title, code)

    desktop.call = refuses
    summary, _, planned = await said("scroll to Delivery dates", desktop, front=lambda: CHROME)
    assert summary == "Planner handled it." and len(planned) == 1


@pytest.mark.asyncio
async def test_an_action_that_may_have_run_is_not_run_again(system: str) -> None:
    desktop = Page(FAR)
    call = desktop.call

    async def loses(title: str, code: str) -> Mapping[str, object]:
        if "perform_action" in code:
            return {"content": [{"type": "text", "text": "ComputerUseError: lost.\nEffect: possible"}], "isError": True}
        return await call(title, code)

    desktop.call = loses
    summary, _, planned = await said("scroll to Delivery dates", desktop, front=lambda: CHROME)
    assert summary == "openSkydive cannot tell whether the browser scrolled to “Delivery dates”. Look at the page before you try again." and not planned


@pytest.mark.asyncio
async def test_a_text_that_changed_before_the_request_is_left_alone(system: str) -> None:
    desktop = Page(FAR, then={2: (PAGE, FAR.replace("dates", "addresses"))})
    summary, _, planned = await said("scroll to Delivery dates", desktop, front=lambda: CHROME)
    assert summary == "Not scrolled: “Delivery dates” changed before the request." and desktop.pressed == [] and planned == []


@pytest.mark.asyncio
@pytest.mark.parametrize("mode, summary", (("dry", "Dry run: Scroll to “Delivery dates” (nothing clicked or pressed)."), ("guide", "Scroll to “Delivery dates”")))
async def test_only_act_mode_scrolls(system: str, mode: str, summary: str) -> None:
    desktop = Page(FAR)
    assert await said("scroll to Delivery dates", desktop, mode=mode, front=lambda: CHROME) == (summary, [], []) and desktop.pressed == []


@pytest.mark.asyncio
async def test_every_scroll_is_asked_about_where_the_person_wants_that(system: str) -> None:
    desktop = Page(FAR)
    summary, asked, _ = await said("scroll to Delivery dates", desktop, front=lambda: CHROME, confirm_all=True, allow=False)
    assert (summary, asked, desktop.pressed) == ("Skipped: Scroll to “Delivery dates”.", ["Scroll to “Delivery dates”?"], [])


@pytest.mark.asyncio
async def test_another_kind_of_app_is_for_the_model_without_a_look(system: str) -> None:
    desktop = Page(FAR)
    _, _, planned = await said("scroll to Delivery dates", desktop, front=lambda: FRONT)
    assert len(planned) == 1 and desktop.codes == []


@pytest.mark.parametrize("scope, platform, starts", ((EveryApp(), "darwin", True), (EveryApp(), "win32", True), (EveryApp(), "linux", False),
                                                     (OneApp("Google Chrome"), "darwin", False)))
def test_where_it_starts(scope: EveryApp | OneApp, platform: str, starts: bool) -> None:
    assert (plan("scroll to Delivery dates", target=CHROME, scope=scope, platform=platform) is not None) is starts
