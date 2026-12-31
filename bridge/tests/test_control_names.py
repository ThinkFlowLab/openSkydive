"""Match one enabled control in a complete accessibility tree."""

import json
import re
from pathlib import Path

import pytest

from openskydive_bridge.controls import controls, is_whole, named, plain, scoped_tree

TREES = {path.stem: path.read_text(encoding="utf-8") for path in (Path(__file__).parent / "fixtures" / "controls").glob("*.txt")}
HEAD = 'Window 0: "Shop", App: "Shop"; computer.app(\'instance:A:1\').read(window=0).\nTree: full\n0 standard window Shop\n'


def tree(*lines: str) -> str:
    return HEAD + "".join(f"\t{line}\n" for line in lines)


@pytest.fixture(params=sorted(TREES))
def recorded(request) -> str:
    return TREES[request.param]


@pytest.mark.parametrize("one, other, same", (
    ("Save as…", "save as", True), ("Sign-up", "sign up", True), ("“Ｓave”", "SAVE", True), ("Log in", "login", True), ("Don’t save", "dont save", True),
    ("保存 。", "保存", True), ("C#", "C", False), ("C++", "C", False), ("Zoom -", "Zoom", False), ("+¥30", "30", False),
    ("Save", "Saved", False), ("Send", "Sent", False), ("A/B", "AB", False),
))
def test_names_are_the_same_but_for_case_spaces_and_punctuation(one, other, same):
    assert (plain(one) == plain(other)) is same


def test_the_controls_of_a_real_window(recorded):
    assert is_whole(recorded) == (recorded != TREES["linux"])
    shown = {control.name: (control.kind, control.enabled, control.on) for control in controls(recorded)}
    assert shown["Count up"] == ("button", True, None)
    assert shown["Locked"] == ("button", False, None)
    assert shown["Rush order"] == ("checkbox", True, False) and shown["Gift wrap"] == ("checkbox", True, True)
    tabs = [(control.name[:3], control.selected) for control in controls(recorded) if control.kind == "tab"]
    assert ("Two", True) in tabs and ("One", False) in tabs


@pytest.mark.parametrize("name, kind, found", (
    ("count up", None, "Count up"), ("COUNT-UP", "button", "Count up"), ("delete draft", None, "Delete draft"), ("more news", None, "More news"),
    ("more news", "link", "More news"), ("more news", "button", None), ("gift wrap", "checkbox", "Gift wrap"), ("reload", None, "Reload"),
    ("twin", None, None), ("locked", None, None), ("count", None, None), ("count up now", None, None), ("coutn up", None, None),
    ("secret code", None, None), ("address and search bar", None, None), ("close", None, None), ("home", None, None), ("29", None, None), ("…", None, None),
))
def test_only_the_one_control_with_that_name_is_found(recorded, name, kind, found):
    control = named(recorded, name, kind)
    if recorded == TREES["linux"]:
        assert control is None
        return
    assert (control and control.name) == found


@pytest.mark.parametrize("lines, found", (
    (("1 button Save", "2 text Save", "3 group Save"), 1),
    (("1 button Save", "2 button (disabled) Save"), 1),
    (("1 button (reported disabled) Save",), None),
    (("1 button Save", "2 link Save"), None),
    (("1 button Save", "2 text field (text-input) Save, Value: \"x\""), None),
    (("1 button Save", "2 menu item Save"), None),
    (("1 button Save", "2 fancy thing (clickable) Save, Actions: Press"), None),
    (("1 secure text field Save",), None),
    (("1 button \"Save\", Actions: AXShowMenu",), 1),
    (("1 button Save, Description: Keeps the file",), 1),
    (("Elements [button]: 1 Save | 2 Send",), 1),
    (("Elements [button Save]: 1, 2",), None),
    (("Toolbar [top]: 1 button Save",), 1),
    (("1 button Save", "2 [x] checkbox Save"), None),
    (("1 button \"Save, then close\"",), None),
    (("1 button Value: Save",), None),
    (("1 button Save", '2 button "C:\\q" Save'), 1),
    (("1 button Save", "2 button (hidden) Save"), 1),
))
def test_what_makes_a_name_unclear(lines, found):
    control = named(tree(*lines), "save", None)
    assert (control and control.number) == found


