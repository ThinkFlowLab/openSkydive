"""The rules of qa/live/instant_browser.py: what counts as a command that worked in a real browser."""

import sys
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "qa" / "live"))
from instant_commands import (  # noqa: E402
    BY_NAME, OTHERS, SIDEWAYS, STEPS, brave_steps, edge_steps, named_steps, other_steps, reveal_steps, steps_for, Seen, Step, Tab, Window, faults, leaves_the_page, loads_again, lost_bookmarks, nothing, scrolling, scrolls, scrolls_a_page, shows, tabs, text, zooms,
)

from openskydive_bridge import commands, weather  # noqa: E402
from openskydive_bridge.commands.aimed import Aimed  # noqa: E402
from openskydive_bridge.instant import match  # noqa: E402

PAGE = Tab("One", width=1000, scroll=500, bottom=4000, loaded=1.0, text="abc", values="5,50", view=600)
START = Window(("a", "b", "c"), PAGE)


def now(**changed) -> Window:
    return replace(START, front=replace(PAGE, **changed))


def seen(window: Window, **changed) -> Seen:
    return Seen(**{"window": window, "ending": "done", "model_calls": 0, "others_changed": False, "said": "Done.", **changed})


@pytest.mark.parametrize("change, window", [
    (nothing, START),
    (nothing, now(width=1003)),
    (shows("Two"), now(name="Two", scroll=0, loaded=2.0)),
    (tabs(+1, "New Tab"), Window(("a", "b", "c", "d"), Tab("New Tab"))),
    (tabs(-1, "Two"), Window(("a", "b"), Tab("Two"))),
    (zooms("in"), now(width=900, scroll=550, bottom=4500)),
    (zooms("out"), now(width=1100)),
    (zooms("out"), now(width=1199)),
    (zooms("in"), now(width=834)),
    (zooms("base"), now(width=997)),
    (scrolls("down"), now(scroll=501)),
    (scrolls("up"), now(scroll=499)),
    (scrolls_a_page("down"), now(scroll=801)),
    (scrolls_a_page("down"), now(scroll=1099)),
    (scrolls_a_page("up"), now(scroll=100)),
    (scrolls("top"), now(scroll=0)),
    (scrolls("bottom"), now(scroll=3997)),
    (loads_again, now(loaded=2.0, scroll=0)),
    (loads_again, now(loaded=2.0, view=598, bottom=4002)),
    (leaves_the_page, now(focused=False)),
    (text("abcabc"), now(text="abcabc")),
])
def test_a_command_that_did_what_it_says_has_no_fault(change, window):
    assert faults(Step("x", change), START, START, seen(window)) == []


@pytest.mark.parametrize("change, window, said", [
    (nothing, now(name="Two"), "the page's name changed"),
    (nothing, now(width=1004), "the page's width changed"),
    (zooms("base"), now(width=996), "the zoom is wrong: 1000 px wide before, 996 now"),
    (scrolls("bottom"), now(scroll=500), "scrolled from 500 to 500"),
    (zooms("in"), now(width=800), "the zoom is wrong: 1000 px wide before, 800 now"),
    (zooms("out"), now(width=1200), "the zoom is wrong: 1000 px wide before, 1200 now"),
    (nothing, now(scroll=501, text=""), "the page's scroll, text changed"),
    (nothing, replace(START, tabs=("a", "b")), "the tabs changed"),
    (shows("Two"), START, "One is showing, not Two"),
    (shows("One"), replace(START, tabs=("a",)), "the number of tabs changed"),
    (tabs(+1, "New Tab"), START, "+0 tabs, not +1"),
    (tabs(-1, "Two"), Window(("a", "b"), PAGE), "One is showing, not Two"),
    (zooms("in"), START, "the zoom is wrong: 1000 px wide before, 1000 now"),
    (zooms("in"), now(width=997), "the zoom is wrong: 1000 px wide before, 997 now"),
    (zooms("out"), now(width=1003), "the zoom is wrong: 1000 px wide before, 1003 now"),
    (zooms("base"), now(width=900), "the zoom is wrong: 1000 px wide before, 900 now"),
    (zooms("in"), now(width=900, name="Two"), "the page's name changed"),
    (scrolls_a_page("down"), now(scroll=1100), "moved 600 of the 600 px that are seen"),
    (scrolls_a_page("down"), now(scroll=800), "moved 300 of the 600 px that are seen"),
    (scrolls_a_page("up"), now(scroll=900), "scrolled from 500 to 900"),
    (scrolls_a_page("down"), now(scroll=900, values="4,50"), "the page's values changed"),
    (scrolls("down"), now(scroll=900, values="5,49"), "the page's values changed"),
    (scrolls("down"), START, "scrolled from 500 to 500"),
    (scrolls("up"), START, "scrolled from 500 to 500"),
    (scrolls("top"), now(scroll=1), "scrolled from 500 to 1"),
    (scrolls("bottom"), now(scroll=3996), "scrolled from 500 to 3996"),
    (scrolls("down"), now(scroll=900, width=900), "the page's width changed"),
    (loads_again, START, "the page was not loaded again"),
    (loads_again, now(loaded=2.0, name="Two"), "the page's name changed"),
    (leaves_the_page, START, "the page still has the keys"),
    (leaves_the_page, now(focused=False, name="Two"), "the page's name changed"),
    (text(""), START, "the field says 'abc', not ''"),
    (text(""), now(text="", scroll=0), "the page's scroll changed"),
])
def test_what_went_wrong_is_named(change, window, said):
    assert faults(Step("x", change), START, START, seen(window)) == [said]


