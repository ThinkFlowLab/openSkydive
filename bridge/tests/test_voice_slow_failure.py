"""A sentence said while a slow connection fails, with the connection kept open as the app sets it (user feedback of
12-24, #556): it comes back at once, to be checked and sent. No network, model or sound."""

import asyncio

from .test_live_voice import App, FakeBackend
from .test_voice_line_drops import HeardHere, say, until

REQUEST = "打开计算器"


class FailsOnce(FakeBackend):
    """The first try fails when the test says so. Any later one gets no answer."""

    fail: asyncio.Event
    tries = 0

    async def open(self, instructions, tools, on_event):
        FailsOnce.tries += 1
        await (FailsOnce.fail if FailsOnce.tries == 1 else asyncio.Event()).wait()
        raise ConnectionError("TimeoutError")


async def connecting(*sentences):
    FailsOnce.fail, FailsOnce.tries = asyncio.Event(), 0
    app = App(backend=FailsOnce, spotter=HeardHere(*sentences))
    app.live.providers = {"qwen": app.live._factory}
    app.live.keep_open = frozenset({"qwen"})
    await app.voice_on(voice_provider="qwen")
    await until(lambda: app.backends)
    return app


def drafts(app):
    return [(e.fields["text"], e.fields["submit"]) for e in app.of("voice_request")]


async def test_the_failure_the_sentence_waited_for_gives_it_back_without_another_try():
    app = await connecting(REQUEST)
    await say(app)
    FailsOnce.fail.set()
    await until(lambda: app.of("live_voice")[-1].fields["reason"])
    await until(lambda: drafts(app), 0.3)  # the panel turns voice off 0.5 s after the failure (VOICE_DRAFT_MS)
    assert drafts(app) == [(REQUEST, False)]
    await app.session.close()


async def test_a_new_sentence_after_the_failure_tries_again():
    app = await connecting(REQUEST, REQUEST)
    await say(app)
    FailsOnce.fail.set()
    await until(lambda: drafts(app))
    tries = FailsOnce.tries
    await say(app)
    await until(lambda: FailsOnce.tries > tries, 0.3)
    await app.session.close()
