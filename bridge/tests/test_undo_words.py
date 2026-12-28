"""Which sentences ask to undo what was typed."""
import pytest

from openskydive_bridge.live_voice import follows, now_said
from openskydive_bridge.undo_words import asks_undo

YES = ["undo", "Undo that.", "undo it", "undo this!", "ok, undo that please", "Okay undo that", "no, undo that", "Oh no, undo it",
       "please undo what you just did", "undo what you did", "undo your last change", "undo the last change", "revert that", "Revert it.",
       "take that back", "change it back", "change that back", "put it back", "put that back", "put it back how it was",
       "Put it back the way it was", "UNDO  THAT", "撤销", "撤消", "撤銷", "还原", "還原", "请撤销。", "帮我撤销一下", "麻烦改回去吧", "改回来",
       "把它改回去", "把它改回来", "恢复原样", "撤销刚才的操作", "撤销刚才的修改", "撤销刚才的", "撤销上一步", "还原刚才的修改！"]
NO = ["", "please", "no undo", "no undo that", "undo that and send it", "don't undo that", "do not undo that", "why undo that?", "undo that?", "undo everything",
      "undo the last three", "undo the formatting", "undo that in Word", "put it back in the folder", "cancel", "stop", "take that",
      "撤回", "恢复", "取消", "不要撤销", "别撤销", "撤销吗", "为什么撤销", "撤销订单", "撤销刚才的操作然后保存", "怎么改回去"]


@pytest.mark.parametrize("said", YES)
def test_a_sentence_that_only_asks_to_undo_counts(said):
    assert asks_undo(said)


@pytest.mark.parametrize("said", NO)
def test_a_sentence_that_says_anything_else_does_not(said):
    assert not asks_undo(said)


def test_words_that_only_begin_like_the_note_of_the_last_task_stay_whole():
    assert now_said('After the last task ("x') == 'After the last task ("x'


@pytest.mark.parametrize("said", ["undo that", "改回去"])
def test_said_while_the_last_task_ran_it_counts_too(said):
    assert asks_undo(follows("Add an order for Ada", said)) and not asks_undo(follows("undo that", "add an order"))
