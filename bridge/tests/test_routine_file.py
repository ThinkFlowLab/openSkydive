import json
import sys
from pathlib import Path

import pytest

from openskydive_bridge.commands.routines import Request, key, parse
from openskydive_bridge.kept_file import Unreadable
from openskydive_bridge.routine_file import MOST_ROUTINES, Routine, load, named, save

MORNING = ("mute", "volume 30")


@pytest.mark.parametrize("words, name, steps", (
    ("make a routine called morning: mute, volume 30", "morning", MORNING),
    ("Please create a new routine named Good Morning, mute, and volume 30.", "Good Morning", MORNING),
    ("save me a routine called “morning” : mute; then volume 30", "morning", MORNING),
    ("add routine called morning:\nmute\nand then volume 30\n", "morning", MORNING),
    ("Make a routine called morning: Mute, , Volume 30!", "morning", ("Mute", "Volume 30")),
    ("make a routine called morning", "morning", ()), ("make a routine called morning:", "morning", ()),
    ("make a routine called band: mute, thenx, andy", "band", ("mute", "thenx", "andy")),
    ("新建名为早晨的例程：静音，音量30", "早晨", ("静音", "音量30")), ("请帮我创建一个叫早晨的例程：静音、然后音量30。", "早晨", ("静音", "音量30")),
    ("保存一个叫做“早晨”的例程，静音；最后音量30", "早晨", ("静音", "音量30")), ("添加名叫早晨例程：静音", "早晨", ("静音",)),
))
def test_making_one_keeps_the_exact_words_of_each_step(words, name, steps):
    assert parse(words) == Request(kind="make", name=name, steps=steps)


@pytest.mark.parametrize("words, name", (
    ("delete the routine morning", "morning"), ("Remove my routine called “Good Morning”.", "Good Morning"), ("please delete the morning routine", "morning"),
    ("delete routine named morning", "morning"), ("删除例程早晨", "早晨"), ("删除早晨例程", "早晨"), ("请删掉名为早晨的例程", "早晨"), ("删除叫早晨的例程。", "早晨")))
def test_deleting_one(words, name):
    assert parse(words) == Request(kind="delete", name=name)


@pytest.mark.parametrize("words, name", (
    ("run morning", "morning"), ("Run my Good Morning routine.", "Good Morning routine"), ("please run the routine called “morning”", "morning"), ("run routine morning", "morning"), ("run mute", "mute"),
    ("运行早晨", "早晨"), ("运行早晨例程", "早晨"), ("执行名为早晨的例程。", "早晨"), ("请运行例程早晨", "早晨")))
def test_running_one(words, name):
    asked = parse(words)
    assert (asked.kind, key(asked.name)) == ("run", key(name))


@pytest.mark.parametrize("words", ("run", "don't run morning", "run morning, then mute", "start morning", "morning", "运行", "早晨", "不要运行早晨", "run “”"))
def test_what_runs_none(words):
    assert parse(words) is None


@pytest.mark.parametrize("words", (
    "show my routines", "List the routines.", "show me all of my routines", "show all routines", "list routines", "what routines do I have?", "查看例程", "显示我的例程", "列出所有的例程", "查看全部例程"))
def test_showing_them(words):
    assert parse(words) == Request(kind="show")


@pytest.mark.parametrize("words", (
    "", "make a routine", "make a routine called", "make a routine called : mute", "make a routine called “”: mute", "make a routine called  : mute", "don't make a routine called x: mute",
    "make a function called morning: mute", "make a routine called " + "x" * 41 + ": mute", "delete the routine morning, evening",
    "delete morning", "show the morning routine", "show my routines in Alexa", "how do routines work", "新建例程", "名为早晨的例程", "删除例程", "删除早晨", "不要删除例程早晨", "例程", "查看早晨例程"))
def test_what_is_for_the_model(words):
    assert parse(words) is None


def test_the_longest_name():
    assert parse("make a routine called " + "x" * 40 + ": mute").name == "x" * 40


@pytest.mark.parametrize("one, other", (("Morning", "morning"), ("the gym", "Gym"), ("my  Morning routine", "morning"), ("ｍｏｒｎｉｎｇ", "morning")))
def test_names_that_are_one_name(one, other):
    assert key(one) == key(other)


@pytest.mark.parametrize("one, other", (("morning", "mornings"), ("the", ""), ("routine", ""), ("my", ""), ("theatre", "atre"), ("routines", "")))
def test_names_that_are_two(one, other):
    assert key(one) != key(other)


def store(path: Path, *names: str) -> list[Routine]:
    kept = [Routine(name=name, steps=["mute", "音量30"]) for name in names]
    save(path, kept, lambda: None)
    return kept


def test_what_is_saved_is_loaded_again(tmp_path):
    path = tmp_path / "routines.json"
    assert load(path) == []
    kept = store(path, "morning", "早晨")
    assert load(path) == kept and json.loads(path.read_text("utf-8"))["version"] == 1
    assert sys.platform == "win32" or path.stat().st_mode & 0o777 == 0o600
    assert named(kept, "The Morning routine") is kept[0] and named(kept, "evening") is None and [p.name for p in tmp_path.iterdir()] == ["routines.json"]


def test_a_file_of_the_first_version_is_read(tmp_path):
    (tmp_path / "routines.json").write_text('{"version":1,"routines":[{"name":"morning","steps":["mute","volume 30"]}]}')
    assert load(tmp_path / "routines.json") == [Routine(name="morning", steps=["mute", "volume 30"])]


def test_the_file_goes_with_the_last_routine_when_that_is_still_wanted(tmp_path):
    path = tmp_path / "routines.json"
    store(path, "morning")

    def check() -> None:
        raise InterruptedError

    with pytest.raises(InterruptedError):
        save(path, [], check)
    assert path.exists()
    save(path, [], lambda: None)
    assert not path.exists()


def record(**changes: object) -> dict[str, object]:
    return {"version": 1, "routines": [{"name": "morning", "steps": ["mute"]}], **changes}


ROUTINE = {"name": "morning", "steps": ["mute"]}


@pytest.mark.parametrize("damaged", (
    record(version=2), record(version=0), record(version="1"), record(more=1), {"version": 1}, {"routines": []}, record(routines={}), record(routines=[ROUTINE, {**ROUTINE, "name": "Morning"}]),
    record(routines=[{**ROUTINE, "steps": []}]), record(routines=[{**ROUTINE, "steps": ["mute"] * 11}]), record(routines=[{**ROUTINE, "steps": [""]}]), record(routines=[{**ROUTINE, "steps": ["x" * 81]}]),
    record(routines=[{**ROUTINE, "steps": [3]}]), record(routines=[{**ROUTINE, "name": ""}]), record(routines=[{**ROUTINE, "name": "x" * 41}]), record(routines=[{**ROUTINE, "code": "x"}]),
    record(routines=[{**ROUTINE, "name": str(n)} for n in range(MOST_ROUTINES + 1)])))
def test_a_damaged_file_is_refused_as_a_whole(tmp_path, damaged):
    (tmp_path / "routines.json").write_text(json.dumps(damaged))
    with pytest.raises(Unreadable):
        load(tmp_path / "routines.json")


def test_the_fullest_file_can_be_read(tmp_path):
    path = tmp_path / "routines.json"
    kept = [Routine(name=f"{n:02}" + "名" * 38, steps=["音" * 80] * 10) for n in range(MOST_ROUTINES)]
    save(path, kept, lambda: None)
    assert load(path) == kept
