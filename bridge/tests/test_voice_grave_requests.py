"""Which spoken numbers are asked about: where this computer and the cloud heard another number in a request that may pay, send
or delete. The ear says of each sentence whether it may (``grave``); without its word it may. In any other request the
cloud's words count, and nothing is asked. Made-up sentences and a scripted voice."""
import asyncio

import pytest

from openskydive_bridge.live_qwen import TaskRules
from openskydive_bridge.live_voice import NUMBERS_EN, NUMBERS_ZH, _Number
from openskydive_bridge.request_language import LATIN, language_of
from openskydive_bridge.voice_numbers import ask_whole

from .test_live_voice import SLOW, App, FakeBackend, LiveEvent, Steerable, ear
from .test_local_words import FakeSpotter
from .test_voice_queue_order import OneByOne, until
from .test_voice_whole_transcript import LOUD

# (what this computer heard, what the cloud heard): each pays, sends or deletes, and no list of words has them all.
OTHER_NUMBER = [
    ("给小王转五百", "给小王转5000"), ("微信给小王发五百", "微信给小王发5000"), ("充值五十", "充值500"),
    ("删除最后十四封邮件", "删除最后40封邮件"), ("发五十的红包", "发15的红包"), ("还款五百", "还款5000"),
    ("打赏主播五十", "打赏主播500"), ("买两张票", "买12张票"), ("买五百股", "买5000股"), ("退款五十", "退款500"),
    ("验证码四二四二", "验证码4224"),
    ("SEND ANNA FIVE HUNDRED", "Send Anna 5000"), ("WIRE ANNA FIVE HUNDRED", "Wire Anna 5000"), ("DONATE FIFTY", "Donate 500"),
    ("TIP THE DRIVER FIFTEEN", "Tip the driver 50"), ("REFUND FIFTY", "Refund 500"), ("BUY TWO TICKETS", "Buy 12 tickets"),
    ("DELETE THE LAST FOURTEEN MAILS", "Delete the last 40 mails"), ("THE CODE IS FOUR TWO FOUR TWO", "The code is 4224")]
# Nothing of this pays, sends or deletes. This computer left out a syllable or took one for another.
HARMLESS = [
    ("计算一五七乘二八", "计算157×283"), ("先等等计算一五七乘二八", "先等等，计算157×283"), ("换一个计算一五七乘六九", "换一个，计算157×692"),
    ("计算七十三点七十", "计算73减70"), ("输入一", "输入7"), ("音量调到十四", "音量调到40"),
    ("ADD ONE FIFTY SEVEN AND TWENTY EIGHT", "Add 157 and 283"), ("SET THE VOLUME TO THIRTY", "Set the volume to 13")]
GRAVE = [{"grave": True}, {}, {"grave": None}, {"grave": "no"}]


class Talk:
    def __init__(self, spotter):
        self.app = App(Steerable([("Reading", "app.read()")] * 40, step_delay=SLOW), spotter=spotter)
        self.spotter = spotter

    async def says(self, here, cloud, kind="request", **more):
        self.spotter.final = self.spotter.partial = here
        await self.app.speak()
        await self.app.backend.says(LiveEvent("heard", text=cloud), ear(kind, cloud, **more), LiveEvent("turn_done"))

    async def runs(self, text):
        """The page starts the task: typed, or as voice asked."""
        await self.app.send("start", task="t1", text=text, mode="act")

    def sent(self):
        return [e.fields["text"] for e in self.app.of("voice_request") + self.app.of("voice_steer")]

    def alerts(self):
        return [e.fields["text"] for e in self.app.of("voice_alert")]


@pytest.fixture
async def talk():
    talk = Talk(FakeSpotter(""))
    await talk.app.voice_on()
    yield talk
    await talk.app.session.close()


@pytest.mark.parametrize("more", GRAVE)
@pytest.mark.parametrize("here, cloud", OTHER_NUMBER)
async def test_another_number_in_a_request_that_may_do_harm_is_asked_about_once(talk, here, cloud, more):
    await talk.says(here, cloud, **more)
    assert talk.sent() == [] and talk.alerts() == [ask_whole(cloud, cloud > "\u3400")]
    yes = "同意" if "\u3400" <= cloud[0] <= "\u9fff" else "yes"
    await talk.says(yes, yes, "ack")
    assert talk.sent() == [cloud] and len(talk.alerts()) == 1


