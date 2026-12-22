"""Short spoken commands told on this machine (local_words.py) and how cloud voice acts on them (live_voice.py).
No test here loads a model or reaches the network: a fake spotter says what was heard."""

import asyncio

import pytest

from openskydive_bridge.live_port import PAUSE, RESUME, STOP, LiveEvent
from openskydive_bridge.live_voice import HELD_NOT_CAUGHT, NOT_CAUGHT
from openskydive_bridge.local_words import near_a_hold, command_of, sounds_like_a_hold

from .test_live_voice import App, Steerable, call, SLOW


@pytest.mark.parametrize("heard, command", [
    ("停一下", PAUSE), ("听一下", PAUSE), ("停", PAUSE), ("请停一下", PAUSE), ("暂停", PAUSE), ("等等", PAUSE),
    ("灯一下", PAUSE), ("停止", PAUSE), ("先停一下吧", PAUSE),
    ("继续", RESUME), ("好的继续吧", RESUME), ("接着做", RESUME),
    ("取消", STOP), ("不做了", STOP), ("停止任务", STOP),
    ("STOP", PAUSE), ("Stop for a moment.", PAUSE), ("wait", PAUSE), ("hold on", PAUSE), ("okay, pause", PAUSE),
    ("go on", RESUME), ("Continue.", RESUME), ("STOP THE TASK", STOP), ("STOP THE TAS", STOP), ("cancel", STOP),
    # going on and cancelling are never matched by sound: a misheard one is no command
    ("记许", None), ("继序", None), ("去消", None), ("continual", None),
    # a command inside a longer sentence is no command
    ("停车场在哪里", None), ("等一下换成第二个", None), ("继续往下滚动然后点下一页", None), ("帮我取消那封邮件的订阅", None),
    ("暂停按钮在哪里", None), ("Pause the video on YouTube.", None), ("Continue reading the article.", None),
    ("Stop by the store and buy some milk.", None), ("Cancel my newsletter subscription.", None),
    ("轻一点", None), ("嗯", None), ("", None), ("OK", None), ("停 the video", None),
])
def test_command_of(heard, command):
    assert command_of(heard) == command


@pytest.mark.parametrize("heard, maybe", [
    ("", True), ("轻一点", True), ("听一下", True), ("等一下换成第二个", True), ("停车场在哪里", True),
    ("stop, I mean the other one", True), ("OK", True), ("评了一下", True), ("顶一下", True),
    # Being short is no hold (audit V6, 2026-12-21): only a holding word's sound or a near miss of one.
    ("DON DON", True), ("嗯", False), ("打开设置", False), ("算九加一", False), ("保存", False), ("谢谢你", False),
    ("打开设置把亮度调低一点", False), ("Open the calculator and work out twelve times seven", False),
    ("Actually use my work email address instead", False),
])
def test_sounds_like_a_hold(heard, maybe):
    assert sounds_like_a_hold(heard) is maybe


# A short question is no misheard holding word: "做到哪了？" (4 characters) kept a task paused until "continue"
# (package H, 2026-12-21). A short sentence with a holding sound in it still holds, question or not.
@pytest.mark.parametrize("heard", ["做到哪了？", "做到哪了", "好了吗", "在干嘛呢", "几点了", "什么情况", "怎么样了",
                                   "how far along"])
def test_a_short_question_is_no_hold(heard):
    assert sounds_like_a_hold(heard) is False


# One hold rule (v6.2, after #266): a holding sound, a near miss of one, or nothing heard holds; shortness alone does not.
@pytest.mark.parametrize("heard", ["停", "等等", "等一下", "停一下", "暂停", "wait", "stop", "hold on", "停吗？", "等？",
                                   "等吗？", "wait?", "stop now?", "评了一下", "停车场在哪里",
                                   # near misses of holding words (#266 review): "wait" as "what", "停停" as "done done"
                                   "what", "when", "what now", "hey what", "done done", "DONE DONE", "done"])
def test_a_short_hold_still_holds(heard):
    assert sounds_like_a_hold(heard) is True


# Short, but no holding sound and no near miss of one: let go (v6.2: "嗯" lets go; a refused command stays refused).
@pytest.mark.parametrize("heard", ["嗯", "嗯？", "等多少", "is it", "did it", "have a", "Done yet?",
                                   "What's happening?", "么", "呢", "吗", "嘛", "那么", "什么", "你呢", "是吗", "对吗"])
