"""Loopback-free scripted DashScope peer. No keys, devices, model or speech recognition."""
import asyncio
import base64
import json

from openskydive_bridge.live_port import INTENT
from openskydive_bridge.live_qwen import QwenLive

# What the user says, by the kind the scripted model gives it.
WORDS = {
    "en": {"request": "Read the first row", "ack": "Okay, thank you", "question": "What is in this row?",
           "change": "Read the second row", "cancel_queued": "Never mind"},
    "zh": {"request": "请读第一行", "ack": "好的，谢谢", "question": "这一行里有什么？", "change": "改成读第二行",
           "cancel_queued": "算了"},
}


PACKET_MS, SPEED = 100, 4  # of a long reply: chosen here, no provider's packets were measured


def long_reply(seconds: float) -> range:
    """The number of each of its packets, which is also the value of every sample in it: a missing one shows."""
    return range(1000, 1000 + int(seconds * 1000 / PACKET_MS))


class Peer:
    def __init__(self, sentences: list[tuple[str, str]], native: bool, long_reply_s: float):
        self.packets = long_reply(long_reply_s)
        self.speaking = None
        self.events = asyncio.Queue()
        self.turn = -1 if native else 0
        self.sentences = sentences

    def push(self, kind, **fields):
        self.events.put_nowait(json.dumps(dict(type=kind, **fields)))

    async def send(self, raw):
        kind = json.loads(raw)["type"]
        if kind == "session.update":
            self.push("session.updated")
        elif kind == "input_audio_buffer.commit":
            self.turn += 1
            self.push("input_audio_buffer.committed", item_id=str(self.turn))
            self.push("conversation.item.input_audio_transcription.completed", item_id=str(self.turn),
                      transcript=self.sentences[self.turn][1])
        elif kind == "response.create":
            reply, (heard_as, words) = str(self.turn), self.sentences[self.turn]
            self.push("response.created", response={"id": reply})
            self.push("response.function_call_arguments.done", call_id=heard_as, name=INTENT, response_id=reply,
                      arguments=json.dumps({"kind": heard_as, "evidence": words}))
            if self.turn == 1:  # one second of speech, still playing when the change is said
                self.answer(reply)
            else:
                self.done()
        elif kind == "response.cancel":
            self.done()

    def answer(self, reply):
        if self.packets:
            self.speaking = asyncio.create_task(self.speak(reply))
        else:
            self.push("response.audio.delta", response_id=reply, delta=base64.b64encode(bytes(48000)).decode())

    async def speak(self, reply):
        for number in self.packets:
            pcm = number.to_bytes(2, "little") * (24 * PACKET_MS)
            self.push("response.audio.delta", response_id=reply, delta=base64.b64encode(pcm).decode())
            await asyncio.sleep(PACKET_MS / 1000 / SPEED)
        self.done()

    def done(self):
        self.push("response.done", response={"id": str(self.turn), "usage": {"input_tokens": 0, "output_tokens": 0}})

    async def recv(self):
        return await self.events.get()

    def __aiter__(self):
        return self

    __anext__ = recv

    async def close(self):
        if self.speaking:
            self.speaking.cancel()


class ScriptedQwen(QwenLive):
    def __init__(self, language: str, earlier: str, native: bool, long_reply_s: float, over: str = "change"):
        super().__init__({"DASHSCOPE_REGION": "cn-beijing"})
        self.sentences = [(kind, WORDS[language][kind]) for kind in ("request", earlier, over)]
        self.native = native
        self.long_reply_s = long_reply_s

    async def _connect(self):
        return Peer(self.sentences, self.native, self.long_reply_s)
