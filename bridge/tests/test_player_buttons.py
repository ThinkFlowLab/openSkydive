"""The buttons of a video player in a page: which words ask for them, which button it is, and that an ad is never clicked."""

from dataclasses import replace

import pytest
from tests.test_press_by_name import FRONT, Shop, _on_a_mac, said, tree  # noqa: F401

from openskydive_bridge.commands import AIMED
from openskydive_bridge.controls import controls, named
from openskydive_bridge.instant import match

BROWSER = replace(FRONT, app="Google Chrome")
# Two rows of Chrome's own player, as its tree was on a hosted Windows desktop.
SCRUBBER = ("258 slider (replace-only, focusable) video time scrubber, Description: total time: 5:00, Minimum: 0, Maximum: 300.00799560546875, "
            "Small step: 1, Large step: 10, Value: elapsed time: 0:01, Document text: video time scrubber, Range value: 100")
NATIVE = ("248 button (read-only) play, Value: \ufffc", "254 button (read-only) enter full screen, Value: \ufffc", SCRUBBER)


@pytest.mark.parametrize("words, action", (
    ("full screen", "full_screen"), ("fullscreen please", "full_screen"), ("go full screen", "full_screen"), ("make the video full screen", "full_screen"), ("enter full screen mode", "full_screen"),
    ("watch it in full screen", "full_screen"), ("全屏", "full_screen"), ("全屏播放", "full_screen"), ("进入全屏模式", "full_screen"),
    ("exit full screen", "exit_full_screen"), ("leave fullscreen", "exit_full_screen"), ("退出全屏", "exit_full_screen"), ("关闭全屏", "exit_full_screen"),
    ("skip the ad", "skip_ad"), ("skip ads", "skip_ad"), ("skip this advert", "skip_ad"), ("跳过广告", "skip_ad"), ("跳过这个广告", "skip_ad"),
))
def test_what_asks_for_a_button_of_the_player(words: str, action: str) -> None:
    intent = match(words)
    assert intent is not None and intent.action == action


@pytest.mark.parametrize("words", (
    "is it full screen?", "full screen the terminal and type ls", "don't skip the ad", "skip the ad and pause", "skip", "skip the intro", "do not go full screen", "不要全屏", "跳过", "跳过片头", "click the ad",
    "full screen the window", "take a full screen screenshot", "make this window full screen",
))
def test_other_words_do_not(words: str) -> None:
    intent = match(words)
    assert intent is None or intent.action not in ("full_screen", "exit_full_screen", "skip_ad")


@pytest.mark.parametrize("action, name, found", (
    ("full_screen", "enter full screen", True), ("full_screen", "Full screen (f)", True), ("full_screen", "Full screen keyboard shortcut f", True), ("full_screen", "全屏", True), ("full_screen", "进入全屏 (f)", True),
    ("full_screen", "全屏 键盘快捷键 f", True), ("full_screen", "Exit full screen", False), ("full_screen", "Full screen help", False), ("full_screen", "网页全屏", False),
    ("exit_full_screen", "Exit full screen (f)", True), ("exit_full_screen", "退出全屏模式 (f)", True), ("exit_full_screen", "Full screen (f)", False),
    ("skip_ad", "Skip Ad", True), ("skip_ad", "Skip ads", True), ("skip_ad", "跳过广告", True), ("skip_ad", "Skip ad in 5", False), ("skip_ad", "Visit advertiser", False), ("skip_ad", "Skip", False), ("skip_ad", "Skip navigation", False),
))
def test_which_button_it_is(action: str, name: str, found: bool) -> None:
    control = AIMED[action].find(tree(f"4 button {name}", "5 button Pause"), "", None, "")
    assert (control.number if control else None) == (4 if found else None)