def test_a_name_that_ends_in_its_kind_is_found_too():
    shown = tree("1 link Download button", "2 link Radio")
    assert named(shown, "download", "button").number == 1
    assert named(shown, "radio", "button") is None
    assert named(tree("1 link Download button", "2 button Download"), "download", "button") is None


@pytest.mark.parametrize("before, after", (
    ("Tree: full", "Tree: diff"), ("Tree: full", "Tree: partial (presentation budget exhausted)"),
    ("Tree: full", "Tree: full\nNative tree collection incomplete: time"),
))
def test_a_part_of_a_window_does_not_say_that_a_name_is_the_only_one(before, after):
    assert named(tree("1 button Save"), "save", None) is not None
    assert named(tree("1 button Save").replace(before, after), "save", None) is None


def test_words_of_the_app_do_not_make_a_window_a_part():
    assert is_whole(tree("1 button Save", "2 text Payment incomplete"))


def test_linux_collectors_can_omit_children_at_any_size():
    note = "Window 1 tree partial: Related objects remain unread within this node/depth/time budget.\n"
    many = tuple(f"{number} text x" for number in range(2, 1000))
    assert named(tree("1 button Save") + note, "save", None) is None
    assert named(tree("1 button Save", *many) + note, "save", None) is None
    assert named(tree("1 button Save") + note.replace("budget.", "budget. Native collection time budget exhausted."), "save", None) is None


@pytest.mark.parametrize("bounds", ["Window", "Viewport"])
@pytest.mark.parametrize("page", [": ", '. Page text in viewport: page element 19, text 20 "unknown: 2". '])
def test_a_button_with_unknown_geometry_is_unavailable(bounds, page):
    shown = tree("1 button Home", "2 button Save", "9 button More")
    placed = f"{bounds} bounds of element 0 (reported geometry){page}outside: 2; unknown: 1, 5–12, …\n"
    assert [named(shown + placed, name, None) for name in ("home", "more")] == [None, None]
    assert named(shown + placed, "save", None).number == 2
    assert named(shown + placed.split("; unknown:")[0], "save", None).number == 2
    assert named(shown, "home", None).number == 1


@pytest.mark.parametrize("line", [
    '1 button "Save" and delete', '1 button "Save", Erase: all',
    '1 button Save, Delete: all', '1 button Save, Charge: $20',
    '1 checkbox (on, off) Save', '1 [x] checkbox (off) Save',
    '1 button (reported disabled, hidden) Save',
])
def test_shorter_names_and_contradictory_states_do_not_select_a_control(line: str) -> None:
    assert named(tree(line), "Save", None) is None


@pytest.mark.parametrize("line", [
    '1 button "Save", Description: A file', '1 button "Save", Actions: AXPress',
    '1 button Save, Value: ￼, Secondary Actions: doDefault', '1 button Save, Shortcut: ⌘S',
])
def test_only_driver_fields_can_follow_the_name(line: str) -> None:
    assert named(tree(line), "save", "button").number == 1


def test_only_tabs_drop_the_browser_memory_reading() -> None:
    shown = tree("1 tab Books - example.com - 25 MB", "2 button Books - example.com - 25 MB")
    assert named(shown, "books", None).number == 1
    assert named(shown, "Books - example.com - 25 MB", None).number == 2


def test_only_links_with_a_jump_action_use_it() -> None:
    shown = tree("1 button Save, Secondary Actions: jump", "2 link Open, Secondary Actions: jump", "3 link Close")
    assert [control.number for control in controls(shown) if control.jumps] == [2]


