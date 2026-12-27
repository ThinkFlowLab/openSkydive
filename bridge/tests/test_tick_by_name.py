"""Ticking a box and going to a browser tab by name: only when it is not so already, and called done only once the app shows it."""

import sys

import pytest
from tests.test_press_by_name import TREES, Shop, _on_a_mac, said, tree  # noqa: F401 - the fixture runs for each test here

import openskydive_bridge.session as session_mod
from openskydive_bridge.controls import checkbox, titled
from openskydive_bridge.instant import Target, match
from openskydive_bridge.run_log import RunLog


@pytest.fixture(params=sorted(TREES))
def recorded(request) -> str:
    return TREES[request.param]


@pytest.mark.parametrize("words, action, name", (
    ("tick rush order", "tick", "rush order"), ("check the rush order box", "tick", "rush order"), ("tick the gift wrap checkbox", "tick", "gift wrap"),
    ("勾选“加急”", "tick", "“加急”"), ("勾上加急复选框", "tick", "加急"),
    ("untick rush order", "untick", "rush order"), ("uncheck the rush order checkbox", "untick", "rush order"), ("取消勾选加急", "untick", "加急"),
    ("go to the inbox tab", "tab_by_title", "inbox"), ("switch back to the pull requests tab", "tab_by_title", "pull requests"),
    ("切换到收件箱标签页", "tab_by_title", "收件箱"), ("回到新闻的标签页", "tab_by_title", "新闻"),
))
def test_what_is_heard_as_a_box_or_a_tab(words, action, name):
    intent = match(words)
    assert intent is not None and (intent.action, intent.heard["name"]) == (action, name)


@pytest.mark.parametrize("words, action", (
    ("go to the next tab", "next_tab"), ("switch to the last tab", "last_tab"), ("go to tab 3", "tab_3"), ("切换到下一个标签页", "next_tab"),
    ("go to the other tab", None), ("go to the current tab", None), ("go to the right tab", None), ("go to the 12 tab", None),
    ("tick it", None), ("check", None), ("don't tick rush order", None), ("go to the inbox", None), ("is rush order ticked", None),
))
def test_what_is_no_name_of_a_box_or_a_tab(words, action):
    found = match(words)
    assert (found and found.action) == action


@pytest.mark.parametrize("words, number, boxes, summary, pressed", (
    ("tick rush", 4, ("[ ]", "[x]"), "“Rush” is ticked.", [4]),
    ("untick rush", 4, ("[x]", "[ ]"), "“Rush” is not ticked any more.", [4]),
    ("tick rush", 4, ("[x]", "[x]"), "“Rush” is already ticked. Nothing was pressed.", []),
    ("untick rush", 4, ("[ ]", "[ ]"), "“Rush” is not ticked. Nothing was pressed.", []),
    ("tick rush", 4, ("[ ]", "[ ]"), "Pressed “Rush”. openSkydive could not see a change.", [4]),
))
@pytest.mark.asyncio
async def test_a_box_is_pressed_only_when_it_is_in_the_other_state(words, number, boxes, summary, pressed):
    before, after = (f"{number} {box} checkbox Rush" for box in boxes)
    desktop = Shop(before, then={4: (after,)})  # a look, a second one just before the click, the click, a look
    assert (await said(words, desktop)) == (summary, [], [])
    assert desktop.pressed == pressed


@pytest.mark.asyncio
@pytest.mark.parametrize("lines", (("4 [-] checkbox Rush",), ("4 button Rush",), ("4 checkbox Rush",), ("4 [ ] checkbox Rush", "5 [ ] checkbox Rush")))
async def test_a_box_that_is_not_sure_is_for_the_agent(lines):
    desktop = Shop(*lines)
    assert (await said("tick rush", desktop))[0] == "Planner handled it." and desktop.pressed == []


@pytest.mark.asyncio
async def test_a_box_whose_state_changed_while_the_question_was_open_is_not_pressed():
    desktop = Shop("4 [ ] checkbox Delete all", then={2: ("4 [x] checkbox Delete all",)})
    assert (await said("tick delete all", desktop, allow=True))[0].startswith("Not run: “Delete all” changed") and desktop.pressed == []


CHROME_FRONT = Target("Google Chrome", 7, "Mail", visible_count=1)