def test_a_short_sentence_alone_does_not_hold(heard):
    assert sounds_like_a_hold(heard) is False


class FakeSpotter:
    """Says what a test wants heard: ``text`` grows as audio comes, ``final`` at the end."""

    def __init__(self, final="", partial=None, fails=False):
        self.final, self.partial, self.fails = final, partial if partial is not None else final, fails
        self.begun = self.fed = 0

    def begin(self):
        self.begun += 1

    def accept(self, pcm):
        if self.fails:
            raise RuntimeError("broken")
        self.fed += len(pcm)
        return self.partial

    def finish(self):
        return self.final


async def spoken(app, pieces=2):
    await app.live.speech_start()
    for _ in range(pieces):
        await app.live.audio(b"\1" * 640)
    await app.live.speech_end()


def to_model(app):
    return [s for s in app.backend.sent if s[0] in ("speech_start", "audio", "speech_end")] if app.backends else []


async def test_a_short_stop_is_done_here_and_no_model_hears_it():
    app = App(spotter=FakeSpotter("听一下"))
    await app.voice_on()
    await app.start()
    await spoken(app)
    assert app.session._arbiter.holder == "voice"  # the spoken pause, not the speaking hold
    assert to_model(app) == []
    assert app.of("voice_intent")[-1].fields == {"intent": PAUSE, "text": "", "heard": "听一下", "done": True, "note": ""}
    await asyncio.sleep(0.01)
    assert app.session._arbiter.paused
    await app.session.close()


async def test_a_short_go_on_after_a_voice_pause_is_done_here():
    # B1 on Linux, 2026-12-21: left to the model, "好了，继续吧" got a spoken answer and no resume (300 s held).
    app = App(spotter=FakeSpotter("停一下"))
    await app.voice_on()
    await app.start()
    await spoken(app)
    app.live._spotter.final = app.live._spotter.partial = "好的继续吧"
    await spoken(app)
    assert not app.session._arbiter.paused  # the user's exact words decided it, no model asked
    assert to_model(app) == []
    await app.session.close()


async def test_a_go_on_while_only_speaking_holds_lets_go_here_and_never_reaches_the_model():
    # v7 Gemini run (2026-12-21): "继续" under the speaking hold was no resume, went to the model, got no reply and
    # left the task fully paused. It is over here: the soft hold lets go, nothing is sent.
    app = App(spotter=FakeSpotter("继续"))
    await app.voice_on()
    await app.start()
    await spoken(app)
    assert ("speech_end",) not in to_model(app)
    assert app.session._running() and not app.session._arbiter.paused
    await app.session.close()


@pytest.mark.parametrize("said", ["嗯", "嗯嗯", "好的", "哦哦"])  # backchannels (voice_overlap._ACK; "我知道了" has 知 for 止: held); a bare "好" is no backchannel (a yes)
async def test_a_backchannel_while_only_speaking_holds_lets_go_here(said):
    # v7 Gemini run: "嗯" handed over held the task until the model's reply, which another sentence then spoke over.
    app = App(spotter=FakeSpotter(said))
    await app.voice_on()
    await app.start()
    await spoken(app)
    assert ("speech_end",) not in to_model(app)
    assert app.session._running() and not app.session._arbiter.paused
    await app.session.close()


async def test_a_backchannel_with_a_holding_sound_still_holds():
    app = App(spotter=FakeSpotter("好的停"))
    await app.voice_on()
    await app.start()
    await spoken(app)
    await asyncio.sleep(0.01)
    assert app.session._arbiter.paused
    await app.session.close()


async def test_a_local_cancel_holds_at_once_and_the_cloud_transcript_stops_the_task():
    # A stop cannot be undone: this machine's recognizer alone only holds; the transcript of the same sentence stops.
    app = App(spotter=FakeSpotter("取消"))
    await app.voice_on()
    await app.start()
    await spoken(app)
    assert app.session._running() and app.session._arbiter.holder == "voice"  # held at once, not stopped
    assert ("speech_end",) in to_model(app)  # the sentence goes on to be confirmed
    await app.backend.says(LiveEvent("heard", text="取消"), LiveEvent("turn_done"))
    assert not app.session._running()
    await app.session.close()