def test_a_reset_goes_back_to_the_zoom_of_the_start():
    assert faults(Step("x", zooms("base")), now(width=1200), START, seen(now(width=1201))) == []


@pytest.mark.parametrize("step, changed, said", [
    (Step("x", nothing), {"ending": "failed: x"}, "it ended with failed: x"),
    (Step("x", nothing), {"others_changed": True}, "another window changed"),
    (Step("x", nothing), {"model_calls": 1}, "the model was asked 1 time(s)"),
    (Step("x", nothing, asks_model=True), {}, "the model was not asked"),
    (Step("x", nothing, says="84."), {"said": "184."}, "it said '184.', not '84.'"),
    (Step("x", nothing, says="12。"), {"said": "12。3。"}, "it said '12。3。', not '12。'"),
    (Step("x", nothing, says="84."), {"said": "85."}, "it said '85.', not '84.'"),
])
def test_how_it_ended_counts_too(step, changed, said):
    assert faults(step, START, START, seen(START, **changed)) == [said]


def test_a_request_for_the_model_may_ask_it():
    for calls in (1, 2):
        assert faults(Step("x", nothing, asks_model=True), START, START, seen(START, model_calls=calls)) == []


@pytest.mark.parametrize("change, before, after, said", (
    (zooms("in"), {"width": 1200}, {"width": 1000}, "the zoom is wrong: 1200 px wide before, 1000 now"),
    (scrolls("top"), {"scroll": 0}, {"scroll": 0}, "scrolled from 0 to 0"),
    (scrolls("bottom"), {"scroll": 4000}, {"scroll": 4000}, "scrolled from 4000 to 4000"),
))
def test_two_steps_of_zoom_or_no_way_to_go_is_a_fault(change, before, after, said):
    assert faults(Step("x", change), START, now(**before), seen(now(**after))) == [said]


@pytest.mark.parametrize("kept, lost", ((0, ["star it"]), (1, []), (2, ["star it"])))
def test_a_bookmark_that_chrome_did_not_keep_is_the_fault_of_its_command(kept, lost):
    assert lost_bookmarks((Step("next tab", nothing), Step("star it", nothing, bookmarks=True)), kept) == lost


def test_the_run_counts_on_one_bookmark():
    assert [step.words for step in STEPS if step.bookmarks] == ["bookmark this page"]


UNTRIED = {"home_page", *(f"tab_{number}" for number in range(4, 9))}  # a window of three tabs, whose home page is the new tab


def test_every_command_that_runs_without_a_model_is_tried_in_the_browser():
    said = [step.words for step in (*STEPS, *SIDEWAYS) if not step.asks_model and step.mode == "act"]
    assert {found.action for words in said if (found := match(words))} == commands.ALL.keys() - UNTRIED
    assert {found[0].action for words in said if (found := commands.question(words.casefold()))} == commands.QUESTIONS.keys()
    assert all(match(step.words) is None for step in STEPS if step.asks_model)


HOLDERS = {"list", "closed list", "number", "slider", "text", "radio"}