TABS = ("4 (*) tab (selected) Inbox (3) - Mail", "5 ( ) tab Pull requests - Memory usage - 23.6 MB", "6 ( ) tab News - Memory usage - 1.6 GB", "7 ( ) tab News of today")


@pytest.mark.asyncio
@pytest.mark.parametrize("words, summary, pressed", (
    ("go to the pull requests tab", "Switched to the tab “Pull requests”.", [5]),
    ("go to the today tab", "Switched to the tab “News of today”.", [7]),
    ("go to the mail tab", "The tab “Inbox (3) - Mail” is already showing.", []),
    ("go to the news tab", "Planner handled it.", []), ("go to the pull tab", "Switched to the tab “Pull requests”.", [5]),
    ("go to the pul tab", "Planner handled it.", []), ("go to the memory tab", "Planner handled it.", []),
))
async def test_a_browser_tab_is_found_by_words_of_its_title(words, summary, pressed):
    after = tuple(line.replace("( ) tab", "(*) tab (selected)") for line in TABS)
    desktop = Shop("Region: 3 tab group", *("\t" + line for line in TABS), then={4: after})
    assert (await said(words, desktop, front=lambda: CHROME_FRONT))[0] == summary and desktop.pressed == pressed


@pytest.mark.asyncio
async def test_a_tab_by_its_title_is_only_for_browsers():
    desktop = Shop("4 ( ) tab General")
    assert (await said("go to the general tab", desktop))[0] == "Planner handled it." and desktop.codes == []


@pytest.mark.parametrize("name, found", (("two", "Two"), ("three", "Three"), ("thre", None), ("one", "One")))
def test_the_tabs_of_a_real_window(recorded, name, found):
    tab = titled(recorded, name, None)
    assert (tab and tab.name) == (None if recorded == TREES["linux"] else found)


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ("勾选“Rush order”", "tick rush order", "tick the rush order checkbox"))
async def test_the_check_of_what_a_model_did_is_not_for_a_box_that_was_ticked_already(words, monkeypatch):
    monkeypatch.setattr(session_mod.sys, "platform", "darwin")
    assert "already ticked" in (await said(words, Shop("4 [x] checkbox Rush order")))[0].replace("本来就已勾选", "already ticked")


@pytest.mark.asyncio
async def test_a_box_that_shows_its_new_state_a_little_later_is_ticked():
    desktop = Shop("4 check box (off) Rush", then={6: ("4 check box (on) Rush",)})  # the third look after the click
    assert (await said("tick rush", desktop))[0] == "“Rush” is ticked." and len(desktop.codes) == 6


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["Dropbox", "Inbox", "Adoption"])
async def test_box_names_end_in_whole_words(name: str) -> None:
    desktop = Shop(f"4 [ ] checkbox {name}", f"5 [ ] checkbox {name[:-3]}", then={4: (f"4 [x] checkbox {name}",)})
    assert (await said(f"tick {name}", desktop))[0] == f"“{name}” is ticked."
    assert desktop.pressed == [4]


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", ["4 [x] checkbox Other", "4 [x] switch Rush", "4 (*) tab (selected) Rush"])
async def test_a_reused_element_number_does_not_confirm_a_tick(changed: str) -> None:
    desktop = Shop("4 [ ] checkbox Rush", then={4: (changed,)})
    assert "could not see" in (await said("tick rush", desktop))[0]
    assert desktop.pressed == [4]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ("guide", "dry"))
async def test_local_box_preview(mode: str) -> None:
    desktop = Shop("4 [ ] checkbox Rush")
    summary, asked, model = await said("tick rush", desktop, mode=mode)
    assert "Tick “Rush”" in summary and not asked and not model and not desktop.pressed


@pytest.mark.asyncio
async def test_denied_box_never_receives_input() -> None:
    desktop = Shop("4 [ ] checkbox Delete draft")
    summary, asked, model = await said("check Delete draft", desktop, allow=False)
    assert asked and not model and not desktop.pressed and "is ticked" not in summary


@pytest.mark.asyncio
@pytest.mark.parametrize("description", ("Inbox", "Dropbox", "Adoption"))
async def test_missing_full_name_does_not_select_a_shorter_label(description: str) -> None:
    desktop = Shop("4 [ ] checkbox In", "5 [ ] checkbox Drop", "6 [ ] checkbox Ad")
    assert (await said(f"check {description}", desktop))[2] and not desktop.pressed


