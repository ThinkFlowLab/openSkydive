"""A yes to a number read back in the user's own words ("好", "确认执行"): the ear says that it is a yes, as for a step, and
the words say nothing else."""

import pytest

from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.live_voice import ANSWER_SLOW_ZH, NO_YES_WORD, TOO_QUIET_ZH
from openskydive_bridge.voice_numbers import is_own_yes, is_yes

from .test_live_voice import App, ear
from .test_live_voice_answer import ear as allows
from .test_live_voice_clarify import Responds
from .test_live_voice_numbers import PAY
from .test_voice_number_button import asked, asked_with_nothing_running, asks, beside_a_card, is_open, requests, shown, waits
from .test_voice_number_yes import alert, hands, holder, says

OWN = ["确认执行", "确认执行。", "我确认", "好", "好的", "好啊", "確認執行"]
# Said by someone who did not agree, or not yet.
NO_YES = ["好，但是先等一下", "好，但是", "好像不对", "好多了", "我确认一下", "确认执行之前先看一眼", "先别确认", "没确认", "确认吗", "确认1900", "好，1900",
          "I do not confirm", "Sure, but wait", "OK", "Sure", "D'accord", "Vale", "行", "I confirm", "yes wait", "wait, yes", "can't confirm", "I confirm nothing", "没法确认",
          "稍后确认", "确认有误", "确认错了", "拒绝确认", "停，确认", "我的确认", "好好", "确认执行错了", "好吗"]


def sent(agent):
    return len(agent.steered)


async def says_yes(app, words, local=None, **more):
    await says(app, words, words if local is None else local, allows(True, words), **more)


@pytest.mark.parametrize("words", OWN)
async def test_a_yes_in_other_words_sends_the_number_once(words):
    assert not is_yes(words)
    app, agent = await asked()
    await says_yes(app, words)
    assert sent(agent) == 1 and agent.steered[0].endswith(PAY) and holder(app) is None and not is_open(app)
    assert not app.of("voice_alert") and not app.of("voice_answer")
    await app.session.close()


async def test_with_nothing_running_it_starts_the_request():
    app = await asked_with_nothing_running()
    await says_yes(app, "确认执行")
    assert requests(app) == [PAY] and not is_open(app)
    await app.session.close()


@pytest.mark.parametrize("words", NO_YES)
async def test_words_that_say_more_send_nothing_also_when_the_ear_takes_them_for_a_yes(words):
    app, agent = await asked()
    await says_yes(app, words, seconds=1.0)
    assert sent(agent) == 0 and holder(app) == "voice"
    await app.session.close()


@pytest.mark.parametrize("call", [ear("change", "好"), ear("ack", "好"), ear("chat", "好"), ear("unclear", "好"), ear("answer", "好"),
                                  allows(True, "可以"), None], ids=["change", "ack", "chat", "unclear", "no answer", "other words", "no call"])
async def test_the_words_alone_are_no_yes(call):
    app, agent = await asked()
    await says(app, "好", "好", *([call] if call else []))
    assert sent(agent) == 0 and holder(app) == "voice"
    await app.session.close()


async def test_a_change_said_with_it_is_no_yes():
    app, agent = await asked()
    await says(app, "好的，改成发给李四", "好的改成发给李四", allows(True, "好的"), ear("change", "改成发给李四"), seconds=1.4)
    assert not any(words.endswith(PAY) for words in agent.steered)
    await app.session.close()


async def test_after_other_words_only_the_button_says_yes():
    app, agent = await asked()
    await says(app, "今天天气怎么样", "今天天气怎么样", ear("question", "今天天气怎么样"), seconds=1.2)
    await says_yes(app, "好")
    assert sent(agent) == 0 and waits(app)
    await app.session.close()


async def test_a_faint_one_and_one_not_heard_whole_count_the_second_time():
    for more in ({"loud": False}, {"local": "先别确认执行"}, {"seconds": 3.0}):
        app, agent = await asked()
        app.backend.transcript_in_pieces = True  # as Gemini: only then may the end of a sentence be missing
        await says_yes(app, "确认执行", **more)
        assert sent(agent) == 0 and is_open(app)
        assert (alert(app) == TOO_QUIET_ZH) == ("loud" in more) and (alert(app) == ANSWER_SLOW_ZH) == ("seconds" in more)
        await says_yes(app, "确认执行")
        assert sent(agent) == 1
        await app.session.close()


@pytest.mark.parametrize("words, chinese", [("给小王转1500", True), (PAY, False)])
async def test_a_number_read_back_in_chinese_leaves_out_the_word_that_answers_a_step(words, chinese):
    app = App(backend=Responds)
    await app.voice_on(ui=["voice_number"])
    await asks(app, words, name="start_task")
    told = next(sent[2] for sent in app.backend.sent if sent[0] == "respond")
    assert shown(app)["question"] in told and (NO_YES_WORD in told) is chinese
    await app.session.close()


async def test_the_apps_own_words_are_no_yes():
    app, agent = await asked()
    app.live._app_said = {0: "请说好的。"}
    near = type(app.live)._echo
    app.live._echo = lambda turn: near(app.live, turn) if turn.near_playback else setattr(turn, "near_playback", True) or near(app.live, turn)
    await says_yes(app, "好的")
    assert sent(agent) == 0 and is_open(app)
    await app.session.close()


async def test_your_hands_pause_and_a_steps_question_ask_for_the_button():
    app, agent = await asked()
    hands(app)
    await says_yes(app, "好")
    assert sent(agent) == 0 and holder(app) == "user_input" and waits(app)
    await app.session.close()
    app = await beside_a_card()
    await app.speak("好")
    await app.backend.says(allows(True, "好"), LiveEvent("turn_done"))
    assert not app.of("voice_answer") and not app.of("voice_steer") and waits(app)
    await app.session.close()


@pytest.mark.parametrize("words, yes", [
    *((words, True) for words in OWN), *((words, False) for words in NO_YES), ("", False), ("那个", False), ("好但是", False), ("よろしいですか", False), ("確認したい", False), ("je ne confirme pas", False), ("Evet", False), ("nope", False), ("не подтверждаю", False)])
def test_which_words_may_be_a_yes(words, yes):
    assert is_own_yes(words) is yes
