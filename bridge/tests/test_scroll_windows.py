import base64
from dataclasses import replace
from types import SimpleNamespace

import pytest

from .test_scroll_commands import CHROME, GONE, LINE, Browser, Conversation, Desktop, window_with


@pytest.mark.parametrize("looks, turns, asked", ((1, 0, 1), (2, 0, 1), (3, 1, 0), (4, 2, 0)))
async def test_a_small_window_that_stays_in_front_leaves_it_to_the_agent_until_a_turn_was_sent(monkeypatch, looks, turns, asked):
    left = [CHROME] * looks
    small = replace(CHROME, small_window=8)
    browser = Browser(moves_at=())
    said = Conversation(monkeypatch, "darwin", Desktop(browser), instant_target=lambda: left.pop(0) if left else small)
    await said.say("scroll down")
    assert (len(browser.scrolled), len(said.planner.queries)) == (turns, asked)
    await said.session.close()


@pytest.mark.parametrize("words", ["scroll down", "scroll to the bottom"])
async def test_a_sibling_picture_cannot_prove_a_turn(monkeypatch, words):
    class Losing(Browser):
        def read(self, *, view: str, window: int | None = None) -> SimpleNamespace:
            if self.scrolled and window is not None:
                raise RuntimeError(GONE)
            return super().read(view=view, window=window)

    browser = Losing()
    said = Conversation(monkeypatch, "darwin", Desktop(browser))
    end = await said.say(words)
    assert (end.fields["summary"], len(browser.scrolled), said.planner.queries) == ("Scroll sent. Movement unconfirmed.", 1, [])
    await said.session.close()


async def test_resizing_cannot_verify_movement_or_trigger_a_second_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    class Resized(Browser):
        def picture(self) -> bytes:
            return base64.b64decode(window_with(LINE, size=(900 if self.scrolled else 1064, 638)))

    browser = Resized(moves_at=())
    said = Conversation(monkeypatch, "darwin", Desktop(browser))
    result = await said.say("scroll down")
    assert result.type == "failed" and result.fields["reason"].code == "failed.instantUnsure"
    assert len(browser.scrolled) == 1 and not said.planner.queries
    await said.session.close()