@pytest.mark.parametrize("name,found", (("账单", "今日账单"), ("账户", None), ("!...", None)))
def test_chinese_tab_substrings(name: str, found: str | None) -> None:
    result = titled("Tree: full\nRegion: 3 tab group\n\t4 ( ) tab 今日账单\n\t5 ( ) tab 明细", name, None)
    assert (result and result.name) == found


@pytest.mark.asyncio
@pytest.mark.parametrize("request_text,line,after,outcome", [
    ("click Save", "4 button Save", "4 button Save", "sent"),
    ("tick Rush", "4 [ ] checkbox Rush", "4 [x] checkbox (mixed) Rush", "sent"),
    ("tick Rush", "4 [ ] checkbox Rush", "4 [x] checkbox Rush\n4 [ ] checkbox Rush", "sent"),
    ("untick Rush", "4 [x] checkbox Rush", "4 checkbox (mixed, off) Rush", "sent"),
    ("tick Rush", "4 [ ] checkbox Rush", "4 [x] checkbox Rush", "verified"),
    ("tick Rush", "4 [ ] checkbox Rush", "4 [ ] checkbox Changed", "sent"),
])
async def test_only_a_confirmed_change_is_logged_as_verified(monkeypatch, request_text: str, line: str, after: str, outcome: str) -> None:
    outcomes = []

    def record(self, event: str, **fields: object) -> None:
        if event == "instant_finished":
            outcomes.append(fields["outcome"])

    monkeypatch.setattr(RunLog, "mark", record)
    await said(request_text, Shop(line, then={4: (after,)}))
    assert outcomes == [outcome]


@pytest.mark.asyncio
@pytest.mark.parametrize("suffix", ["box", "checkbox", "check box", "option", "复选框", "选项"])
async def test_literal_suffix_is_a_competing_checkbox_name(suffix: str) -> None:
    words = "tick gift " + suffix if suffix.isascii() else "勾选gift" + suffix
    box = f"5 [ ] checkbox Gift {suffix}"
    both = Shop("4 [ ] checkbox Gift", box)
    assert (await said(words, both))[2] and not both.pressed
    only = Shop(box, then={4: (box.replace("[ ]", "[x]"),)})
    await said(words, only)
    assert only.pressed == [5]


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ("radio button", "toggle button", "button"))
async def test_tick_does_not_press_a_different_role(role: str) -> None:
    desktop = Shop(f"4 {role} (off) Rush checkbox")
    assert (await said("tick rush", desktop))[2] and not desktop.pressed


@pytest.mark.parametrize("role", ["document", "HTML content", "web area", "HTML 内容", "WEB AREA", "网页"])
def test_a_tab_inside_a_page_cannot_be_a_browser_tab(role: str) -> None:
    tree = TREES["windows"].replace("Region: 142 document", f"Region: 142 {role}").splitlines()
    pos = next(i for i, line in enumerate(tree) if "Region: 142 " in line)
    tree[pos] = tree[pos].partition(", Text read-only:")[0]
    indent = tree[pos].partition("Region:")[0] + "\t"
    tree[pos+1:pos+1] = [indent + "Region: 400 tab group (focusable)", indent + "\t401 tab item (selectable) Dashboard"]
    assert titled("\n".join(tree), "dashboard", None) is None
    assert titled("\n".join(tree), "Two", None).number == 279


def test_a_document_and_a_strip_can_be_siblings() -> None:
    result = titled("Tree: full\nRegion: 2 document\nRegion: 3 tab group\n\t4 ( ) tab Inbox", "inbox", None)
    assert result is not None and result.number == 4


def test_a_sibling_group_ends_the_browser_tab_strip() -> None:
    tree = "Tree: full\nRegion: 3 tab group\n\t4 ( ) tab Inbox\nRegion: 5 container\n\t6 ( ) tab Search"
    assert titled(tree, "search", None) is None


def test_a_strip_with_a_missing_parent_cannot_identify_a_browser_tab() -> None:
    tree = "Tree: full\n1 window\n\t\t2 container\n\t\tRegion: 3 tab group\n\t\t\t4 ( ) tab Inbox"
    assert titled(tree, "inbox", None) is None


