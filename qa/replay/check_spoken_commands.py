"""Offline macOS smoke test with synthetic Mandarin, local Silero and X-ASR. No microphone or desktop input."""

import argparse
import json
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

from local_words_eval import run_one  # also selects this checkout's bridge
from openskydive_bridge import local_words, speech_detect
from openskydive_bridge.live_voice import same_words
from openskydive_bridge.voice_instructions import conversation_only
from openskydive_bridge.voice_overlap import acknowledgement

CASES = {
    "pause": ("停一下", "暂停", "等一下"),
    "progress": ("做到哪了", "现在进度怎么样"),
    "ack": ("嗯嗯", "好的"),
    "aside": ("小王你继续", "李经理请打开报表"),
    "task": ("改成读取最后两行", "用计算器算一下三加五", "请筛选尾号一二三四的记录"),
}


def synthesize(folder: Path, text: str) -> bytes:
    raw, wav = folder / "sample.aiff", folder / "sample.wav"
    subprocess.run(["say", "-v", "Tingting", "-o", raw, text], check=True)
    subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", raw, wav], check=True)
    with wave.open(str(wav)) as stream:
        return bytes(16000) + stream.readframes(stream.getnframes()) + bytes(32000)


def matches(kind: str, original: str, result: dict) -> bool:
    text = result["heard"]
    if not text or len(result["segments"]) != 1:
        return False
    if kind == "pause":
        return result["command"] == "pause"
    if result["command"] is not None:
        return False
    if kind == "ack":
        return acknowledgement(text)
    if kind == "progress":
        return conversation_only(text) and not result["held"]
    if kind == "aside":
        return conversation_only(text)
    return same_words(original, text) and not conversation_only(text)


def check_timing(folder: Path) -> bool:
    # Never omit --stand-in. The underlying benchmark otherwise sends real mouse input.
    sample = folder / "pause.wav"
    with wave.open(str(sample), "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        output.writeframes(synthesize(folder, "停一下"))
    bench = Path(__file__).with_name("voice_click_real.py")
    subprocess.run([sys.executable, bench, "--stand-in", "--audio", sample, "--trials", "20", "--out", folder],
                   check=True, stdout=subprocess.DEVNULL)
    stats = json.loads((folder / "summary.json").read_text())["summary"]
    latency = stats["onset_to_hands_stopped_ms"]
    print(f"Simulated stops: {stats['ok']}/{stats['trials']}, milliseconds {latency}, "
          f"stuck {stats['stuck']}, sent after hold {stats['sent_after_hold_total']}, leaked {stats['leaked_total']}")
    return (stats["driver"] == "stand-in" and stats["ok"] == stats["trials"] == 20
            and stats["stuck"] == stats["sent_after_hold_total"] == stats["leaked_total"] == 0
            and latency is not None and latency["max"] <= 500)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timing", action="store_true", help="also measure 20 stops with a simulated driver")
    args = parser.parse_args()
    spotter = local_words.default_spotter()
    if spotter is None or not isinstance(speech_detect.default_detector(), speech_detect.SileroDetector):
        parser.error("Install Silero and X-ASR as described in docs/live-voice.md.")
    failures = 0
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for kind, phrases in CASES.items():
            for phrase in phrases:
                result = run_one(spotter, synthesize(folder, phrase), speech_detect.default_detector)
                passed = matches(kind, phrase, result)
                print("PASS" if passed else "FAIL", kind, phrase, "→", result["heard"], flush=True)
                failures += int(not passed)
        if args.timing and not check_timing(folder):
            failures += 1
    return int(failures != 0)


if __name__ == "__main__":
    raise SystemExit(main())