def test_every_way_to_scroll_is_tried_with_each_control_in_use():
    for platform in ("darwin", "win32"):
        steps = scrolling(platform)
        tried = {(match(step.words).action, step.keyboard_in) for step in steps if step.keyboard_in}
        assert tried >= {(action, control) for action in ("scroll_down", "scroll_up_little", "scroll_top", "scroll_bottom") for control in HOLDERS}
        assert ("scroll_down", "number at right") in tried
        assert {action for action, _ in tried} == {action for action in commands.ALL if action.startswith("scroll_")}
        assert (steps[0].words, steps[-1].words) == ("tab 2", "tab 1") and "page" in {step.keyboard_in for step in steps}


def test_only_windows_leaves_top_and_bottom_to_the_model_and_only_where_a_control_takes_the_keys():
    left = {(step.words, step.keyboard_in) for step in scrolling("win32") if step.asks_model}
    assert left == {(words, control) for words in ("scroll to the top", "滚动到底部") for control in HOLDERS - {"radio"}} | {("scroll to the top", "a page to write in")}
    assert not any(step.asks_model for step in scrolling("darwin"))


def test_an_answer_with_the_right_words_in_it_has_no_fault():
    assert faults(Step("x", nothing, says="It is "), START, START, seen(START, said="It is 16:04.")) == []


def test_the_steps_come_in_a_row_and_in_both_languages():
    assert [step.words for step in STEPS[:2]] == ["next tab", "next tab"]
    assert any(ord(letter) > 0x3000 for step in STEPS for letter in step.words)


def test_scrolling_after_a_bookmark_can_return_focus_to_the_page() -> None:
    step = next(after for before, after in zip(STEPS, STEPS[1:]) if before.bookmarks)
    before = now(focused=False)
    assert not step.change(START, before, now(scroll=900))
    assert step.change(START, before, now(scroll=900, values="4,50"))
    assert step.change(START, START, now(scroll=900, focused=False))
    assert step.change(START, before, START)
    assert scrolls("down")(START, before, now(scroll=900))

@pytest.mark.parametrize("platform", ("darwin", "win32", "linux"))
def test_the_linux_run_checks_the_model_fallback_and_a_single_window(platform: str) -> None:
    steps = steps_for(platform)
    if platform != "linux":
        assert [s.words for s in steps] == [s.words for s in (*scrolling(platform), *STEPS)]
        return
    assert [step.words for step in steps if step.alone] == ["tab one", "tab 2", "find on this page"]
    assert [step.words for step in steps if not step.alone] == [step.words for step in (*STEPS[:-1], *SIDEWAYS)]
    for step in steps:
        intent = match(step.words)
        local_question = commands.question(step.words.casefold()) is not None or weather.asked(step.words) is not None
        assert step.asks_model == (not local_question if intent is None else intent.action.startswith("scroll_"))
        if intent and step.asks_model:
            assert not faults(step, START, START, seen(START, model_calls=1))
            assert faults(step, START, START, seen(now(scroll=120), model_calls=1))


@pytest.mark.parametrize("words,pane,other", [
    ("show the downloads page", "Downloads", "History"),
    ("open the history", "History", "Downloads"),
])
def test_edge_opens_the_requested_panel_and_keeps_the_page(words: str, pane: str, other: str) -> None:
    panels = {other}
    step = next(s for s in edge_steps(steps_for("win32"), lambda name, title: title == PAGE.name and name in panels) if s.words == words)
    unfocused = now(focused=False)
    assert faults(step, START, START, seen(unfocused))
    panels.clear()
    assert faults(step, START, START, seen(unfocused))
    panels.add(pane)
    assert not faults(step, START, START, seen(unfocused))
    assert faults(step, START, START, seen(now(text="edited", focused=False)))
    assert faults(step, START, START, seen(replace(unfocused, tabs=("a", "c"))))
    assert faults(step, START, START, seen(unfocused, model_calls=1))
    chrome = next(s for s in steps_for("win32") if s.words == words)
    assert faults(chrome, START, START, seen(unfocused))


def test_edge_uses_the_same_checks_for_the_other_commands() -> None:
    chrome = steps_for("win32")
    edge = edge_steps(chrome, lambda name, title: False)
    assert [step.words for step in chrome] == [step.words for step in edge]
    assert [step.words for step, original in zip(edge, chrome) if step != original] == [
        "show the downloads page", "open the history",
    ]