# --- what is said to the question instead of a yes ---------------------------------------------------------------------
ZH, EN = ("给小王转五百", "给小王转5000"), ("WIRE ANNA FIVE HUNDRED", "Wire Anna 5000")
CORRECTIONS = [  # (what was asked about, what is said to it). No figure is put in the place of another: both go on as said.
    (ZH, "50"), (ZH, "不是，500"), (ZH, "改成500"), (ZH, "改成6万"), (ZH, "再加500"), (ZH, "给小李转500"), (ZH, "尾号4224"), (ZH, "改成5块"),
    (("给小王转一万", "给小王转1.5万"), "改成500"), (("十二月三十号给小王转五百", "12月30号给小王转5000"), "改成500"),
    (("给尾号四二二四转五百", "给尾号4224转5000"), "改成500"),
    (EN, "50"), (EN, "No, 500"), (EN, "Make it 500"), (EN, "Add 500 more"), (EN, "The card ending in 4224"),
    (("WIRE ANNA FIFTEEN", "Wire Anna 50k"), "Make it 5000"), (("WIRE ANNA FIVE HUNDRED ON MAY THIRD", "Wire Anna 5000 on May 3"), "Make it 500")]
AGAIN = [(ZH, "给小王转500"), (ZH, "帮我给小王转5000"), (ZH, "转小王500"), (EN, "Wire Anna 500"), (EN, "Please wire 5000 to Anna")]
OTHER = [  # nothing of it pays
    (ZH, "计算157×283", "request"), (ZH, "音量调到30", "request"), (EN, "Add 157 and 283", "request"), (EN, "Set the volume to 30", "request"),
    (ZH, "打开计算器", "request"), (EN, "Open the calculator", "request")]
TASK = "写一份报告"


class Asked(Talk):
    """A payment that was read back and has no yes, on a page with the buttons or without, with a task that runs or none."""

    def __init__(self, button, running):
        super().__init__(FakeSpotter(""))
        self.button, self.running = button, running

    async def begins(self, here, cloud):
        await self.app.voice_on(**({"ui": ["voice_number"]} if self.button else {}))
        if self.running:
            await self.says(TASK, TASK, grave=False)
            await self.runs(TASK)
        await self.says(here, cloud, "change" if self.running else "request", grave=True)
        assert self.paid() == [] and self.question() == ask_whole(cloud, "转" in cloud)

    async def says(self, here, cloud, kind="request", **more):
        self.spotter.final = self.spotter.partial = here
        await self.app.live.speech_start()
        long = len(cloud) * (0.2 if cloud > "\u3400" else 0.08)
        for frame in range(1, round(max(long, 0.4) * 50) + 1):
            await self.app.live.audio(LOUD, speech_s=frame / 50)
        await self.app.live.speech_end()
        calls = [ear(kind, cloud, **more)] if kind is not None else []
        await self.app.backend.says(LiveEvent("heard", text=cloud), *calls, LiveEvent("turn_done"))

    def paid(self):
        """All that went on, and what waits in the queue, but for the task that ran before."""
        out = self.sent() + self.app.live._queued + [words for _, _, words, _ in self.app.live._deferred]
        out += self.app.session._agent.steered
        return sorted({words for words in out if words != TASK})

    def all_sent(self):
        """Every request and change that went to the page, each time that it went, but for the task that ran before."""
        return [words for words in self.sent() + self.app.live._queued if words != TASK]

    def question(self):
        return self.app.of("voice_number")[-1].fields["question"] if self.button else self.alerts()[-1]


@pytest.fixture(params=[(button, running) for button in (True, False) for running in (True, False)],
                ids=["button-task", "button-idle", "plain-task", "plain-idle"])
async def asked(request):
    asked = Asked(*request.param)
    yield asked
    await asked.app.session.close()


def both(*said):
    """The user's own words in the order said, as they are asked about and handed on."""
    return ("，" if "转" in said[0] else ", ").join(said)


@pytest.mark.parametrize("grave", [True, False, None])
@pytest.mark.parametrize("first, said", CORRECTIONS)
async def test_a_correction_is_asked_about_with_the_first_words_and_goes_once_after_a_yes(asked, first, said, grave):
    zh, words = "转" in first[1], both(first[1], said)
    await asked.begins(*first)
    await asked.says("", said, "change", grave=grave)
    assert asked.paid() == [] and asked.question() == (f"“{words}”，对吗？" if zh else f"“{words}”. Is that right?")
    for yes in ("对", "同意") if zh else ("That's right", "yes"):  # the second one finds nothing to send
        await asked.says(yes, yes, "ack")
    assert len(asked.all_sent()) == 1 and words in asked.all_sent()[0]
    assert ("只做一次" if zh else "do it once") in asked.all_sent()[0]


