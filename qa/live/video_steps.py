"""The commands that bridge/tests/live_video.py says to a video in a real Chrome, and how it judges each."""

from dataclasses import dataclass, replace
from typing import Literal

SLACK_S = 0.75


@dataclass(frozen=True)
class Look:
    time: float
    playing: bool
    full: bool
    keys: int
    ads: int
    skipped: int
    text: str
    rate: float  # how fast it plays
    covers: bool  # the window is as high as the screen
    others: tuple[float, ...]  # where each video is in the pages behind and in the other browser


@dataclass(frozen=True)
class Step:
    page: str
    words: str
    by: int | None = None
    to: int | None = None
    full: bool = False  # whether the page fills the screen afterwards
    covers: bool | None = None  # whether the window does
    filled: bool = False  # the page puts its video in full screen first, with no button that can be read
    skipped: int = 0
    keys: int = 0  # that the page gets
    model: bool = False
    unsure: bool = False  # the page ignores the request, and openSkydive must say that it cannot tell
    beside: Literal["", "tab", "window", "app"] = ""  # another video plays there, behind the page
    paused: bool = False
    typing: bool = False  # the page's text field has the keyboard
    mode: Literal["act", "dry"] = "act"
    starts_full: bool = False  # goes on from the step before it


SEEKS = (
    Step("Clip", "skip 30 seconds", by=30),
    Step("Clip", "快进30秒", by=30, paused=True),
    Step("Clip", "go back 10 seconds", by=-10, paused=True, typing=True),
    Step("Clip", "后退10秒", by=-10),
    Step("Clip", "go to 2:30", to=150, typing=True),
    Step("Clip", "跳到1分5秒", to=65, paused=True),
    Step("Clip", "start over", to=0),
    Step("Clip", "从头播放", to=0, paused=True),
    Step("Idle", "skip 30 seconds", by=30),
    Step("Clip", "skip 30 seconds", mode="dry"),
    Step("Stuck", "skip 3 seconds", unsure=True),
    Step("Stuck", "skip 2 seconds", unsure=True, paused=True),
    Step("Stuck", "快进5秒", unsure=True, paused=True),
    Step("Stuck fast", "skip 5 seconds", unsure=True),
)
LEFT = (
    Step("Clip", "skip 10 minutes", model=True),
    Step("Pair", "skip 30 seconds", model=True),
    Step("Text", "skip 30 seconds", model=True, typing=True),
    Step("No skip", "skip the ad", model=True),
    Step("No skip", "跳过广告", model=True),
    Step("Pair", "make the video full screen", model=True),
    Step("Lesson", "skip the ad", model=True),
    Step("Map", "make the video full screen", model=True),
    Step("Clip", "exit full screen", model=True, full=True, filled=True),
)
NAMED = (  # the player's, in words that no window can be meant with
    Step("Player", "skip the ad", skipped=1),
    Step("Player", "跳过广告", skipped=1),
    Step("Clip", "全屏播放", full=True, paused=True),  # Chrome's own player hides its buttons while it plays
    Step("Player", "make the video full screen", full=True),
)
EITHER = (Step("Player", "退出全屏", starts_full=True), Step("Player", "full screen", full=True))
WINDOW = (Step("Text", "full screen", covers=True), Step("Text", "exit full screen", starts_full=True, model=True, covers=True))  # Linux
KEYED = (  # macOS, where the site's own keys move the video
    Step("Keys", "skip 30 seconds", by=30, keys=3),
    Step("Keys", "后退10秒", by=-10, keys=1, paused=True),
    Step("Keys", "start over", to=0, keys=1),
    Step("Keys", "从头播放", to=0, keys=1, paused=True),
    Step("Keys", "skip 30 seconds", mode="dry"),
    Step("Keys", "skip 15 seconds", model=True),
    Step("Keys", "go to 2:30", model=True),
    Step("Keys", "skip 30 seconds", model=True, typing=True),
)
BESIDE = (
    Step("Text", "skip 30 seconds", model=True, beside="tab"),
    Step("Clip", "skip 30 seconds", by=30, beside="window"),
    Step("Text", "后退10秒", model=True, beside="window"),
    Step("Clip", "go back 10 seconds", by=-10, beside="app"),
    Step("Text", "start over", model=True, beside="app"),
)


def to_the_model(step: Step) -> Step:
    return replace(step, model=True, by=None, to=None, skipped=0, unsure=False, full=False)


def steps_for(platform: str, flags: tuple[str, ...]) -> tuple[Step, ...]:
    """The other browser goes on playing, and the window stays full screen: what needs neither comes first."""
    moves = (lambda steps: tuple(map(to_the_model, steps))) if platform == "darwin" else tuple
    reads_pages = platform != "linux" or "--force-renderer-accessibility" in flags
    buttons = (*NAMED, *EITHER) if reads_pages else tuple(map(to_the_model, NAMED))
    return (*moves(SEEKS), *(KEYED if platform == "darwin" else ()), *LEFT, *buttons, *moves(BESIDE), *(WINDOW if platform == "linux" else ()))


def faults(step: Step, before: Look, after: Look, seconds: float, ending: str, said: str, asked: int) -> list[str]:
    start = step.to if step.to is not None else max(0, before.time + (step.by or 0))
    end = start + (seconds * before.rate if before.playing else 0)
    ends = ending.startswith("failed: This command may or may not have run") if step.unsure else ending == "done"
    found = [
        (ends, f"it ended with {ending}: {said}"),
        (asked == int(step.model), f"the model was asked {asked} time(s)"),
        (start - SLACK_S <= after.time <= end + SLACK_S, f"the video went from {before.time:.2f} to {after.time:.2f}, not between {start:.2f} and {end:.2f}"),
        (after.playing == before.playing, "the video stopped or started"),
        (after.full == step.full and step.covers in (None, after.covers), f"full screen is {after.full} for the page and {after.covers} for the window"),
        (after.skipped == before.skipped + step.skipped, f"the ad was skipped {after.skipped - before.skipped} time(s)"),
        (after.ads == 0, "the ad was clicked"),
        (len(after.others) == len(before.others) and all(-SLACK_S <= now - was <= seconds + SLACK_S for was, now in zip(before.others, after.others)),
         f"another video went from {before.others} to {after.others}"),
        ((after.keys, after.text) == (before.keys + step.keys, before.text), f"the page got {after.keys - before.keys} key(s) and its field says {after.text!r}"),
    ]
    return [wrong for right, wrong in found if not right]
