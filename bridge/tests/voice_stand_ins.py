"""An overlay for tests of cloud voice: it submits what voice asks for as a task, and says sentences piece by piece."""

import asyncio

from .test_live_voice import App, Steerable
from .test_local_words import FakeSpotter


class VoiceApp(App):
    """The overlay's side too: it submits a voice request as a start."""

    def __init__(self, spotter=None, agent=None, **options):
        super().__init__(agent or Steerable([("Reading", "app.read()")] * 3, step_delay=30),
                         spotter=spotter or FakeSpotter(""), **options)
        self.tasks = []
        emit = self.session._emit

        def relay(event):
            emit(event)
            if event.type == "voice_request" and event.fields["submit"]:
                self.tasks.append(asyncio.get_running_loop().create_task(
                    self.send("start", task=f"v{len(self.tasks)}", text=event.fields["text"], mode="act")))

        self.session._emit = self.session.live._emit = relay

    async def say(self, *partials):
        await self.live.speech_start()
        await self.say_more(*partials)

    async def say_more(self, *partials):
        for words in partials:
            self.live._spotter.partial = words
            await self.live.audio(b"\1" * 640)
            await asyncio.sleep(0.01)

    async def finish(self, words):
        self.live._spotter.final = words
        if self.live._turn.local:  # long enough for the model by now
            await self.live._hand_over(self.live._turn)
        await self.live.speech_end()


async def voice_app(agent=None):
    app = VoiceApp(agent=agent)
    await app.voice_on()
    return app
