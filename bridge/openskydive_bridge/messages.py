"""The bridge's own words to the user: an English sentence that also says which one it is, so a page can show it in
the interface's language. messages.json has the sentences; the pages read it too."""

import json
import ntpath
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
        return cls._made(re.sub(r"\{(\w+)\}", lambda name: _fitted(values[name[1]], name), sentence), code, values)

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
    def aloud(self) -> str:
        """The sentence for the voice to read: a folder goes by its own name, without the path to it, which the screen
        shows. Read out, a path takes many seconds, and the voice may spell its letters or leave part of it out."""
        folder = self.values.get("folder")
        name = ntpath.basename(folder.rstrip("\\/")) if isinstance(folder, str) else ""
        if not name or self != Message(self.code, **self.values):  # already in the words of the language spoken
            return self
        return Message(self.code, **{**self.values, "folder": name})

    @property
    def say(self) -> dict[str, object]:
        """Its code and values, as a page gets them."""
        values = {name: value.say if isinstance(value, Message) else value for name, value in self.values.items()}
        return {"code": self.code, "values": values}


def heard(text: str, say: object) -> str:
    """The app's text as it came: a message, with its code among the pages' own texts (src/i18n), when ``say`` has one."""
    match say:
        case {"code": str(code), "values": dict(values)}:
            return Message._made(text, code, values)
    return text


def _fitted(value: str | int, place: re.Match[str]) -> str:
    """A sentence in another goes on in lower case after a word, and leaves its full stop to a question mark or another full
    stop. The pages do the same (bridgeWords.ts)."""
    if not isinstance(value, Message):
        return str(value)
    text = value.rstrip(".") if place.string[place.end():place.end() + 1] in ("?", ".") else str(value)
    return text[:1].lower() + text[1:] if re.search(r"[^\W\d_] $", place.string[:place.start()]) else text


def says(fields: Mapping[str, object]) -> dict[str, dict[str, object]]:
    """Which sentence each field is, for those that are the bridge's own."""
    return {name: text.say for name, text in fields.items() if isinstance(text, Message)}


def with_says(fields: Mapping[str, object], scrub: Callable[[str], str]) -> dict[str, object]:
    """The fields of a line, and which sentences they are. A key known only by the words before it stays in a bare value: a
    sentence that had one goes without its code."""
    say = {name: which for name, which in says(fields).items() if scrub(str(fields[name])) == fields[name]}
    return {**fields, "say": say} if say else dict(fields)


def sentence_of(error: BaseException) -> str:
    """What the error says; still a message when it was made with one."""
    return error.args[0] if error.args and isinstance(error.args[0], Message) else str(error)