@pytest.mark.parametrize("platform", ["linux", "win32", "darwin"])
@pytest.mark.parametrize("words,reply", [
    ("what time is it in Tokyo?", "Tokyo, 2026-07-01 01:30."), ("伦敦现在几点", "伦敦，2026-06-30 17:30。"),
    ("how many days until 24 December?", "177 days until 2026-12-24."), ("到12月24日还有几天", "距离 2026-12-24 还有 177 天。"),
])
def test_calendar_answers_are_checked_without_model_calls(platform: str, words: str, reply: str) -> None:
    observed = (datetime(2026, 6, 30, 16, 30, tzinfo=timezone.utc),)
    step = next(s for s in steps_for(platform) if s.words == words)
    assert not step.asks_model
    assert faults(step, START, START, seen(START, moments=observed, model_calls=1, said=reply))
    assert not faults(step, START, START, seen(START, moments=observed, said=reply))
    for wrong in ("", step.says + "oops", reply.replace("2026", "2027"), reply.replace("2026", "2025")):
        assert faults(step, START, START, seen(START, moments=observed, said=wrong))


@pytest.mark.parametrize("day,reply", [
    (23, "1 day until 2026-12-24."), (24, "0 days until 2026-12-24."), (25, "364 days until 2027-12-24."),
])
def test_calendar_trial_counts_the_next_december(day: int, reply: str) -> None:
    step = next(s for s in STEPS if s.words == "how many days until 24 December?")
    now = seen(START, moments=(datetime(2026, 12, day),), said=reply)
    assert not faults(step, START, START, now)
    assert faults(step, START, START, replace(now, said="1 day until 2028-12-24."))


@pytest.mark.parametrize("platform", ["linux", "win32", "darwin"])
@pytest.mark.parametrize("words,reply", [
    ("weather in London", "Preview a weather request for London from MET Norway."),
    ("伦敦天气如何", "预览：向挪威气象局查询伦敦的天气。"),
])
def test_weather_trial_previews_the_city_without_a_model(platform: str, words: str, reply: str) -> None:
    step = next(s for s in steps_for(platform) if s.words == words)
    assert step.mode == "dry"
    assert not faults(step, START, START, seen(START, said=reply))
    assert faults(step, START, START, seen(START, said=reply, model_calls=1))
    assert faults(step, START, START, seen(START, said=reply + "oops"))
    assert faults(step, START, START, seen(now(scroll=120), said=reply))


def test_brave_opens_a_downloads_tab_and_keeps_all_other_checks() -> None:
    chrome = steps_for("linux")
    brave = brave_steps(chrome)
    download = next(step for step in brave if step.words == "show the downloads page")
    opened = replace(now(name="Downloads"), tabs=(*START.tabs, "d"))
    assert not faults(download, START, START, seen(opened))
    assert faults(download, START, START, seen(now(name="Downloads")))
    assert faults(download, START, START, seen(opened, model_calls=1))
    other = replace(opened, front=replace(PAGE, name="Download history"))
    assert faults(download, START, START, seen(other))
    original = next(step for step in chrome if step.words == download.words)
    assert not faults(original, START, START, seen(other))
    assert faults(original, START, START, seen(opened))
    assert [s for s in brave if s != download] == [s for s in chrome if s != original]


@pytest.mark.parametrize("platform", ("darwin", "win32"))
@pytest.mark.parametrize("browser", tuple(OTHERS))
def test_another_browser_leaves_to_the_model_what_the_bridge_leaves_to_it(browser: str, platform: str) -> None:
    chrome, other = steps_for(platform), other_steps(steps_for(platform), browser, platform)
    assert [step.words for step in other] == [step.words for step in chrome]
    for step, original in zip(other, chrome, strict=True):
        intent = match(step.words)
        if intent is None or original.asks_model or isinstance(intent.command, Aimed):
            assert step == original
        elif step.contains != "unconfirmed":
            assert step.asks_model == (intent.command.way(browser, platform) is None), step.words
            assert not (step.asks_model and (step.opens_a_bubble or step.bookmarks)), step.words
    new_tab = next(step for step in other if step.words == "open a new tab")
    assert not faults(new_tab, START, START, seen(Window(("a", "b", "c", "d"), Tab(OTHERS[browser].new_tab))))
    assert faults(new_tab, START, START, seen(Window(("a", "b", "c", "d"), Tab("Elsewhere"))))


@pytest.mark.parametrize("platform", ("darwin", "win32"))
def test_firefox_does_not_move_beside_a_strip_and_the_bar_says_so(platform: str) -> None:
    beside = [step for step in other_steps(steps_for(platform), "firefox", platform) if step.keyboard_in == "the page beside a strip"]
    assert beside and not any(faults(step, START, START, seen(START, said="Scroll sent. Movement unconfirmed.")) for step in beside)
    assert all(faults(step, START, START, seen(START, said="Scrolled down.")) for step in beside)


