"""Which spoken numbers are asked about: where this computer and the cloud heard another number in a request that may pay, send
or delete. The ear says of each sentence whether it may (``grave``); without its word it may. In any other request the
cloud's words count, and nothing is asked. Made-up sentences and a scripted voice."""
import pytest

from openskydive_bridge.live_voice import NUMBERS_EN, NUMBERS_ZH
from openskydive_bridge.voice_numbers import ask_whole

from .test_live_voice import SLOW, App, LiveEvent, Steerable, ear
from .test_local_words import FakeSpotter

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


@pytest.mark.parametrize("here, cloud, local, again, sent", [
    ("给小王转五百", "给小王转5000", "给小王转五百", "给小王转500", "给小王转500"),
    ("给小王转五百", "给小王转5000", "不是五百", "不是，500", "给小王转5000，不是，500"),
    ("WIRE ANNA FIVE HUNDRED", "Wire Anna 5000", "WIRE FIVE HUNDRED TO ANNA", "Wire 500 to Anna", "Wire 500 to Anna")])
async def test_the_whole_request_said_again_takes_the_place_of_the_first(talk, here, cloud, local, again, sent):
    await talk.says(here, cloud, grave=True)
    await talk.says(local, again, "change", grave=True)
    assert talk.sent() == [sent]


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