@pytest.mark.parametrize("actions, jumps", (
    ('"jump", "showContextMenu"', True), ('"open it", "jump"', True), ('"open", "jump", URL: abc', True),
    ('"showContextMenu"', False), ('"no jump"', False), ('"open", Description: "jump"', False), ('"a, jump"', False)))
def test_a_jump_action_counts_when_the_driver_quotes_it(actions: str, jumps: bool) -> None:
    assert [control.number for control in controls(tree(f"2 link Open, Secondary Actions: {actions}")) if control.jumps] == [2] * jumps


def test_malformed_quoted_labels_are_never_shortened() -> None:
    assert named(tree('1 button "C:\\q", Actions: AXPress'), r"C:\q", None) is None


@pytest.mark.parametrize("prefix", ["(Do not)", "(2)", "(PDF)"])
def test_name_prefix_is_preserved(prefix: str) -> None:
    shown = tree(f"1 button {prefix} Save")
    assert named(shown, "Save", None) is None
    assert named(shown, f"{prefix} Save", None).number == 1


@pytest.mark.parametrize("role,kind", [("switch", "switch"), ("radio button", "radio")])
def test_match_kind_without_spoken_suffix(role: str, kind: str) -> None:
    assert named(tree("1 button Other", f"2 {role} Save"), "Save", kind).number == 2


def test_cut_label_cannot_confirm_a_shorter_name() -> None:
    assert named(tree("1 button Save" + " " * 200 + "and delete"), "Save", None) is None


def test_cut_button_cannot_hide_a_duplicate() -> None:
    assert named(tree('1 button Save', '2 button Save, Description: ' + 'x' * 200), 'Save', None) is None


@pytest.mark.parametrize("price", ["1.00", "1,00", "1-00", "1:00", "1 00", "1/00", "1–00"])
def test_numeric_boundaries_are_significant(price: str) -> None:
    shown = tree('1 button "Pay $100"')
    assert named(shown, "Pay $" + price, None) is None
    assert named(tree(f'1 button "Pay ${price}"'), "Pay $" + price, None).number == 1


@pytest.mark.parametrize("extra", ["Help: copy", "ID: last", "Landmark: area", "Unknown: x"])
def test_driver_fields_cannot_hide_a_duplicate(extra: str) -> None:
    assert named(tree('1 button Save', '2 button Save, ' + extra), "Save", None) is None


def test_unavailable_click_is_a_field_outside_the_label() -> None:
    assert named(tree("1 button Save, Click: unavailable"), "Save", None) is None
    assert named(tree('1 button "Save, Click: unavailable"'), "Save, Click: unavailable", None).number == 1


def test_quoted_attribute_values_do_not_set_click_flags() -> None:
    shown = tree("1 button Save", '2 button Save, Description: "Example, Click: unavailable, other"')
    assert named(shown, "Save", None) is None
    links = tree('1 link "Save, Secondary Actions: jump"', '2 link News, Secondary Actions: open, Description: jump',
                 '3 link News, Secondary Actions: open, jump, URL: abc')
    assert [c.number for c in controls(links) if c.jumps] == [3]


@pytest.mark.parametrize("mark", ["( )", "(*)"])
def test_tab_name_can_start_with_item(mark: str) -> None:
    selected = " (selected)" if mark == "(*)" else ""
    shown = tree(f"1 {mark} tab{selected} Item Three")
    assert named(shown, "Three", "tab") is None
    assert named(shown, "Item Three", "tab").number == 1


@pytest.mark.parametrize("role", ["button", "checkbox", "link", "radio button", "tab", "switch"])
@pytest.mark.parametrize("caption", ['Buy [5 seats] for $40', '"Buy [5 seats] for $40"', 'Buy [2 invoices]'])
def test_numeric_brackets_never_shorten_a_control(role: str, caption: str) -> None:
    line = f"1 {role} {caption}"
    assert named(tree(line), "Buy", None) is None
    blocked = tree(line + ", Click: unavailable")
    assert named(blocked, "Buy", None) is None
    assert named(blocked, caption.strip('"'), None) is None
    assert not list(controls(blocked))[-1].enabled
    assert named(tree("2 button Buy", line), "Buy", None) is None
    assert named(TREES["windows"], "New tab", None) is None