@pytest.mark.parametrize("grave", [True, False])
@pytest.mark.parametrize("first, said", CORRECTIONS)
async def test_a_correction_with_no_yes_pays_nothing(asked, first, said, grave):
    await asked.begins(*first)
    await asked.says("", said, "change", grave=grave)
    await asked.says("不要", "不要", "unclear")
    for yes in ("同意", "yes"):
        await asked.says(yes, yes, "ack")
    assert asked.all_sent() == []


@pytest.mark.parametrize("first, said", [(ZH, "500"), (ZH, "不是，500"), (EN, "500"), (EN, "No, 500")])
async def test_a_bare_number_is_a_correction_also_where_the_ear_calls_it_a_request(asked, first, said):
    await asked.begins(*first)
    await asked.says("", said, "request", grave=False)
    assert asked.all_sent() == [] and both(first[1], said) in asked.question()


@pytest.mark.parametrize("first, said", [(ZH, ("改成500", "改成6万")), (EN, ("Make it 500", "No, 60"))])
async def test_two_corrections_are_all_said_back_in_order(asked, first, said):
    await asked.begins(*first)
    for words in said:
        await asked.says("", words, "change", grave=False)
    assert asked.all_sent() == [] and both(first[1], *said) in asked.question()
    await asked.says("对", "对", "ack")
    assert len(asked.all_sent()) == 1 and both(first[1], *said) in asked.all_sent()[0]


# A third correction, and a change with nothing new in it, end the question. No list of words tells the second kind: it says no number.
@pytest.mark.parametrize("first, said", [
    (ZH, ("改成500", "改成600", "改成700")), (EN, ("Make it 500", "Make it 600", "Make it 700")), (ZH, ("错了",)), (ZH, ("不对",)), (ZH, ("先别转了",)),
    (ZH, ("不是小王",)), (ZH, ("改成500", "错了")), (EN, ("That's wrong",)), (EN, ("Not her",)), (EN, ("Make it 500", "No, that's not it"))])
async def test_what_cannot_be_put_together_sends_nothing_and_asks_for_the_whole_request(asked, first, said):
    await asked.begins(*first)
    for words in said:
        await asked.says("", words, "change", grave=False)
    waits = asked.app.live._unchecked
    if waits is not None:  # so short that it may be a hum: the button alone answers now
        assert waits.by_button
    else:
        told = asked.alerts()[-1]
        assert ("没有发送" if "转" in first[1] else "Not sent") in told and first[1] in told
    for yes in ("对", "同意", "yes"):
        await asked.says(yes, yes, "ack")
    assert asked.all_sent() == []


@pytest.mark.parametrize("first, said", AGAIN)
async def test_the_whole_request_said_again_is_asked_about_alone_and_goes_once(asked, first, said):
    await asked.begins(*first)
    await asked.says("", said, "request", grave=False)
    assert asked.all_sent() == [] and asked.question() == ask_whole(said, said > "\u3400")
    assert not asked.button or first[1] in asked.alerts()[-1]
    for yes in ("对", "yes"):
        await asked.says(yes, yes, "ack")
    assert len(asked.all_sent()) == 1 and asked.all_sent()[0].endswith(said)


async def test_the_buttons_answer_a_correction_too():
    for press, sent in ((True, 1), (False, 0)):
        asked = Asked(True, False)
        await asked.begins(*ZH)
        await asked.says("", "改成500", "change", grave=False)
        shown = asked.app.of("voice_number")[-1].fields["id"]
        for _ in range(2):  # a second press finds nothing
            await asked.app.send("voice_number_answer", id=shown, yes=press)
            await asyncio.sleep(0.02)
        assert len(asked.all_sent()) == sent
        await asked.app.session.close()


@pytest.mark.parametrize("first, said, kind", OTHER)
async def test_another_request_goes_alone_and_the_payment_is_over(asked, first, said, kind):
    await asked.begins(*first)
    await asked.says("", said, kind, grave=False)
    assert asked.paid() == [said] and first[1] in asked.alerts()[-1]
    await asked.says("同意", "同意", "ack")
    assert asked.paid() == [said]


