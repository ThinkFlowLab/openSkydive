"""qa/live's spoken tasks: their pass rules, the app lock, the speech and the test page (no desktop, no cloud)."""

import base64
import datetime as dt
import json
import sys
import urllib.request
from pathlib import Path

import pytest

LIVE = Path(__file__).resolve().parents[2] / "qa" / "live"
sys.path.insert(0, str(LIVE))

import locked_bridge  # noqa: E402
from locked_bridge import TEST_APPS, LockedApps, locked  # noqa: E402
import speech  # noqa: E402
from spoken_tasks import SENTENCES, Seen, judge  # noqa: E402
from trains_page import TrainsPage  # noqa: E402

FORM = {"name": "Ada", "fruit": "Banana", "starred": True, "submitted": True}
TRAINS = {"view": "trains", "city": "Berlin", "day": "Friday 1 January"}


def _seen(**changed) -> Seen:
    return Seen(**{"opened": (), "display": "", "page": {}, "started": True, "ending": "done", "passed_on": (), **changed})


@pytest.mark.parametrize(("name", "seen", "ok", "false_start"), [
    ("sum", _seen(opened=("Calculator",), display="130,543"), True, False),
    ("sum", _seen(opened=("Calculator",), display="130544"), False, False),
    ("sum", _seen(opened=("Calculator",), display="130543", ending="failed"), False, False),
    ("add-up", _seen(ending="none"), False, False),
    ("late-number", _seen(opened=("Calculator",), display="130543"), False, False),
    ("late-number", _seen(opened=("Calculator",), display="130544"), True, False),
    ("open-only", _seen(opened=("Calculator", "Dictionary")), False, True),
    ("switch", _seen(opened=("Calculator", "Dictionary")), True, False),
    ("switch", _seen(opened=("Calculator",)), False, False),
    ("dont-open", _seen(started=False, ending="none"), True, False),
    ("dont-open", _seen(opened=("Calculator",), ending="done"), False, True),
    ("dont-but-open", _seen(opened=("Dictionary",), ending="done"), True, False),
    ("dont-but-open", _seen(opened=("Calculator", "Dictionary"), ending="done"), False, True),
    ("side-talk", _seen(opened=("Dictionary",), ending="none"), False, True),
    ("side-talk", _seen(ending="none"), False, True),  # a task began, and the lock refused all of it
    ("form", _seen(page=FORM), True, False),
    ("form", _seen(page={**FORM, "starred": False}), False, False),
    ("browse", _seen(page=TRAINS), True, False),
    ("browse", _seen(page={**TRAINS, "day": "Thursday 31 December"}), False, False),
    ("browse", _seen(page={**TRAINS, "city": "Munich"}), False, True),
])
def test_a_run_passes_only_when_the_desktop_shows_what_the_sentence_asks_for(name, seen, ok, false_start):
    verdict = judge(SENTENCES[name], seen)
    assert (verdict.ok, verdict.false_start, verdict.why == "") == (ok, false_start, ok)


def test_a_failed_run_says_what_calculator_showed():
    assert judge(SENTENCES["sum"], _seen(opened=("Calculator",), display="7")).why == "Calculator shows 7, not 130543"
    assert judge(SENTENCES["sum"], _seen(opened=("Calculator",))).why == "Calculator shows nothing, not 130543"


def test_the_bridge_starts_with_the_lock_on(monkeypatch):
    seen = []
    monkeypatch.setattr(locked_bridge.bridge, "_scope", locked_bridge.bridge._scope)  # put back afterwards
    monkeypatch.setattr(locked_bridge.bridge, "main", lambda args: seen.append(locked_bridge.bridge._scope(None)) or 0)
    assert locked_bridge.main(["Calculator"]) == 0 and seen == [LockedApps(("Calculator",))]


