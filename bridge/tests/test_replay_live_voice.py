"""qa/replay/live_voice.py --fake: its scripted model answers with fixed words, whatever the clips say. Free, no network."""

import importlib.util
import json
import wave
from pathlib import Path

from openskydive_bridge import local_words

from .test_local_words import FakeSpotter

REPLAY = Path(__file__).resolve().parents[2] / "qa" / "replay" / "live_voice.py"


def _clip(path: Path) -> str:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"\x00\x20" * 6400)
    return str(path)


def test_the_scripted_replay_passes_with_clips_that_say_other_words(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(local_words, "default_spotter", lambda: FakeSpotter("other words than the script"))
    spec = importlib.util.spec_from_file_location("replay_live_voice", REPLAY)
    replay = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(replay)
    clips = [part for name in ("open", "wait", "go-on", "stop") for part in (f"--{name}", _clip(tmp_path / f"{name}.wav"))]
    replay.cli(["--fake", *clips, "--seconds-to-wait", "1", "--gap", "0.1", "--out", str(tmp_path / "out")])  # exits 1 if not
    result = json.loads(capsys.readouterr().out)
    assert result["passed"] and [turn["intent"] for turn in result["turns"]] == ["start_task", "pause", "resume", "pause"]