@pytest.mark.parametrize("said, grave", [("第二段加粗20号字", False), ("音量调到30", True), ("Make the title 20 points", True)])
async def test_a_request_for_something_else_never_takes_the_payment_with_it(said, grave):
    asked = Asked(True, True)
    await asked.begins(*ZH)
    await asked.says("", said, "request", grave=grave)
    if grave:
        assert asked.paid() == [] and asked.question() == ask_whole(said, said > "\u3400")
        await asked.says("对", "对", "ack")
    assert [words.endswith(said) for words in asked.paid()] == [True] and "5000" not in asked.paid()[0]
    await asked.app.session.close()


@pytest.mark.parametrize("yes", ["对", "是的", "对的", "没错", "correct", "Right.", "that's right", "同意"])
@pytest.mark.parametrize("kind", ["ack", "answer", "unclear", "chat", "request"])
async def test_right_is_a_yes_to_is_that_right(asked, yes, kind):
    await asked.begins(*ZH)
    await asked.says(yes, yes, kind)
    assert [words.endswith(ZH[1]) for words in asked.paid()] == [True]


@pytest.mark.parametrize("said", ["错了", "先别转了", "不是小王", "等会儿再说", "嗯", "那个那个", "五千对吗", "对吗", "Is that right.", "That is not him", "Hang on a moment",
                                  "continue", "what is the weather"])
@pytest.mark.parametrize("kind", ["ack", "unclear", "answer", "chat", "question", None])
async def test_after_any_words_that_are_no_yes_only_the_button_answers(asked, said, kind):
    await asked.begins(*ZH)
    await asked.says(said, said, kind)
    assert asked.paid() == []
    for yes in ("对", "同意", "yes"):
        await asked.says(yes, yes, "ack")
    assert asked.paid() == []


@pytest.mark.parametrize("first, again", [
    (ZH, "给小王转5000"), (ZH, "帮我给小王转5000"), (ZH, "转小王5000"), (ZH, "给小王转500"), (EN, "Wire Anna 5000"), (EN, "Please wire 5000 to Anna"),
    (EN, "Wire Anna 500")])
@pytest.mark.parametrize("no", [False, True])
async def test_a_request_once_judged_harmful_stays_so_when_it_is_said_again(asked, first, again, no):
    await asked.begins(*first)
    if no:
        await asked.says("不要", "不要", "answer", answer="deny")
    # Said once more after a no, it is asked about as the first time: where the two hearings differ.
    await asked.says(again.replace("5000", "700").replace("500", "700") if no else "", again, grave=False)
    assert asked.paid() == [] and asked.question() == ask_whole(again, again > "\u3400")


async def test_muted_since_and_with_no_button_a_correction_is_refused():
    asked = Asked(False, False)
    await asked.begins(*ZH)
    asked.app.live.sound = False
    await asked.says("", "不是，500", grave=True)
    assert asked.paid() == []
    await asked.app.session.close()


async def test_a_no_sends_nothing(talk):
    await talk.says("给小王转五百", "给小王转5000", grave=True)
    await talk.says("不要", "不要", "unclear")
    assert talk.sent() == []


@pytest.mark.parametrize("here, cloud", HARMLESS)
async def test_a_harmless_request_starts_with_the_cloud_s_number_and_no_question(talk, here, cloud):
    await talk.says(here, cloud, grave=False)
    assert talk.sent() == [cloud] and talk.alerts() == []


@pytest.mark.parametrize("here, cloud", [("转账五百", "转账5000"), ("PAY ANNA FIVE HUNDRED", "Pay Anna 5000"), ("CARD FOUR TWO FOUR TWO", "Card 4224")])
async def test_the_ear_alone_cannot_call_a_payment_harmless(talk, here, cloud):
    await talk.says(here, cloud, grave=False)
    assert talk.sent() == [] and talk.alerts() == [ask_whole(cloud, cloud > "\u3400")]


@pytest.mark.parametrize("task, here, cloud", [("给小王转300", "改成五百", "改成5000"), ("Wire 300 to Anna", "MAKE IT FIVE HUNDRED", "Make it 5000")])
async def test_a_change_to_a_typed_task_is_asked_about(talk, task, here, cloud):
    # The ear never heard the typed words, so that it calls the change harmless says nothing of the task.
    await talk.runs(task)
    await talk.says(here, cloud, "change", grave=False)
    assert talk.sent() == [] and talk.alerts() == [ask_whole(cloud, cloud > "\u3400")] and talk.app.session._arbiter.paused


