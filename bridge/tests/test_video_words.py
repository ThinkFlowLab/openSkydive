"""Which sentences move the video in the browser in front, by how much, and which are left to the model."""

import pytest

from openskydive_bridge.commands.video import Seek, clock, request
from openskydive_bridge.instant import video_request


def heard(words: str) -> tuple[str, int] | None:
    wish = video_request(words, None)
    return (wish.way, wish.seconds) if wish else None


@pytest.mark.parametrize("words, way, seconds", (
    ("skip 30 seconds", "by", 30), ("Skip forward 30 seconds, please", None, 0), ("skip forward 30 seconds please", "by", 30), ("skip ahead by 1 minute", "by", 60),
    ("fast forward 2 minutes", "by", 120), ("forward 10 secs", "by", 10), ("jump ahead thirty seconds", "by", 30), ("skip 15 seconds in this video", "by", 15),
    ("快进30秒", "by", 30), ("快进 30 秒", "by", 30), ("请快进三十秒", "by", 30), ("跳过10秒", "by", 10), ("前进两分钟", "by", 120), ("往前跳5秒钟", "by", 5),
    ("go back 10 seconds", "by", -10), ("rewind one minute", "by", -60), ("skip back by 10 seconds", "by", -10), ("后退10秒", "by", -10), ("倒退十秒", "by", -10), ("快退1分钟", "by", -60),
    ("go to 2:30", "to", 150), ("jump to 1:02:03", "to", 3723), ("skip to 0:05 in the video", "to", 5), ("go to 2 minutes 30 seconds", "to", 150),
    ("go to 2 minutes and 5 seconds", "to", 125), ("go to 3 minutes", "to", 180), ("go to 90:00", "to", 5400), ("go to 2:59", "to", 179), ("go to 1:59:00", "to", 7140),
    ("跳到2分30秒", "to", 150), ("跳到 2:30", "to", 150), ("跳转到3分钟", "to", 180), ("视频跳到1:00", "to", 60), ("快进到2分", "to", 120),
    ("start over", "to", 0), ("restart the video", "to", 0), ("play the video from the beginning", "to", 0), ("从头播放", "to", 0), ("从头开始看", "to", 0), ("重新播放视频", "to", 0),
))
def test_what_each_sentence_asks_for(words: str, way: str | None, seconds: int) -> None:
    assert heard(words) == ((way, seconds) if way else None)


@pytest.mark.parametrize("words", (
    "skip", "skip 0 seconds", "skip some seconds", "skip half a minute", "skip 30", "skip this song", "skip to the end", "don't skip 30 seconds", "skip 30 seconds and pause",
    "should I skip 30 seconds?", "go back", "go back one page", "go to 2:75", "go to 1:60:00", "go to 2", "go to 2:3", "go to 2:30 pm", "go to minute 2", "go to 2 minutes 75 seconds",
    "wait 30 seconds", "skip 3 0 seconds", "skip 30 seconds in the song", "跳过广告", "跳到下一个", "快进", "不要快进30秒", "跳到2点30分", "重新开始", "快进30", "快进零秒",
    "skip 30 seconds\nand stop",
))
def test_what_is_for_the_model(words: str) -> None:
    assert heard(words) is None


@pytest.mark.parametrize("words, english, chinese", (
    ("skip 90 seconds", "Skip the video forward by 1:30", "视频快进 1:30"), ("go back 10 seconds", "Skip the video back by 0:10", "视频后退 0:10"),
    ("go to 1:02:03", "Go to 1:02:03 in the video", "视频跳到 1:02:03"), ("start over", "Play the video from the start", "从头播放视频"),
))
def test_what_the_step_is_called(words: str, english: str, chinese: str) -> None:
    said = request(words, False), request(words, True)
    assert [(str(wish.title), wish.chinese) for wish in said if wish] == [(english, False), (chinese, True)]


@pytest.mark.parametrize("way, seconds, now, place", (
    ("by", 30, 10.5, 40.5), ("by", -10, 4.0, 0.0), ("by", -10, 40.0, 30.0), ("by", 30, 70.0, None), ("to", 99, 5.0, 99), ("to", 100, 5.0, None), ("to", 0, 50.0, 0),
))
def test_a_place_that_the_video_has_not_is_no_place(way: str, seconds: int, now: float, place: float | None) -> None:
    template = request("start over", False)
    assert template is not None
    assert Seek(way, seconds, template.title, False).place(now, 100.0) == place


@pytest.mark.parametrize("seconds, shown", ((0, "0:00"), (9.9, "0:09"), (60, "1:00"), (3599, "59:59"), (3600, "1:00:00"), (3723.4, "1:02:03")))
def test_a_time_as_a_player_shows_it(seconds: float, shown: str) -> None:
    assert clock(seconds) == shown