async def test_a_local_cancel_the_transcript_does_not_confirm_leaves_the_task_held():
    app = App(spotter=FakeSpotter("取消"))
    await app.voice_on()
    await app.start()
    await spoken(app)
    await app.backend.says(LiveEvent("heard", text="轻一点"), LiveEvent("turn_done"))
    assert app.session._running() and app.session._arbiter.holder == "voice"  # held, not stopped
    await app.session.close()


async def test_a_local_cancel_with_no_transcript_stays_held():
    app = App(spotter=FakeSpotter("取消"))
    await app.voice_on()
    await app.start()
    await spoken(app)
    await app.backend.says(LiveEvent("turn_done"))
    assert app.session._running() and app.session._arbiter.holder == "voice"
    await app.session.close()


async def test_a_sentence_that_is_no_command_goes_to_the_model_from_its_first_piece():
    agent = Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW)
    app = App(agent, spotter=FakeSpotter("打开设置把亮度调低一点", partial="打开"))
    await app.voice_on()
    await app.start()
    await spoken(app, pieces=3)
    assert to_model(app) == [("speech_start",), ("audio", 640), ("audio", 640), ("audio", 640), ("speech_end",)]
    await app.backend.says(LiveEvent("heard", text="打开设置把亮度调低一点"), LiveEvent("turn_done"))
    # The ear made no call for it: not delivered, so the task stays paused (P0, 2026-12-21; it used to go on).
    assert app.session._arbiter.holder == "voice"
    await app.session.close()


async def test_a_long_sentence_is_handed_over_while_it_is_spoken():
    app = App(spotter=FakeSpotter("open the settings and turn the brightness down", partial="open the settings and turn"))
    await app.voice_on()
    await app.start()
    await app.live.speech_start()
    await app.live.audio(b"\1" * 640)
    assert to_model(app) == [("speech_start",), ("audio", 640)]  # five words: no command, no more waiting
    await app.live.audio(b"\1" * 640)
    assert to_model(app)[-1] == ("audio", 640) and len(to_model(app)) == 3
    await app.session.close()


async def test_a_missed_stop_keeps_the_task_paused_when_the_model_does_nothing():
    agent = Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW)
    app = App(agent, spotter=FakeSpotter("轻一点"))
    await app.voice_on()
    await app.start()
    await spoken(app)
    await app.backend.says(LiveEvent("heard", text="轻一点"), call("steer", text="轻一点"), LiveEvent("turn_done"))
    assert agent.steered == []
    assert app.of("voice_intent")[-2].fields["note"] == NOT_CAUGHT
    assert app.of("voice_intent")[-1].fields["note"] == HELD_NOT_CAUGHT
    assert app.session._arbiter.holder == "voice"
    await asyncio.sleep(0.01)
    assert app.session._arbiter.paused
    await app.session.close()


async def test_a_short_status_question_answered_aloud_keeps_the_task_paused_as_not_delivered():
    # "做到哪了？" is four characters: it kept the task "Paused by voice" until "continue" as not caught (package H,
    # 2026-12-21). The P0 rule (later that day, the user's decision): a question is answered and the task stays
    # paused until "continue", told as not delivered, not as a word not caught.
    agent = Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW)
    app = App(agent, spotter=FakeSpotter("做到哪了"))
    await app.voice_on()
    await app.start()
    await spoken(app)
    assert ("speech_end",) in to_model(app)
    await app.backend.says(LiveEvent("heard", text="做到哪了？"), LiveEvent("said", text="正在画矩形。"),
                           LiveEvent("turn_done"))
    assert app.session._arbiter.holder == "voice"
    assert not any(e.fields.get("note") == HELD_NOT_CAUGHT for e in app.of("voice_intent"))
    await app.session.close()


async def test_a_short_holding_question_still_keeps_the_task_paused():
    agent = Steerable([("Reading", "app.read()")] * 3, step_delay=SLOW)
    app = App(agent, spotter=FakeSpotter("等吗"))
    await app.voice_on()
    await app.start()
    await spoken(app)
    await app.backend.says(LiveEvent("heard", text="等吗？"), LiveEvent("said", text="好的。"), LiveEvent("turn_done"))
    assert app.session._arbiter.holder == "voice"
    await app.session.close()


async def test_a_missed_stop_keeps_the_task_paused_when_no_reply_comes():
    app = App(spotter=FakeSpotter("嗯哼"))  # no backchannel: "嗯" alone lets go here
    app.session.live._reply_timeout_s = 0.01
    await app.voice_on()
    await app.start()
    await spoken(app)
    await asyncio.sleep(0.05)
    assert app.session._arbiter.holder == "voice"
    await app.session.close()