def test_a_search_bar_may_take_some_of_the_page() -> None:
    assert not faults(Step("x", leaves_the_page), START, START, seen(now(focused=False, view=570, bottom=4030)))


def named_case(words: str) -> Step:
    return next(step for step in BY_NAME if step.words == words and step.mode == "act")


@pytest.mark.parametrize("changes", [
    {}, {"pressed": ("Twin",)}, {"pressed": ("Count up", "Count up")},
    {"pressed": ("Count up",), "scroll": 600}, {"pressed": ("Count up",), "ticked": ("Rush order",)},
])
def test_named_press_requires_exactly_one_click(changes: dict[str, object]) -> None:
    step = named_case("click count up")
    assert faults(step, START, START, seen(now(**changes)))
    assert not faults(step, START, START, seen(now(pressed=("Count up",))))


def test_tick_requires_one_toggle_and_an_accurate_summary() -> None:
    step = named_case("tick rush order")
    before = now(ticked=("Gift wrap",))
    expected = now(pressed=("Rush order",), ticked=("Rush order", "Gift wrap"))
    assert not faults(step, START, before, seen(expected, said="Rush order is ticked."))
    assert faults(step, START, before, seen(expected, said="Could not confirm."))
    for after in (before, now(ticked=("Rush order",)), replace(expected, tabs=("a", "b")),
                  now(pressed=("Rush order",)*3, ticked=("Rush order", "Gift wrap"))):
        assert faults(step, START, before, seen(after, said="Rush order is ticked."))


@pytest.mark.parametrize("words", ["click twin", "click locked", "click secret code", "click home", "tick count up"])
def test_fallback_keeps_the_page_unchanged(words: str) -> None:
    step = named_case(words)
    assert not faults(step, START, START, seen(START, model_calls=1))
    assert faults(step, START, START, seen(START))
    assert faults(step, START, START, seen(now(pressed=("Twin",)), model_calls=1))


@pytest.mark.parametrize("platform, flags", [("linux", ("--force-renderer-accessibility",)), ("win32", ()), ("darwin", ())])
def test_accessible_named_checks_require_direct_clicks(platform, flags):
    assert named_steps(platform, flags)[:len(BY_NAME)] == BY_NAME


@pytest.mark.parametrize("platform", ["linux", "win32", "darwin"])
def test_a_far_text_must_come_into_view_and_nothing_else_may_change(platform: str) -> None:
    english, chinese, _, folded, *_ = reveal_steps(platform)
    told = "“Delivery dates” is in view." if platform == "win32" else "openSkydive did not confirm that it is in view."
    shown = now(scroll=3400, texts=("Delivery dates",))
    assert not faults(english, START, START, seen(shown, said=told))
    assert faults(english, START, START, seen(shown, said="Done.")) and faults(english, START, START, seen(shown, said=told, model_calls=1))
    for wrong in (now(scroll=3400), now(texts=("Delivery dates",)), now(scroll=3400, texts=("运费说明",)), now(scroll=3400, texts=("Delivery dates",), focused=False),
                  now(scroll=3400, texts=("Delivery dates",), active="INPUT"), now(scroll=3400, texts=("Delivery dates",), ticked=("Gift wrap",)),
                  now(scroll=3400, texts=("Delivery dates",), pressed=("Twin",))):
        assert faults(english, START, START, seen(wrong, said=told))
    assert faults(chinese, START, START, seen(shown, said="“运费说明”已在可见区域。"))
    assert not faults(folded, START, START, seen(now(scroll=2800), said="It did not confirm it."))


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_a_text_that_is_there_twice_or_a_second_request_asks_the_model(platform: str) -> None:
    for step in named_steps(platform, ())[-2:]:
        assert not faults(step, START, START, seen(START, model_calls=1)) and faults(step, START, START, seen(START))
        assert faults(step, START, START, seen(now(scroll=3400), model_calls=1))


def test_linux_leaves_a_text_to_the_model() -> None:
    steps = named_steps("linux", ("--force-renderer-accessibility",))[len(BY_NAME):]
    assert [step.words for step in steps] == [step.words for step in reveal_steps("linux")] and all(step.asks_model and step.change is nothing for step in steps)


