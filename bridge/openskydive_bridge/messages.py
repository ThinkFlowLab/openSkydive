"""The bridge's own words to the user: an English sentence that also says which one it is, so a page can show it in
the interface's language. messages.json has the sentences; the pages read it too."""

import json
import re
from pathlib import Path
from typing import Callable, Mapping

_SENTENCES = json.loads(Path(__file__).with_name("messages.json").read_text(encoding="utf-8"))


class Message(str):
    """The sentence in English, for whoever reads it as text (another agent, a log), with its ``code`` and ``values``.
    A value may be a message too. Text made from it is plain text again and is shown as it is."""

    code: str
    values: Mapping[str, str | int]

    def __new__(cls, code: str, /, **values: str | int) -> "Message":
        sentence = _SENTENCES
        for part in code.split("."):
            sentence = sentence[part]
        return cls._made(re.sub(r"\{(\w+)\}", lambda name: str(values[name[1]]), sentence), code, values)

    @classmethod
    def _made(cls, text: str, code: str, values: Mapping[str, str | int]) -> "Message":
        self = super().__new__(cls, text)
        self.code, self.values = code, values
        return self

    def worded(self, text: str) -> "Message":
        """The same message in other words: those of the language spoken, for whoever says it aloud."""
        return self._made(text, self.code, self.values)

    def __reduce__(self) -> tuple[Callable[..., "Message"], tuple[str, str, Mapping[str, str | int]]]:
        return self._made, (str(self), self.code, self.values)

    @property
    def say(self) -> dict[str, object]:
        """Its code and values, as a page gets them."""
        values = {name: value.say if isinstance(value, Message) else value for name, value in self.values.items()}
        return {"code": self.code, "values": values}


def says(fields: Mapping[str, object]) -> dict[str, dict[str, object]]:
    """Which sentence each field is, for those that are the bridge's own."""
    return {name: text.say for name, text in fields.items() if isinstance(text, Message)}


def sentence_of(error: BaseException) -> str:
    """What the error says; still a message when it was made with one."""
    return error.args[0] if error.args and isinstance(error.args[0], Message) else str(error)