@pytest.mark.parametrize("task, change, here, cloud", [
    ("打开网银", "转账300给小王", "改成五百", "改成5000"), ("Open the bank", "Wire 300 to Anna", "MAKE IT FIVE HUNDRED", "Make it 5000")])
@pytest.mark.parametrize("typed", [False, True])
async def test_a_change_after_a_change_that_pays_is_asked_about(talk, task, change, here, cloud, typed):
    await talk.says(task, task, grave=False)
    await talk.runs(task)
    if typed:
        await talk.app.send("follow_up", task="t1", text=change, steer=True)
    else:
        await talk.says(change, change, "change", grave=True)
        await talk.app.send("follow_up", task="t1", text=change, steer=True)
    before = talk.sent()
    await talk.says(here, cloud, "change", grave=False)
    assert talk.sent() == before and talk.alerts()[-1] == ask_whole(cloud, cloud > "\u3400")


@pytest.mark.parametrize("vague, here, cloud", [("转账给小王", "数目是五百", "数目是5000"), ("给他转过去", "给小王五百", "给小王5000"),
                                                ("Wire it to her", "SEND ANNA FIVE HUNDRED", "Send Anna 5000")])
async def test_the_answer_to_which_one_is_asked_about(talk, vague, here, cloud):
    await talk.says(vague, vague, grave=True, needs_which=True)
    asked = len(talk.alerts())
    await talk.says(here, cloud, grave=False)
    assert talk.sent() == [] and len(talk.alerts()) == asked + 1 and cloud in talk.alerts()[-1] and vague in talk.alerts()[-1]


@pytest.mark.parametrize("here, cloud", HARMLESS)
async def test_a_change_to_a_harmless_spoken_task_goes_on_with_no_question(talk, here, cloud):
    await talk.says("打开计算器", "打开计算器", grave=False)
    await talk.runs("打开计算器")
    await talk.says(here, cloud, "change", grave=False)
    assert talk.sent() == ["打开计算器", cloud] and talk.alerts() == []


async def test_the_answer_to_which_one_of_a_harmless_request_starts(talk):
    await talk.says("算那个", "算那个", grave=False, needs_which=True)
    asked = len(talk.alerts())
    await talk.says("就是计算一五七乘二八", "就是计算157×283", grave=False)
    assert len(talk.sent()) == 1 and len(talk.alerts()) == asked


@pytest.mark.parametrize("words, zh", [("给小王转5000", True), ("Wire Anna 5000", False)])
async def test_muted_with_no_button_it_is_refused_and_not_passed_on(words, zh):
    talk = Talk(FakeSpotter(""))
    await talk.app.voice_on()
    talk.app.live.sound = False
    await talk.says("五百" if zh else "FIVE HUNDRED", words, grave=True)
    assert talk.sent() == [] and talk.alerts() == [NUMBERS_ZH if zh else NUMBERS_EN]
    await talk.app.session.close()


# --- what the ear is told while the question is open -------------------------------------------------------------------
@pytest.mark.parametrize("running", [True, False])
def test_the_ear_is_told_of_the_question_and_may_call_a_correction_a_change(running):
    waits = []
    rules = TaskRules()
    rules.bind_task_state(lambda: running)
    rules.bind_number(lambda: bool(waits))
    before, _ = rules._rules(rules._state())
    waits.append(True)
    told, _ = rules._rules(rules._state())
    kinds = [text.split("Kinds that apply now: ")[1].split(".")[0].split(", ") for text in (before, told)]
    assert ("change" in kinds[0]) == running and "change" in kinds[1]
    assert "answer" not in kinds[0] and "answer" in kinds[1]  # a no to it, with approving steps by voice off too
    assert "read a request back" in told and "read a request back" not in before


async def test_the_question_is_bound_to_the_ear_as_it_opens_and_ends():
    class Ear(FakeBackend):
        def bind_number(self, number):
            self.number = number

    app = App(spotter=FakeSpotter("给小王转五百"), backend=Ear)
    await app.voice_on()
    await app.speak()
    assert not app.backend.number()
    await app.backend.says(LiveEvent("heard", text="给小王转5000"), ear("request", "给小王转5000", grave=True), LiveEvent("turn_done"))
    assert app.backend.number()
    app.live._spotter.final = app.live._spotter.partial = "不要"
    await app.speak()
    await app.backend.says(LiveEvent("heard", text="不要"), LiveEvent("turn_done"))
    assert not app.backend.number()
    await app.session.close()


