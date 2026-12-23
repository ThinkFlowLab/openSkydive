"""qa/replay/duplex_stream.py --fake: a spoken change interrupts the reply before it (no key, sound or model)."""

import base64
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

STARTS = {"en": "Read the first row", "zh": "请读第一行"}
CORRECTIONS = {"en": "Read the second row", "zh": "改成读第二行"}
REPLAY = Path(__file__).resolve().parents[2] / "qa" / "replay"
SPEECH = [bytes(640)] * 26 + [b"\x00\x20" * 320] * 16 + [bytes(640)] * 50  # frames of 20 ms


def _replay(language: str, earlier: str, *more: str) -> dict:
    ran = subprocess.run([sys.executable, str(REPLAY / "duplex_stream.py"), "--fake", "--language", language, "--earlier", earlier, *more],
                         capture_output=True, encoding="utf-8", timeout=60)
    assert ran.returncode == 0, ran.stdout + ran.stderr
    result = json.loads(ran.stdout)
    assert result["interrupted"] and result["changed"]
    assert result["correction"] == CORRECTIONS[language]
    return result


@pytest.mark.parametrize("language", CORRECTIONS)
def test_a_correction_spoken_over_the_reply_to_a_thank_you_changes_the_row_with_no_resume(language):
    result = _replay(language, "ack")
    assert result["intents"] == [["steer", True]]


@pytest.mark.parametrize("language", CORRECTIONS)
def test_a_correction_spoken_over_the_answer_to_a_question_waits_for_resume(language):
    result = _replay(language, "question")
    assert result["paused"] and 1 <= result["waited_s"] < 10
    assert result["intents"] == [["steer", True], ["pause", True]]


def test_a_twelve_second_reply_goes_out_whole_before_a_correction_cuts_its_last_second():
    result = _replay("en", "ack", "--long-reply-s", "12")
    assert result["packets"] == list(range(1000, 1120)) and result["samples"] == 12 * 24000
    assert 0 < result["cut_ms_remaining"] < 1000


@pytest.mark.parametrize("language", STARTS)
def test_the_native_replays_bridge_starts_the_task_from_the_first_spoken_sentence(language):
    commands = [{"type": "set_live_voice", "on": True, "voice_provider": "qwen"},
                *({"type": "voice_pcm", "pcm": base64.b64encode(pcm).decode("ascii")} for pcm in SPEECH)]
    with subprocess.Popen([sys.executable, "-u", str(REPLAY / "duplex_pipe.py")], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, encoding="utf-8",
                          env={**os.environ, "OPENSKYDIVE_QA_QWEN_SCRIPT": language}) as bridge:
        overdue = threading.Timer(30, bridge.kill)
        overdue.start()
        for command in commands:
            bridge.stdin.write(json.dumps({"dir": "command", **command}) + "\n")
        bridge.stdin.flush()
        events = map(json.loads, bridge.stdout)
        request = next((event for event in events if event["type"] == "voice_request"), None)
        overdue.cancel()
        bridge.stdin.close()
    assert request is not None and request["submit"]
    assert request["text"] == STARTS[language]