def test_linux_without_an_accessibility_tree_must_leave_every_control_alone():
    first, *steps = named_steps("linux", ("--no-sandbox",))
    assert first == BY_NAME[0]
    for step, original in zip(steps, (*BY_NAME[1:], *reveal_steps("linux")), strict=True):
        assert (step.words, step.mode, step.asks) == (original.words, original.mode, False)
        assert not faults(step, START, START, seen(START, model_calls=1))
        assert faults(step, START, START, seen(START))
        assert faults(step, START, START, seen(now(pressed=("Count up",)), model_calls=1))


@pytest.mark.parametrize("words,before,after,report", [
    ("勾选 Gift wrap", ("Rush order",), ("Rush order", "Gift wrap"), "“Gift wrap”已勾选。"),
    ("取消勾选“Gift wrap”", ("Rush order", "Gift wrap"), ("Rush order",), "“Gift wrap”已取消勾选。"),
])
def test_chinese_requests_must_change_the_box_once(words, before, after, report):
    step = named_case(words)
    old = now(ticked=before)
    changed = now(ticked=after, pressed=("Gift wrap",))
    assert faults(step, START, old, seen(old, said=report))
    assert not faults(step, START, old, seen(changed, said=report))
    assert faults(step, START, old, seen(changed, model_calls=1, said=report))


def test_changed_checkbox_cannot_report_that_it_was_already_checked() -> None:
    step = named_case("勾选 Gift wrap")
    old = now(ticked=("Rush order",))
    changed = now(ticked=("Rush order", "Gift wrap"), pressed=("Gift wrap",))
    assert faults(step, START, old, seen(changed, said="“Gift wrap”本来就已勾选，没有按下任何东西。"))


@pytest.mark.parametrize("words,title", [("go to the three tab", "Three"), ("切换到 Two 标签页", "Two")])
def test_named_switch_keeps_the_same_tabs(words: str, title: str) -> None:
    step = named_case(words)
    switched = now(name=title)
    assert not faults(step, START, START, seen(switched))
    assert faults(step, START, START, seen(replace(switched, tabs=("a", "b", "replacement"))))


@pytest.mark.parametrize("words,start,end,took,accepted", [
    ("keep scrolling", 0, 4096, 24.53, False),
    ("继续向下滚动", 1500, 4082, 15.38, False),
    ("继续向上滚动", 4096, 3945, 0.66, False),
    ("继续向下滚动", 1500, 2700, 32.07, True),
    ("keep scrolling up", 3000, 1800, 30, True),
    ("keep scrolling up", 3000, 1800, 29.99, False),
    ("keep scrolling", 0, 599, 30, False),
    ("keep scrolling", 0, 600, 30, True),
    ("keep scrolling", 2000, 1000, 30, False),
    ("继续向上滚动", 2200, 3000, 30, False),
    ("keep scrolling up", 500, 0, 2, True),
    ("scroll to the top", 3000, 1800, 30, False),
])
def test_keep_scrolling_reaches_the_edge_or_runs_to_the_limit(words: str, start: int, end: int, took: float, accepted: bool) -> None:
    step = next(s for s in steps_for("darwin") if s.words == words)
    result = seen(now(bottom=4495, scroll=end), seconds=took)
    problems = faults(step, START, now(bottom=4495, scroll=start), result)
    assert (not problems) == accepted
    assert faults(step, START, now(bottom=4495, scroll=start), replace(result, model_calls=1))
    assert faults(step, START, now(bottom=4495, scroll=start), replace(result, window=now(bottom=4495, scroll=end, values="changed")))


@pytest.mark.parametrize("view,accepted", [(0, False), (1, True)])
def test_time_limit_requires_a_measured_viewport(view: int, accepted: bool) -> None:
    step = next(s for s in steps_for("darwin") if s.words == "keep scrolling")
    result = seen(now(view=view, scroll=1800), seconds=31)
    problems = faults(step, START, now(view=view, scroll=0), result)
    assert (not problems) == accepted


@pytest.mark.parametrize("words, delta", [("scroll left", -80), ("向左滚动", -1), ("scroll right", 80), ("向右滚动", 1)])
def test_horizontal_scroll_checks_direction_and_controls(words: str, delta: int) -> None:
    step = next(s for s in scrolling("darwin") if s.words == words)
    start = now(side=200)
    assert not faults(step, START, start, seen(now(side=200 + delta)))
    for bad in (start, now(side=200 - delta), now(side=200 + delta, values="changed"), now(side=200 + delta, scroll=0)):
        assert faults(step, START, start, seen(bad))
    assert next(s for s in steps_for("linux") if s.words == words).asks_model
