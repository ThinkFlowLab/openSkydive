"""The bridge's own words to the user: an English sentence that also says which one it is, so a page can show it in
the interface's language. messages.json has the sentences; the pages read it too."""

import json
import re
from pathlib import Path
from typing import Mapping

_SENTENCES = json.loads(Path(__file__).with_name("messages.json").read_text(encoding="utf-8"))


class Message(str):
    """The sentence in English, for whoever reads it as text (another agent, a log), with its ``code`` and ``values``.
    Text made from it is plain text again and is shown as it is."""

    code: str
    values: Mapping[str, str | int]

    def __new__(cls, code: str, /, **values: str | int) -> "Message":
        sentence = _SENTENCES
        for part in code.split("."):
            sentence = sentence[part]
        self = super().__new__(cls, re.sub(r"\{(\w+)\}", lambda name: str(values[name[1]]), sentence))
        self.code, self.values = code, values
        return self

    def __getnewargs_ex__(self) -> tuple[tuple[str], dict[str, str | int]]:
        return (self.code,), dict(self.values)  # a copy is made from the code, not from the sentence


def says(fields: Mapping[str, object]) -> dict[str, dict[str, object]]:
    """Which sentence each field is, for those that are the bridge's own."""
    return {name: {"code": text.code, "values": dict(text.values)} for name, text in fields.items() if isinstance(text, Message)}
