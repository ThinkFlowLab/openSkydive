"""A step's card and a request read back wait at the same time: a yes that may be for either allows neither, and the user is told
which two they are. A request that is given up is always told. Made-up sentences and a scripted voice."""
import asyncio

import pytest

from openskydive_bridge.live_port import LiveEvent

from .test_live_voice import App, Steerable, ear
from .test_live_voice_answer import SEND, FakeQwen, Overlay, until
from .test_local_words import FakeSpotter
from .test_voice_whole_transcript import LOUD

HERE, PAY, EN_HERE, EN_PAY = "给小王转五百", "给小王转5000", "WIRE ANNA FIVE HUNDRED", "Wire Anna 5000"
BUTTON = pytest.mark.parametrize("button", [True, False], ids=["button", "plain"])


async def says(app, here, cloud, kind="request", seconds=1.0, **more):
    app.live._spotter = FakeSpotter(here)
    await app.live.speech_start()
    for frame in range(1, round(seconds * 50) + 1):
        await app.live.audio(LOUD, speech_s=frame / 50)
    await app.live.speech_end()
    await app.backend.says(LiveEvent("heard", text=cloud), *([ear(kind, cloud, **more)] if kind else []), LiveEvent("turn_done"))


async def two(button, here=HERE, cloud=PAY, by_voice=True, grave=False, steps=(SEND,)):
    """A card on the screen, and a payment read back while it is open."""
    app = App(Steerable(list(steps), step_delay=0.01 if len(steps) == 1 else 30), backend=FakeQwen, spotter=FakeSpotter(""))
    app.live.providers = {"qwen": app.live._factory}
    app.overlay = Overlay(app)
    await app.send("set_live_voice", on=True, voice_provider="qwen", **({"voice_answers": True} if by_voice else {}),
                   **({"ui": ["voice_number"]} if button else {}))
    await app.live._loading
    await app.start()
    await until(app, "confirm")
    app.session._asked_grave = grave
    await says(app, here, cloud, grave=True)
    assert app.live._unchecked is not None and app.session._confirmations.waiting
    return app


def alerts(app):
    return [e.fields["text"] for e in app.of("voice_alert")]


def went_on(app):
    return [e.fields["allow"] for e in app.of("voice_answer")], [e.fields["text"] for e in app.of("voice_request")
            + app.of("voice_steer")], app.live._queued


YES = [("好的", "answer"), ("嗯", "answer"), ("ok", "answer"), ("好", "answer"), ("可以", "answer"), ("对", "answer"), ("同意", "answer"),
       ("yes", "answer"), ("好的", "ack"), ("对", "ack"), ("yes", "ack"), ("对", None)]


@BUTTON
@pytest.mark.parametrize("by_voice", [True, False])
@pytest.mark.parametrize("grave", [True, False])
@pytest.mark.parametrize("words, kind", YES)
async def test_a_yes_that_may_be_for_either_allows_neither(button, by_voice, grave, words, kind):
    app = await two(button, by_voice=by_voice, grave=grave)
    before = len(alerts(app))
    for _ in range(2):  # nor said again
        await says(app, words, words, kind, **({"answer": "allow"} if kind == "answer" else {}))
    assert went_on(app) == ([], [], [])
    assert app.live._unchecked is not None and app.session._confirmations.waiting
    assert len(alerts(app)) == before + 2 and PAY in alerts(app)[-1]
    await app.session.close()


@BUTTON
async def test_the_bar_says_which_two_wait_in_the_language_of_the_request(button):
    for here, pay, yes in ((HERE, PAY, "好的"), (EN_HERE, EN_PAY, "ok")):
        app = await two(button, here, pay)
        await says(app, yes, yes, "answer", answer="allow")
        assert alerts(app)[-1].code == "voiceSaid.twoQuestions" and pay in alerts(app)[-1]
        assert ("屏幕" in alerts(app)[-1]) == (pay == PAY)
        await app.session.close()


@BUTTON
@pytest.mark.parametrize("words", ["不要", "no"])
async def test_a_no_with_both_open_allows_neither_and_tells(button, words):
    app = await two(button)
    await says(app, words, words, "answer", answer="deny")
    allowed, sent, queued = went_on(app)
    assert True not in allowed and sent == queued == [] and app.live._unchecked is None
    assert PAY in alerts(app)[-1]
    await app.session.close()


@BUTTON
async def test_once_the_payment_is_out_of_the_way_a_yes_answers_the_card_again(button):
    app = await two(button)
    app.live._close_number(tell=False)
    app.live._yes_over = range(0)
    await says(app, "好的", "好的", "answer", answer="allow")
    assert went_on(app)[0] == [True]
    await app.session.close()


async def test_once_the_card_is_answered_a_yes_sends_the_payment_where_no_button_can():
    app = await two(False, steps=(SEND, ("Reading", "app.read()")))
    await says(app, "好的", "好的", "answer", answer="allow")
    await app.send("answer", task="t1", id="c1", allow=False)
    await asyncio.sleep(0.02)
    await says(app, "对", "对", "ack")
    assert went_on(app)[0] == [] and went_on(app)[2] == [PAY]
    await app.session.close()


# --- a request given up is always told ------------------------------------------------------------------------------------
async def running(button):
    app = App(Steerable([("Reading", "app.read()")] * 3, step_delay=30), spotter=FakeSpotter(""))
    await app.voice_on(**({"ui": ["voice_number"]} if button else {}))
    await app.start()
    await says(app, HERE, PAY, "change", grave=True)
    assert app.live._unchecked is not None
    return app


@BUTTON
@pytest.mark.parametrize("seconds", [0.4, 1.0])
@pytest.mark.parametrize("kind, more", [("cancel_queued", {}), ("answer", {"answer": "deny"}), ("chat", {}), ("unclear", {}), ("question", {}),
                                        ("ack", {}), (None, {}), ("stop", {}), ("pause", {}), ("change", {}), ("request", {})])
async def test_a_payment_that_is_given_up_is_always_told(button, seconds, kind, more):
    app = await running(button)
    before = len(alerts(app))
    await says(app, "错了", "错了", kind, seconds, **more)
    await asyncio.sleep(0)
    assert app.live._unchecked is not None or any(PAY in text for text in alerts(app)[before:]), alerts(app)
    assert app.session._agent.steered == []
    await app.session.close()