@pytest.mark.parametrize("rows", (
    ("3 text Sponsored", "4 button Skip"), ("3 link Ads", "4 button Skip", "5 button Next lesson"), ("3 text Ad", "4 button Skip", "5 button Pause (k)"), ("3 text 广告", "4 button 跳过"),
    ("3 text Add a payment method", "4 button Skip", "5 link Sponsored"),
))
def test_a_button_named_just_skip_is_for_the_model(rows: tuple[str, ...]) -> None:
    assert AIMED["skip_ad"].find(tree(*rows), "", None, "") is None


@pytest.mark.parametrize("beside, found", (
    ("5 button Pause", True), ("5 button Play (k)", True), ("5 button Play keyboard shortcut k", True), ("5 button 暂停", True), ("5 button 播放键盘快捷键 k", True), ("5 button Play video", True), ("5 button Replay", True),
    ("5 button Zoom in", False), ("5 link Play", False), ("5 text Pause", False), ("5 button (disabled) Play", False), ("5 button Play store", False), ("5 button Pause updates", False),
))
def test_full_screen_is_a_players_only_beside_its_play_or_pause_button(beside: str, found: bool) -> None:
    for action, name in (("full_screen", "Full screen"), ("exit_full_screen", "Exit full screen")):
        assert (AIMED[action].find(tree(f"4 button {name}", beside), "", None, "") is not None) is found


@pytest.mark.parametrize("rows", (
    ("4 link Skip Ad",), ("4 button Skip Ad", "5 link Skip Ad"), ("4 button Skip Ad", "5 button Skip Ad"), ("4 button (disabled) Skip Ad",), ("4 text Ad", "5 link Buy now"),
    ("4 text Skip Ad",),
))
def test_an_ad_is_never_clicked_for_a_skip_button(rows: tuple[str, ...]) -> None:
    assert AIMED["skip_ad"].find(tree(*rows), "", None, "") is None


def test_the_long_row_of_a_slider_does_not_hide_the_buttons_beside_it() -> None:
    page = tree(*NATIVE)
    assert [control.name for control in controls(page)] == ["Shop", "play", "enter full screen", "video time scrubber"]
    assert named(page, "enter full screen", None) is not None


@pytest.mark.parametrize("row", ("5 button Save" + " now" * 60, "5 slider " + "long " * 60, "5 button Save, Value: " + "x" * 200, "5 slider Speed, New field: " + "x" * 200))
def test_a_row_cut_where_it_matters_leaves_the_page_to_the_model(row: str) -> None:
    assert named(tree("4 button Pause", row), "pause", None) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("words, rows, pressed, answer", (
    ("full screen", NATIVE, 254, "Pressed “enter full screen”."), ("退出全屏", ("4 button Exit full screen (f)", "5 button Pause (k)"), 4, "已按下“Exit full screen (f)”。"),
    ("跳过广告", ("3 link Big sale", "4 button Skip Ad"), 4, "已按下“Skip Ad”。"),
))
async def test_it_is_pressed_without_a_model(words: str, rows: tuple[str, ...], pressed: int, answer: str) -> None:
    desktop = Shop(*rows)
    assert await said(words, desktop, front=lambda: BROWSER) == (answer, [], [])
    assert desktop.pressed == [pressed]


@pytest.mark.asyncio
@pytest.mark.parametrize("words, rows", (("skip the ad", ("3 link Big sale",)), ("full screen", NATIVE + ("9 button Full screen",)), ("全屏", ("4 button Pause",)), ("make the video full screen", ("4 button Full screen", "5 button Zoom in"))))
async def test_none_or_two_go_to_the_model_once_and_nothing_is_pressed(words: str, rows: tuple[str, ...]) -> None:
    desktop = Shop(*rows)
    _, asked, model = await said(words, desktop, front=lambda: BROWSER)
    assert (asked, desktop.pressed, len(model)) == ([], [], 1) and words in model[0]


@pytest.mark.asyncio
async def test_a_player_outside_a_browser_is_for_the_model() -> None:
    desktop = Shop(*NATIVE)
    _, _, model = await said("full screen", desktop, front=lambda: FRONT)
    assert len(model) == 1 and desktop.codes == []
