"""What instant_computer.py says to the bridge, what the system must show after it, and how the answers of its tools are read."""

import re
from collections.abc import Callable
from dataclasses import dataclass

State = str | int | bool | tuple[int, bool] | None
Rule = Callable[[State, State, str], bool]  # by the state before, the state after and what the bar says
NEAR = 2  # percent that a device may round a volume


class NotHere(Exception):
    """What a command works on is missing on this computer; the text says what."""


@dataclass(frozen=True)
class Check:
    group: str
    words: str
    reads: str  # what shows whether it worked: a reader of instant_computer.py, or "" for the answer alone
    right: Rule


@dataclass(frozen=True)
class Answer:
    ending: str
    said: str
    model_calls: int


def becomes(wanted: State) -> Rule:
    return lambda before, after, said: after == wanted


def says(words: str) -> Rule:
    return lambda before, after, said: said == words


def shows(title: str) -> Rule:
    return lambda before, after, said: isinstance(after, str) and title in after


def sounds(level: int, muted: bool) -> Rule:
    return lambda before, after, said: isinstance(after, tuple) and abs(after[0] - level) <= NEAR and after[1] == muted


def more_by(change: int) -> Rule:
    return lambda before, after, said: isinstance(before, int) and after == before + change


# What a system has no way for: the agent gets the request there.
AGENT_ONLY = {"darwin": frozenset({"media", "dark", "screenshot", "lock"}), "linux": frozenset({"lock"})}
CHECKS = (
    Check("sound", "volume 40", "sound", sounds(40, False)),
    Check("sound", "louder", "sound", sounds(50, False)),
    Check("sound", "小声一点", "sound", sounds(40, False)),
    Check("sound", "mute", "sound", sounds(40, True)),
    Check("sound", "取消静音", "sound", sounds(40, False)),
    Check("answer", "what is 12 times 7?", "", says("84.")),
    Check("media", "pause the music", "playing", becomes(False)),
    Check("media", "stop the music", "playing", becomes(False)),  # it is paused: this must not start it
    Check("media", "播放音乐", "playing", becomes(True)),
    Check("media", "next song", "track", more_by(1)),
    Check("media", "上一首", "track", more_by(-1)),
    Check("web", "open example.com", "pages", shows("Example Domain")),
    Check("web", "search Bing for salt & pepper", "pages", shows("salt & pepper")),
    Check("web", "打开 GitHub", "pages", shows("GitHub")),
    Check("dark", "turn on dark mode", "dark", becomes(True)),
    Check("dark", "dark mode off", "dark", becomes(False)),
    Check("screenshot", "take a screenshot", "screenshots", more_by(1)),
    Check("lock", "lock the screen", "locked", becomes(True)),  # the last one: nothing else can be seen after it
)


def verdict(check: Check, before: State, after: State, answer: Answer, agent_only: bool) -> tuple[str, str]:
    """(the result, why)"""
    if agent_only:
        return ("agent", "this system has no way for it") if answer.model_calls else ("fail", "neither done nor given to the agent")
    if answer.model_calls:
        return "fail", "the agent was asked"
    if answer.ending != "done":
        return "fail", f"it ended with {answer.ending}"
    return ("pass", "") if check.right(before, after, answer.said) else ("fail", f"it was {before!r} and is {after!r}")


def tried(check: Check, read: Callable[[str], State], ask: Callable[[str], Answer], more_time: Callable[[], bool], *,
          agent_only: bool) -> dict[str, State]:
    """Asks for it and looks until the system shows the change or ``more_time`` says no."""
    row: dict[str, State] = {"group": check.group, "words": check.words}
    try:
        before = None if agent_only else read(check.reads)
    except NotHere as missing:
        return row | {"result": "not tried", "why": str(missing)}
    answer = ask(check.words)
    while True:
        after = None if agent_only else read(check.reads)
        result, why = verdict(check, before, after, answer, agent_only)
        if result != "fail" or answer.ending != "done" or not more_time():
            return row | {"result": result, "why": why, "said": answer.said, "before": before, "after": after, "model_calls": answer.model_calls}


def line(number: int, row: dict[str, State]) -> str:
    return f"{row['result']:9} {number:2} {row['words']!r}: {row.get('said', '')} {row['why']}".rstrip()


def tally(rows: list[dict[str, State]]) -> tuple[str, int]:
    """(what is printed at the end, the exit code)"""
    results = [row["result"] for row in rows]
    return ", ".join(f"{results.count(result)} {result}" for result in ("pass", "fail", "agent", "not tried")), int("fail" in results)


def mac_sound(settings: str) -> tuple[int, bool]:
    """From "output volume:40, input volume:75, alert volume:100, output muted:false"."""
    return _percent(r"output volume:(\d+)", settings), "output muted:true" in settings


def linux_sound(volume: str, mute: str) -> tuple[int, bool]:
    """From what pactl says of the volume and of the mute of an output."""
    return _percent(r"(\d+)%", volume), mute.endswith("yes")


def _percent(pattern: str, text: str) -> int:
    if (found := re.search(pattern, text)) is None:
        raise NotHere("no audio device")
    return int(found[1])


def windows_dark(query: str) -> bool:
    """From reg's line "AppsUseLightTheme    REG_DWORD    0x0"."""
    return query.endswith("0x0")


def whole_screens(sizes_and_colours: list[tuple[tuple[int, int], int]], screen: tuple[int, int]) -> int:
    """How many pictures are as large as the screen and show something."""
    return sum(size == screen and colours > 1 for size, colours in sizes_and_colours)
