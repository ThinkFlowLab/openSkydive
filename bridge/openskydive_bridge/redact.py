"""Keeps model keys, tokens and proxy passwords out of the text the bridge sends and logs, and a password that the
user gave out of what it logs."""

import io
import logging
import re
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import TextIO

from .model_config import KEY_VARIABLES

REDACTED = "[redacted]"
LOG_FORMAT = "%(levelname)s %(name)s: %(message)s"
# ponytail: shorter values are left to the shapes below so a one-letter key cannot blank every
# such letter; lower it if a provider issues keys this short.
MIN_SECRET_LENGTH = 8

# Keys are long and have a digit; shorter or digit-free values are words, shortcuts and settings.
# Every repeat before the value is bounded, so scrubbing stays linear in the length of the text.
_TOKEN = r"(?=[A-Za-z._~+/=-]{0,256}[0-9])[A-Za-z0-9._~+/=-]{16,}"
# Group 1 is kept; the rest of the match is the secret.
_SHAPES = (
    re.compile(rf"(?i)(\bbearer[ \t]+){_TOKEN}"),
    re.compile(r"()(?<![\w-])eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{16,}"),  # a signed token (JWT)
    re.compile(r"()(?<![\w-])sk-(?=[A-Za-z_-]{0,256}[0-9])[A-Za-z0-9_-]{16,}"),
    re.compile(rf"(?i)((?<![a-z0-9])(?:[a-z0-9]{{1,32}}[_-]){{0,6}}(?:api)?(?:key|token|secret)[\"']?[ \t]*[=:][ \t]*[\"']?){_TOKEN}"),
    re.compile(r"(://[^/\s:@]+:)[^/\s@]+(?=@)"),
)


@dataclass(frozen=True)
class Redactor:
    """Secrets to replace, longest first so a key that starts with another goes whole."""

    secrets: tuple[str, ...]

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "Redactor":
        values = {(env.get(name) or "").strip() for name in KEY_VARIABLES}
        return cls(tuple(sorted((v for v in values if len(v) >= MIN_SECRET_LENGTH), key=len, reverse=True)))

    def scrub(self, text: str) -> str:
        for secret in self.secrets:
            text = text.replace(secret, REDACTED)
        for shape in _SHAPES:
            text = shape.sub(rf"\g<1>{REDACTED}", text)
        return text


def scrub_tree(value: object, scrub: Callable[[str], str]) -> object:
    """A JSON value with every string scrubbed, apart from the pixels of an image block."""
    match value:
        case str():
            return scrub(value)
        case Mapping():
            return {name: item if _is_pixels(value, name) else scrub_tree(item, scrub) for name, item in value.items()}
        case list() | tuple():
            return [scrub_tree(item, scrub) for item in value]
        case _:
            return value


def _is_pixels(block: Mapping[object, object], name: object) -> bool:
    # Pixels are not text: a scrub could only corrupt them, and scanning a 2 MB screenshot takes 50 ms.
    return (name == "data" and block.get("type") == "image") or (name == "preview" and block.get("type") == "confirm")


_ESCAPES = r"\\{1,31}"  # each time a text is written inside another, the backslashes before a character double and grow by one
_SHORT = 3  # a password this short is often part of a word too: it is hidden where it stands alone


def _written(char: str) -> str:
    """The pattern of a character by its code, as JSON or Python code may write it."""
    code, pair = ord(char), char.encode("utf-16-be", "surrogatepass").hex()  # half a pair must not stop the next text
    forms = ["".join(rf"{_ESCAPES}u{pair[at:at + 4]}" for at in range(0, len(pair), 4)), rf"{_ESCAPES}U{code:08x}"]
    if code < 256:
        forms.append(rf"{_ESCAPES}x{code:02x}")
    return rf"(?i:{'|'.join(forms)})"


def _in_any_form(text: str) -> str:
    """The pattern of a text as it is, and as it is inside JSON or code, however often one is inside the other."""
    parts = []
    for run in re.finditer(r"\\+|[^\\]", text):
        part = run[0]
        if part[0] == "\\":
            parts.append(rf"(?:\\{{{len(part)},{31 * len(part)}}}|{_written(part[0]) * len(part)})")
        else:
            escapes = r"\\{0,31}" if run.start() and text[run.start() - 1] != "\\" else ""
            tab = rf"|{_ESCAPES}t" if part == "\t" else ""
            parts.append(rf"(?:{escapes}{re.escape(part)}|{_written(part)}{tab})")
    pattern = "".join(parts)
    if len(text) <= _SHORT:
        if re.match(r"[A-Za-z0-9]", text):
            pattern = r"(?:(?<![A-Za-z0-9])|(?<=\\[abfnrtv])|(?<=\\u[0-9A-Fa-f]{4}))" + pattern
        if re.search(r"[A-Za-z0-9]\Z", text):
            pattern += r"(?![A-Za-z0-9])"
    return pattern


class Hidden:
    """Texts that only the log goes without, in memory alone. What the app, the driver and the model get has them: a
    password must reach the field as it was given."""

    def __init__(self, beside: "Hidden | None" = None) -> None:
        self.beside = beside
        self._texts: set[str] = set()
        self._pattern: re.Pattern[str] | None = None

    def add(self, texts: Iterable[str]) -> None:
        if new := {text for text in texts if text} - self._texts:
            self._texts |= new
            # Longest first, so that one that starts with another goes whole.
            self._pattern = re.compile("|".join(map(_in_any_form, sorted(self._texts, key=len, reverse=True))))

    def add_beside(self, texts: Iterable[str]) -> None:
        self.beside.add(set(texts) - self._texts)  # one that is here already would only be looked for twice

    def clear(self) -> None:
        self._texts, self._pattern = set(), None
        if self.beside:
            self.beside.clear()

    def scrub(self, text: str) -> str:
        """What this table and the one beside it find, each in the text as it came: neither costs the other a match."""
        tables = [table for table in (self, self.beside) if table and table._pattern]
        parts, done = [], 0
        for start, end in sorted(match.span() for table in tables for match in table._pattern.finditer(text)):
            if start >= done:
                parts += [text[done:start], REDACTED]
            done = max(done, end)
        return "".join(parts) + text[done:]


# The passwords in the user's requests (``Session.arrived``). They stay for as long as this process: the agent keeps its
# conversations as long, and its library logs a whole conversation again with each later request in it.
GIVEN = Hidden(beside=Hidden())  # beside: what only the log takes for a password


class ScrubbedStream(io.TextIOBase):
    """A text stream that scrubs each write before passing it on."""

    def __init__(self, stream: TextIO, redactor: Redactor) -> None:
        self._stream = stream
        self._redactor = redactor

    def write(self, text: str) -> int:
        # ponytail: each write is scrubbed alone, so a key split across two writes would pass;
        # buffer to line ends if a writer ever splits one.
        self._stream.write(GIVEN.scrub(self._redactor.scrub(text)))
        return len(text)

    def flush(self) -> None:
        self._stream.flush()

    def fileno(self) -> int:
        return self._stream.fileno()

    @property
    def encoding(self) -> str:
        return self._stream.encoding


def scrub_stderr(redactor: Redactor) -> None:
    """Scrub every Python-level write to stderr and send log records there."""
    if sys.platform == "win32" and isinstance(sys.stderr, io.TextIOWrapper):
        sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.stderr = ScrubbedStream(sys.stderr, redactor)
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format=LOG_FORMAT, force=True)