@pytest.mark.parametrize("child", ["3 region", "static text: 3", "3 text U+200B"])
def test_a_child_label_cannot_hide_a_duplicate_box_or_tab(child: str) -> None:
    boxes = f"Tree: full\n1 check box (off) Save [{child}]\n2 check box (off) Save"
    tabs = f"Tree: full\nRegion: 4 tab group\n\t1 ( ) tab Save - Memory usage - 33.1 MB [{child}]\n\t2 ( ) tab Save"
    assert checkbox(boxes, "Save", None) is None
    assert titled(tabs, "Save", None) is None

@pytest.mark.asyncio
async def test_a_second_matching_tab_before_dispatch_cancels_the_click():
    group = ("Region: 3 tab group", *("\t" + line for line in TABS))
    desktop = Shop(*group, then={2: (*group, "\t8 ( ) tab Pull requests")})
    summary, _, model = await said("go to the pull requests tab", desktop, front=lambda: CHROME_FRONT)
    assert summary.startswith("Not run:") and desktop.pressed == [] and model == []


@pytest.mark.asyncio
async def test_another_matching_checkbox_during_approval_cancels_the_click():
    box = "4 [ ] checkbox Delete all"
    desktop = Shop(box, then={2: (box, "5 [ ] checkbox Delete all")})
    summary, _, model = await said("tick delete all", desktop, allow=True)
    assert summary.startswith("Not run:") and desktop.pressed == [] and model == []


@pytest.mark.asyncio
@pytest.mark.parametrize("verb,before,after", [("tick", "[ ]", "[x]"), ("untick", "[x]", "[ ]")])
@pytest.mark.parametrize("suffix", ["", " option"])
async def test_an_article_can_be_part_of_the_checkbox_label(verb: str, before: str, after: str, suffix: str) -> None:
    words = f"{verb} the guardian{suffix}"
    plain = f"4 {before} checkbox Guardian"
    full = f"5 {before} checkbox The Guardian{suffix}"
    both = Shop(plain, full)
    assert (await said(words, both))[2] and not both.pressed
    only = Shop(full, then={4: (full.replace(before, after),)})
    assert not (await said(words, only))[2] and only.pressed == [5]
    changed = Shop(plain, then={2: (plain, full)})
    summary, _, model = await said(words, changed)
    assert not model and not changed.pressed and summary.startswith("Not run:")


@pytest.mark.asyncio
@pytest.mark.parametrize("other", ["5 [x] checkbox (off) Rush", "5 checkbox (on, off) Rush"])
async def test_inconsistent_status_cannot_hide_a_duplicate(other: str) -> None:
    box = "4 [ ] checkbox Rush"
    ambiguous = Shop(box, other)
    assert (await said("tick rush", ambiguous))[2] and not ambiguous.pressed
    changed = Shop(box, then={2: (box, other)})
    summary, _, model = await said("tick rush", changed)
    assert not model and not changed.pressed and summary.startswith("Not run:")


@pytest.mark.asyncio
async def test_literal_article_and_suffix_may_belong_to_different_boxes() -> None:
    desktop = Shop("3 [ ] checkbox The Weekly", "4 [ ] checkbox Weekly option")
    assert (await said("check the weekly option", desktop))[2] and not desktop.pressed


@pytest.mark.asyncio
async def test_a_status_conflict_on_a_switch_prevents_a_named_click() -> None:
    desktop = Shop("3 switch (on) Express", "4 switch (off, on) Express")
    assert (await said("uncheck Express", desktop))[2] and not desktop.pressed


@pytest.mark.asyncio
@pytest.mark.parametrize("lines", [
    ("4 check box (off, mixed) Rush",),
    ("4 checkbox (mixed) Rush",),
    ("4 [X] checkbox (off) Rush",),
    ("4 [-] checkbox (off) Rush",),
    ("4 [ ] checkbox Rush", "4 [x] checkbox Rush"),
    ("4 switch (off) Rush", "4 switch (mixed) Rush"),
    ("4 switch (off) Rush", "4 switch (disabled, off) Rush"),
    ("4 [ ] checkbox Rush", "4 [ ] checkbox Express"),
])
async def test_an_uncertain_value_prevents_a_click(lines: tuple[str, ...]) -> None:
    desktop = Shop(*lines)
    assert (await said("tick rush", desktop))[2] and not desktop.pressed
    changed = Shop("4 [ ] checkbox Rush", then={2: lines})
    summary, _, model = await said("tick rush", changed)
    assert not model and not changed.pressed and summary.startswith("Not run:")