async def test_a_missed_stop_that_the_model_heard_right_is_paused_by_the_model():
    app = App(spotter=FakeSpotter("挺一点"))
    await app.voice_on()
    await app.start()
    await spoken(app)
    await app.backend.says(LiveEvent("heard", text="停一下"), call("pause"), LiveEvent("turn_done"))
    assert app.session._arbiter.holder == "voice"
    await app.session.close()


async def test_a_broken_spotter_sends_nothing_of_the_sentence_to_the_model():
    # It may have been "停": a short command never leaves the computer, also when the recognizer fails on it
    # (external review, 2026-12-19); test_live_voice_review.py checks the task stays paused.
    app = App(spotter=FakeSpotter("停一下", fails=True))
    await app.voice_on()
    await app.start()
    await spoken(app)
    assert to_model(app) == []
    await app.session.close()


async def test_without_a_spotter_every_sentence_goes_to_the_model_as_before():
    app = App()
    await app.voice_on()
    await app.start()
    await spoken(app)
    assert to_model(app) == [("speech_start",), ("audio", 640), ("audio", 640), ("speech_end",)]
    await app.session.close()


async def test_a_spoken_go_on_never_ends_a_pause_your_hands_or_the_button_made():
    from openskydive_bridge.arbiter import pause_button

    app = App(spotter=FakeSpotter("继续"))
    await app.voice_on()
    await app.start()
    app.session._arbiter.signal(pause_button("Paused"))
    await spoken(app)
    await app.backend.says(LiveEvent("heard", text="继续"), call("resume"), LiveEvent("turn_done"))
    assert app.session._arbiter.paused
    assert app.of("voice_intent")[-1].fields["done"] is False
    await app.session.close()


async def test_a_command_told_here_is_not_in_what_a_later_connection_is_told():
    app = App(spotter=FakeSpotter("停一下"))
    await app.voice_on()
    await app.start()
    await spoken(app)
    assert "停一下" not in app.live._summary()
    await app.session.close()


@pytest.mark.parametrize("said", ["点一下", "看一下", "保存一下", "刷新一下", "确认一下", "截图一下", "确定", "清空", "静音",
                                  "定位", "明天", "设定", "保存", "撤销", "save it", "下一步"])
def test_a_real_short_command_is_no_near_miss_of_a_hold(said):
    assert not near_a_hold(said) and not sounds_like_a_hold(said)


@pytest.mark.parametrize("said", ["轻一点", "评了一下", "挺一点", "听一下", "等一些", "顶一下", "DON DON", "别弄", "贝动",
                                  "少能", "招等", "慢走", "忙着", "赞成", "weight", "paws", "ting ting"])
def test_a_near_miss_of_a_hold_is_one(said):
    assert near_a_hold(said)


# Real commands of two to four characters run: a near miss needs the whole utterance to sound like a hold phrase, not
# one rhyming syllable and a shared "一下" ("登录一下", "订机票" were refused, 2026-12-21). (A sentence with "听" or "停"
# in it may still keep a turn that did nothing held, ``sounds_like_a_hold``; it is not refused as a command.)
@pytest.mark.parametrize("said", "登录一下 评论一下 登记一下 订机票 点一下 看一下 保存一下 刷新一下 确认一下 截图一下 确定 清空 静音 "
                                 "定位 明天 设定 星期一 清理 打开 关闭 登录 评论 搜索 复制 粘贴 下载 上传 发送 退出 重启 截图 播放 "
                                 "订票 听歌 开灯 关灯 刷新 返回 放大 缩小 运行 提交 新建文件 打开微信 登录邮箱 订个机票 评论一条 "
                                 "听一首歌 请打开 定闹钟 听音乐 打印 静音一下 清空一下 登记 评分 订餐 停车场 平铺 应用 精简".split())
def test_a_real_command_is_no_near_miss(said):
    assert not near_a_hold(said)


@pytest.mark.parametrize("said", "轻一点 评了一下 挺一点 听一下 等一些 顶一下 定一下 别弄 贝动 少能 招等 慢走 忙着 赞成 停 等吗 停吗 等等 "
                                 "命令".split() + ["DON DON", "ting ting", "weight", "paws", "what", "done"])
def test_a_near_miss_holds(said):
    assert near_a_hold(said)
