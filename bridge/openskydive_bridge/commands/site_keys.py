"""The keys with which a video site moves its video, for macOS, where no other app can set the position of a browser's video."""

import re
from dataclasses import dataclass

from ..controls import Control, controls, is_whole
from ..element_labels import tree_labels
from ..messages import Message
from .aimed import Aimed
from .video import Seek, request

STEP_S = 10
MOST_PRESSES = 6
NEAR_S = 4
FASTEST = 2
_YOUTUBE = re.compile(r'(?m)^\d+ standard window [^\n]*, Document: "?https://www\.youtube\.com/watch\?')
_FOCUS = re.compile(r"(?m)^Reported AX focus in window \d+ at capture: element (\d+)\.$")
_SLIDER = re.compile(r'slider\b[^"\n]*?, Minimum: 0, Maximum: (?P<end>\d+), Range description: (?P<said>"[^"]*"|[^,"]+), Value: (?P<now>\d+)\b')


@dataclass(frozen=True)
class Progress:
    now: int
    end: int


def _seconds(parts: list[str]) -> int:
    total = 0
    for part in parts:
        total = total * 60 + int(part)
    return total


def progress(row: str) -> Progress | None:
    """The place that the row of a slider shows, when its words name the same two times as its numbers, in any language."""
    if (slider := _SLIDER.match(row)) is None:
        return None
    said, shown = re.findall(r"\d+", slider["said"]), Progress(int(slider["now"]), int(slider["end"]))
    half = len(said) // 2
    return shown if Progress(_seconds(said[:half]), _seconds(said[half:])) == shown else None


def can_have_played(seconds: float) -> float:
    """The most that a video moves by itself in this time, as a slider with whole seconds shows it."""
    return seconds * FASTEST + 1


def keys_for(seek: Seek | None) -> tuple[str, ...] | None:
    """The presses that move the video by exactly so much. None where the site has no such keys."""
    if seek is None:
        return None
    if seek.way == "to":
        return None if seek.seconds else ("0",)
    presses, rest = divmod(seek.seconds, STEP_S)
    return None if rest or abs(presses) > MOST_PRESSES else ("l",) * presses + ("j",) * -presses


def _takes_letters(tree: str, slider: int) -> bool:
    """Whether what has the keyboard may be written in, or is not known."""
    focus = _FOCUS.search(tree)
    held = next((control for control in controls(tree) if focus and control.number == int(focus[1])), None)
    if held is None or any("text-input" in label for label in tree_labels(tree)[held.number]):
        return True
    return held.kind == "other" and held.number != slider


def video_slider(tree: str) -> Control | None:
    if not _YOUTUBE.search(tree) or not is_whole(tree):
        return None
    found = [control for control in controls(tree) if any(map(progress, tree_labels(tree)[control.number]))]
    return found[0] if len(found) == 1 and not _takes_letters(tree, found[0].number) else None


class SiteKeys(Aimed):
    def seek(self, heard: re.Match[str], chinese: bool) -> Seek:
        seek = request(heard["name"], chinese)
        assert seek is not None
        return seek

    def title(self, heard: re.Match[str], chinese: bool) -> Message:
        return self.seek(heard, chinese).title


COMMANDS = (
    SiteKeys("site_keys", re.compile("(?P<name>.+)"), lambda tree, name, kind, literal: video_slider(tree),
             step="", step_zh="", done="", done_zh="",
             unless=lambda heard: keys_for(request(heard["name"], False)) is None,
             only_browsers=True, known_names=True, systems=frozenset({"darwin"})),
)