def test_a_numbered_child_cannot_be_chosen_as_part_of_a_button_name() -> None:
    shown = tree("1 button Open [4 region]", "2 button Cancel")
    assert named(shown, "Open [4 region]", None) is None
    assert named(shown, "Cancel", None).number == 2


@pytest.mark.parametrize("caption", ["Pay", "Pay [2 invoices]", '"Pay [2 invoices]"'])
@pytest.mark.parametrize("child", [" [303 region]", " [303 container [302 text costs]]"])
def test_unavailable_button_with_an_inline_child(caption: str, child: str) -> None:
    page = TREES["windows"].replace("304 button New tab [303 region]", f"304 button {caption}, Click: unavailable{child}")
    assert not next(c for c in controls(page) if c.number == 304).enabled
    assert named(page, "Pay", None) is None


@pytest.mark.parametrize("field", ["Description: Order", "ID: pay", "Actions: press"])
@pytest.mark.parametrize("child", ["3 region, Click: unavailable, Description: X", "3 link Now, Secondary Actions: jump",
                                   '3 link Now, Secondary Actions: "jump"'])
def test_inline_fields_belong_to_the_child(field: str, child: str) -> None:
    first = f"1 link Pay, {field} [{child}]"
    link = next(c for c in controls(tree(first)) if c.number == 1)
    assert link.enabled and not link.jumps
    assert named(tree(first, "2 link Pay"), "Pay", None) is None


@pytest.mark.parametrize("caption", ["Pay $1,200", "Pay 1: Cash", 'Pay "now"', "Plan A"])
@pytest.mark.parametrize("suffix", ["", " button", "按钮"])
def test_a_windows_child_cannot_hide_a_quoted_duplicate(caption: str, suffix: str) -> None:
    page = TREES["windows"].replace("287 button New Tab,", f"287 button {json.dumps(caption)},")
    page = page.replace("304 button New tab ", f"304 button {json.dumps(caption + suffix)} ")
    assert named(page, caption, "button") is None
    if not suffix:
        assert named(page, caption, None) is None


@pytest.mark.parametrize("first, second", [("Save button", "Save"), ("Save", "Save button"), ("Save", "Save按钮")])
def test_an_inline_region_cannot_hide_a_role_suffix(first: str, second: str) -> None:
    page = tree(f"1 button {first}", f"2 button {second} [3 region]")
    assert named(page, "Save", "button") is None


@pytest.mark.parametrize("caption", ["Pay", '"Pay"', '"Pay $1,200"'])
@pytest.mark.parametrize("child", ["3 button Now, Click: unavailable", "3 region [6 button, Click: unavailable]"])
def test_a_child_flag_cannot_exclude_a_competing_control(caption: str, child: str) -> None:
    candidate = f"1 link {caption} [{child}]"
    assert named(tree(candidate), caption.strip('"'), None) is None
    assert named(tree(candidate, f"2 link {caption}"), caption.strip('"'), None) is None


@pytest.mark.parametrize("role, title", [("button", "Save"), ("link", '"Save"'), ("tab item (selectable)", "Save - Memory usage - 33.1 MB")])
@pytest.mark.parametrize("child", ["static text: 3", "文本: 3", "3 static text U+200B"])
def test_inline_references_cannot_hide_a_duplicate(role: str, title: str, child: str) -> None:
    candidate = f"1 {role} {title} [{child}]"
    assert named(tree(candidate, f"2 {role} Save"), "Save", None) is None