@pytest.mark.asyncio
async def test_consistent_rows_can_identify_one_box() -> None:
    desktop = Shop("4 [ ] checkbox Rush", "4 check box (off) Rush", then={4: ("4 [x] checkbox Rush",)})
    assert not (await said("tick rush", desktop))[2] and desktop.pressed == [4]


@pytest.mark.asyncio
@pytest.mark.parametrize("second", ["(*) tab (selected) News", "button News", "(*) tab (selected) Bills", "link Bills"])
async def test_an_inconsistent_tab_number_never_receives_a_click(second: str) -> None:
    strip = ("Region: 3 tab group", "\t4 ( ) tab Bills")
    desktop = Shop(*strip, f"\t4 {second}")
    assert (await said("go to the bills tab", desktop, front=lambda: CHROME_FRONT))[2] and not desktop.pressed


@pytest.mark.asyncio
@pytest.mark.parametrize("second", ["( ) tab News", "button News", "( ) tab Bills", "(*) tab (selected) Bills"])
async def test_repeated_tabs_must_agree_before_verification(second: str) -> None:
    first = "4 (*) tab (selected) Bills"
    desktop = Shop("Region: 3 tab group", "\t4 ( ) tab Bills", "\t4 ( ) tab Bills", then={4: (first + "\n4 " + second,)})
    summary, _, model = await said("go to the bills tab", desktop, front=lambda: CHROME_FRONT)
    assert not model and desktop.pressed == [4]
    assert summary.startswith("Switched") == (second == "(*) tab (selected) Bills")


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["button", "link", "radio button"])
async def test_a_reused_control_number_cannot_hide_a_different_target(role: str) -> None:
    desktop = Shop(f"4 {role} Bills", f"4 {role} News")
    assert (await said("click Bills", desktop))[2] and not desktop.pressed


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["secure text field", "text", "custom", "custom button", "menu item"])
async def test_another_role_with_the_same_number_blocks_a_click(role: str) -> None:
    desktop = Shop("4 button Bills", f"4 {role} Bills")
    assert (await said("click Bills", desktop))[2] and not desktop.pressed


@pytest.mark.asyncio
@pytest.mark.parametrize("line", ["Buttons [button]: 4 Bills", "Shelf [upper]: 4 button Bills"])
async def test_a_heading_can_supply_a_second_description_for_one_row(line: str) -> None:
    desktop = Shop(line)
    assert not (await said("click Bills", desktop))[2] and desktop.pressed == [4]

@pytest.mark.asyncio
@pytest.mark.parametrize("caption", ["Bills", "Link", "Text", "Button", "Text only"])
@pytest.mark.parametrize("extra", [(), ("Elements [alert]: 27–33",)])
async def test_real_group_captions_can_also_be_role_names(caption: str, extra: tuple[str, ...]) -> None:
    desktop = Shop("Elements [button]:", f"\t4 {caption}", "\t5 Help", "\t6 Stuff", *extra)
    assert not (await said("click Help", desktop))[2] and desktop.pressed == [5]


@pytest.mark.asyncio
@pytest.mark.parametrize("span", ["4–9", "2–4", "3–5", "1–2, 4–5"])
async def test_an_overlapping_range_prevents_a_conflicting_click(span: str) -> None:
    desktop = Shop("Elements [button]:", "\t4 Bills", "\t5 Help", "\t6 Stuff", f"Elements [alert]: {span}")
    assert (await said("click Bills", desktop))[2] and not desktop.pressed


@pytest.mark.asyncio
@pytest.mark.parametrize("name,off,on", [
    ("Rush", ("4 [x] checkbox Rush", "4 [ ] checkbox Rush", "4 [ ] check box Rush", "4 checkbox (off) Rush", "4 check box (off) Rush"),
     ("4 [ ] checkbox Rush", "4 [x] checkbox Rush", "4 [x] check box Rush", "4 checkbox (on) Rush", "4 check box (on) Rush")),
    ("Delete all", ("4 [ ] checkbox Delete all", "4 [ ] checkbox Delete all, Help: text", "4 [x] checkbox Delete all"),
     ("4 [x] checkbox Delete all", "4 [x] checkbox Delete all, Help: text", "4 [ ] checkbox Delete all")),
])
@pytest.mark.parametrize("stage", [1, 2, 4])
async def test_a_label_limit_cannot_hide_a_contradictory_value(name: str, off: tuple[str, ...], on: tuple[str, ...], stage: int) -> None:
    initial = (f"4 [ ] checkbox {name}",)
    if stage == 1:
        assert checkbox(tree(*off), name, None) is None
        assert checkbox(tree(*on), name, None) is None
        return
    desktop = Shop(*initial, then={stage: ("\n".join(on),) if stage == 4 else off})
    summary, _, _ = await said(f"tick {name}", desktop, allow=True if name == "Delete all" else None)
    if stage == 2:
        assert summary.startswith("Not run:") and not desktop.pressed
    else:
        assert desktop.pressed == [4] and "could not see a change" in summary