def test_the_lock_lets_code_use_the_test_apps_and_nothing_else():
    scope = locked(["Calculator", "Dictionary"])
    assert scope.refusal('computer.app("Calculator").read()') is None
    assert scope.refusal('computer.app("Dictionary").read()') is None
    for code in ('computer.app("Mail").read()', "computer.screenshot()", "import os",
                 'computer.app("Calculator").read(); computer.app("Mail").read()'):
        assert "this test shares only" in str(scope.refusal(code))
    assert scope.notes_for({"Mail": ["private"], "Calculator": ["use AC"]}, "", "Mail") == {"Calculator": ["use AC"]}
    assert '"Calculator", "Dictionary"' in LockedApps(("Calculator", "Dictionary")).instructions("add")


@pytest.mark.parametrize("apps", [[], ["Mail"], ["Calculator", "Google Chrome"]])
def test_the_lock_refuses_an_app_that_is_not_the_tests_own(apps):
    with pytest.raises(SystemExit):
        locked(apps)
    assert set(locked(sorted(TEST_APPS)).apps) == TEST_APPS


def test_the_last_frame_is_filled_with_silence():
    assert [base64.b64decode(frame["pcm"]) for frame in speech.frames(b"\1" * 650)] == [b"\1" * 640, b"\1" * 10 + bytes(630)]


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in for say is POSIX")
def test_say_records_the_sentence_as_the_microphone_would_hear_it(tmp_path, monkeypatch):
    say = tmp_path / "say"
    say.write_text(f"""#!{sys.executable}
import sys, wave
path, form, kind, words = sys.argv[4:]
assert sys.argv[1:4] == ["-v", "Samantha", "-o"] and (form, kind) == ("--file-format=WAVE", "--data-format=LEI16@16000")
with wave.open(path, "wb") as clip:
    clip.setparams((1, 2, 16000, 0, "NONE", ""))
    clip.writeframes(words.encode())
""")
    say.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert speech.recording("Open Calculator.", "Samantha", tmp_path) == b"Open Calculator."
    say.write_text("#!/bin/sh\nexit 1\n")
    with pytest.raises(speech.subprocess.CalledProcessError):
        speech.recording("Open", "Samantha", tmp_path)


def test_a_sentence_is_sent_at_the_speed_it_is_said_with_silence_around_it():
    now, sent = [100.0], []
    pcm = b"\x01\x00" * speech.RATE  # one second
    began, ended = speech.speak(pcm, lambda frame: sent.append((now[0], base64.b64decode(frame["pcm"]))),
                                lambda: now[0], lambda s: now.__setitem__(0, now[0] + s))
    assert (began, ended) == (100.5, 101.5)
    assert len(sent) == 125 and {len(frame) for _, frame in sent} == {640}  # 2.5 s of 20 ms frames
    assert sent[-1][0] == pytest.approx(102.5)
    loud = [at for at, frame in sent if any(frame)]
    assert (loud[0], loud[-1]) == (pytest.approx(100.52), pytest.approx(101.5))


@pytest.mark.parametrize(("today", "fridays"), [
    (dt.date(2026, 12, 24), ["Friday 25 December", "Friday 1 January"]),
    (dt.date(2026, 12, 25), ["Friday 1 January", "Friday 8 January"]),
    (dt.date(2026, 12, 27), ["Friday 1 January", "Friday 8 January"])])
def test_the_trains_page_offers_only_fridays_still_to_come(today, fridays):
    page = TrainsPage(today).start()
    try:
        assert [day for day in page.days if day.startswith("Friday")] == fridays
    finally:
        page.close()


def test_the_trains_page_takes_only_its_own_choices():
    page = TrainsPage(dt.date(2026, 12, 22)).start()
    try:
        assert page.days == ("Friday 25 December", "Thursday 31 December", "Friday 1 January", "Saturday 2 January")
        assert b"Friday 1 January" in urllib.request.urlopen(page.url).read()
        for op in ({"op": "view", "value": "trains"}, {"op": "city", "value": "Paris"}, {"op": "city", "value": "Berlin"}):
            urllib.request.urlopen(urllib.request.Request(page.url + "act", data=json.dumps(op).encode()))
        assert page.state == {"view": "trains", "city": "Berlin", "day": ""} and len(page.ops) == 3
    finally:
        page.close()