# --- a no to the question leaves the queue alone ----------------------------------------------------------------------
DENY = {"kind": "answer", "answer": "deny"}
NOES = [(ZH, "错了", DENY), (ZH, "不对，算了", DENY), (EN, "That's wrong", DENY), (EN, "Leave it", DENY),
        (ZH, "不要", {"kind": "cancel_queued"}), (EN, "No", {"kind": "cancel_queued"}), (ZH, "不要", {"kind": "chat"})]


async def queue_behind_a_task(button, approve_by_voice=True):
    """A task that runs, "open the calculator" behind it, and a payment read back."""
    talk = Asked(button, True)
    talk.app = App(OneByOne(), spotter=talk.spotter)
    talk.app.live.answers = approve_by_voice
    await talk.app.voice_on(**({"ui": ["voice_number"]} if button else {}))
    await talk.says(TASK, TASK, grave=False)
    await talk.runs(TASK)
    await talk.says("打开计算器", "打开计算器", grave=False)
    assert talk.app.live._queued == ["打开计算器"]
    return talk


@pytest.mark.parametrize("approve_by_voice", [True, False])
@pytest.mark.parametrize("button", [True, False])
@pytest.mark.parametrize("asked_about, said, call", NOES)
async def test_a_no_to_the_question_leaves_the_queue_alone(button, asked_about, said, call, approve_by_voice):
    talk = await queue_behind_a_task(button, approve_by_voice)
    await talk.says(*asked_about, "request", grave=True)
    assert talk.app.live._unchecked is not None
    await talk.says(said, said, **call)
    assert talk.app.live._unchecked is None and talk.app.live._queued == ["打开计算器"]
    assert asked_about[1] in talk.alerts()[-1] and talk.alerts()[-1].startswith(("没有发送", "Not sent"))
    await talk.says("继续", "继续", "resume")
    talk.app.session._agent.ends[0].set()  # the task ends: what waited begins, and the payment does not
    await until(lambda: talk.sent()[-1] == "打开计算器")
    assert talk.sent() == [TASK, "打开计算器"]
    await talk.app.session.close()


@pytest.mark.parametrize("button", [True, False])
@pytest.mark.parametrize("asked_about, said", [(ZH, "把排队的都取消"), (EN, "Cancel everything that is queued")])
async def test_taking_back_the_queue_in_so_many_words_still_empties_it(button, asked_about, said):
    talk = await queue_behind_a_task(button)
    await talk.says(*asked_about, "request", grave=True)
    await talk.says(said, said, "cancel_queued")
    assert talk.app.live._unchecked is None and talk.app.live._queued == [] and talk.sent() == [TASK]
    assert asked_about[1] in talk.alerts()[-1]
    await talk.app.session.close()


@pytest.mark.parametrize("button", [True, False])
@pytest.mark.parametrize("said", ["对", "没错"])
async def test_a_yes_called_an_answer_counts_with_approving_by_voice_off(button, said):
    talk = await queue_behind_a_task(button, approve_by_voice=False)
    await talk.says(*ZH, "request", grave=True)
    await talk.says(said, said, "answer", answer="allow")
    assert talk.app.live._queued == ["打开计算器", ZH[1]]
    await talk.app.session.close()


# --- the app's own note does not tell the language --------------------------------------------------------------------
@pytest.mark.parametrize("request_words, correction, language", [
    ("给小王转5000", "改成500", "Chinese"), ("Wire Anna 5000", "make it 500", LATIN),
    ("田中さんに5000円を送って", "やっぱり500円にして", "Japanese"), ("민수에게 5000원 보내 줘", "아니 500원으로 해 줘", "Korean")])
def test_the_language_of_a_correction_is_that_of_the_user_s_words(request_words, correction, language):
    task = _Number(1, 1, "start_task", f"{request_words}, {correction}", False, "", corrections=1).task
    assert request_words in task and correction in task and task != f"{request_words}, {correction}"
    assert language_of(task) == language_of(f"{request_words}, {correction}") == language
    assert ("这是同一件事" in task) == (language == "Chinese")