@pytest.mark.parametrize("detail", [("7 text A", "7 text B"), ("7 text A", "7 text B", "7 text C", "7 text D")])
def test_unrelated_descriptions_cannot_conceal_a_second_box(detail: tuple[str, ...]) -> None:
    shown = tree("4 [ ] checkbox Rush", "7 [x] checkbox Rush", "7 icon Delete", *detail)
    assert checkbox(shown, "Rush", None) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("platform", ["darwin", "win32", "linux"])
@pytest.mark.parametrize("words,name,before,after,expected", [
    ("勾选礼品包装", "礼品包装", "[ ]", "[x]", "已勾选"),
    ("取消勾选“Rush order”", "Rush order", "[x]", "[ ]", "已取消勾选"),
    ("tick Rush", "Rush", "[ ]", "[x]", "is ticked"),
])
async def test_named_box_changes_on_the_native_driver(monkeypatch, platform: str, words: str, name: str,
                                                       before: str, after: str, expected: str) -> None:
    monkeypatch.setattr(sys, "platform", platform)
    desktop = Shop(f"4 {before} checkbox {name}", then={4: (f"4 {after} checkbox {name}",)})
    summary, asked, model = await said(words, desktop)
    assert desktop.pressed == [4] and not asked and not model
    assert expected in summary
    assert ('.perform_action("AXPress")' in desktop.codes[2]) == (platform == "darwin")


@pytest.mark.asyncio
@pytest.mark.parametrize("allowed", [True, False])
async def test_mac_checkbox_action_requires_approval_for_expedited_shipping(monkeypatch, allowed: bool) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    desktop = Shop("4 [ ] checkbox 加急", then={4: ("4 [x] checkbox 加急",)})
    summary, asked, model = await said("勾选加急", desktop, allow=allowed)
    assert len(asked) == 1 and not model
    assert desktop.pressed == ([4] if allowed else [])
    assert ("已勾选" in summary) == allowed


@pytest.mark.parametrize("position", [" 2 ", " 下一个 ", " 当前 ", "第九个", "第 12 个", " 第十 ", "最后一个 ", "十一", " 当前 的 ", "第 2 个 的 ", "倒数第二个", "倒数 3 个"])
def test_tab_positions_do_not_match_words_inside_chinese_titles(position: str) -> None:
    intent = match(f"切换到{position}标签页")
    assert intent is None or intent.action != "tab_by_title"


@pytest.mark.parametrize("position", [
    "ninth", "11th", "sixth", "22nd", "23rd", "21st", "thirteenth", "second to last", "third from the end",
    "thirty-first", "twenty fifth", "twentieth", "2nd to last", "penultimate", "second-to-last",
])
def test_unsupported_ordinal_is_not_a_tab_title(position: str) -> None:
    intent = match(f"go to the {position} tab")
    assert intent is None or intent.action != "tab_by_title"


@pytest.mark.asyncio
@pytest.mark.parametrize("report", ["( ) tab (selected) Bills", "(*) tab Bills"])
async def test_contradictory_tab_marks_prevent_selection_and_verification(report: str) -> None:
    strip = "Region: 3 tab group"
    before = Shop(strip, "\t4 " + report)
    assert (await said("go to the bills tab", before, front=lambda: CHROME_FRONT))[2] and not before.pressed
    after = Shop(strip, "\t4 ( ) tab Bills", then={4: ("4 " + report,)})
    summary, _, model = await said("go to the bills tab", after, front=lambda: CHROME_FRONT)
    assert not model and after.pressed == [4] and not summary.startswith("Switched")