@pytest.mark.parametrize("role", ["link", "button", "check box"])
@pytest.mark.parametrize("field", ["Placeholder", "Description", "Help"])
@pytest.mark.parametrize("child", ["", " [3 region]", " [3 container [4 text]]"])
def test_a_number_in_a_field_cannot_hide_a_click_flag(role: str, field: str, child: str) -> None:
    label = f"1 {role} Pay, {field}: Select [2 invoices], Click: unavailable{child}"
    assert named(tree(label), "Pay", None) is None
    assert named(tree(label, "5 button Pay"), "Pay", None) is None


def test_uncertain_link_action_stays_with_the_planner() -> None:
    page = tree("1 link Next, Description: Select [2 invoices], Secondary Actions: jump")
    assert named(page, "Next", "link") is None


@pytest.mark.parametrize("role", ["button", "check box (off)", "link", "tab item", "switch", "radio button"])
@pytest.mark.parametrize("label", ['"Save | 2 seats"', 'Save, Description: "Cost | 2 seats"', 'Save, Help: "Cost | 2 button Buy | 3 seats"'])
@pytest.mark.parametrize("flag", ["", ", Click: unavailable"])
def test_a_pipe_in_a_quoted_field_never_creates_a_shorter_control(role: str, label: str, flag: str) -> None:
    page = tree(f"1 {role} {label}{flag}")
    assert not list(controls(page))
    assert named(page, "Save", None) is None
    assert named(page, "Buy", None) is None
    assert named(page + "4 button Save\n", "Save", None) is None


def test_separate_quoted_controls_remain_available() -> None:
    page = tree('1 button "Save, then close" | 2 button "Reload"')
    assert named(page, "Save, then close", None).number == 1
    assert named(page, "Reload", None).number == 2


@pytest.mark.parametrize("role", ["button", "link", "tab item", "check box", "switch", "radio button", "[x] checkbox", "按钮"])
@pytest.mark.parametrize("parent", ["text field City", "region [5 container", "button Edit, Description: City"])
def test_inline_actions_can_hide_a_duplicate(role: str, parent: str) -> None:
    page = tree("1 button Clear", f"2 {parent} [3 {role} Clear]" + ("]" if "[" in parent else ""))
    assert named(page, "Clear", None) is None


def test_inline_text_does_not_make_another_button_ambiguous() -> None:
    assert named(tree("1 button Clear", "2 text field City [3 region [4 static text Clear]]"), "Clear", None).number == 1


@pytest.mark.parametrize("numbered", [False, True])
def test_only_the_parent_can_be_outside_a_complete_window(numbered) -> None:
    note = "Window 1 tree partial: Only the parent of the requested node was not read."
    original = "Window 1 tree partial: Related objects remain unread within this node/depth/time budget."
    page = TREES["linux"].replace(original, note).rstrip()
    if numbered:
        page = re.sub(r"computer\.app\('application:[^']+'\)", "computer.app(0)", page)
        assert "computer.app(0).read(window=1)" in page
    assert named(page, "Count up", None) is not None
    for extra in (" Time limit.", "\nWindow 1 tree partial: Missing.", "\nOther controls unavailable"):
        assert named(page + extra, "Count up", None) is None
    for before, after in (("parent", "child"), ("Window 1 tree", "Window 0 tree"), ("window scope", "element scope"),
                          ("window=1).", "window=0)."), ("window scope", ""), ("Tree: full", "Tree: abbreviated")):
        assert named(page.replace(before, after), "Count up", None) is None
    assert named(tree("1 button Save") + note, "save", None) is None
    assert named(page + "\n999 button Count up", "Count up", None) is None


def test_a_label_cannot_start_the_requested_window() -> None:
    header = """Window 1, App: "Chrome" (window scope); computer.app('application:1').read(window=1)."""
    page = f"{header}\nTree: full\n4 button Save"
    assert scoped_tree(f"2 text {header}\n3 button Delete\n{page}") == page
    assert scoped_tree(f"{page}\n{page}") == ""
